# coding: utf-8
"""
CapsWriter Offline Client 入口模块

这是语音输入客户端的主程序入口，支持两种模式：
1. 麦克风模式：实时语音输入
2. 文件转录模式：将音视频文件转录为字幕

使用方法：
    python core_client.py              # 麦克风模式
    python core_client.py file1.mp4    # 文件转录模式
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from platform import system
from typing import List

import colorama

from config_client import ClientConfig as Config, __version__
from util.logger import setup_logger
from util.common.lifecycle import lifecycle
from util.client.cleanup import cleanup_client_resources

# 防止 HTTP 代理干扰 WebSocket 局域网连接
# 某些代理工具（Clash/V2Ray 等）会拦截所有 TCP 流量，导致 websockets.connect() 超时
_no_proxy_val = os.environ.get('NO_PROXY', '') or os.environ.get('no_proxy', '')
_no_proxy_list = [a.strip() for a in _no_proxy_val.split(',') if a.strip()]
_no_proxy_add = [a for a in (Config.addr, 'localhost', '127.0.0.1', '::1') if a not in _no_proxy_list]
if _no_proxy_add:
    _no_proxy_val += (',' if _no_proxy_val else '') + ','.join(_no_proxy_add)
    os.environ['NO_PROXY'] = _no_proxy_val
    os.environ['no_proxy'] = _no_proxy_val

# 确保根目录位置正确，用相对路径加载模型
BASE_DIR = os.path.dirname(__file__)
os.chdir(BASE_DIR)

# 确保终端能使用 ANSI 控制字符
colorama.init()

# 初始化日志系统
logger = setup_logger('client', level=Config.log_level)


def _check_macos_permissions() -> None:
    """检查 MacOS 权限设置"""
    if system() == 'Darwin' and not sys.argv[1:]:
        # macOS 上 pynput 不需要 root，但需要 Accessibility 权限
        # 这里只给出提示，不强制退出
        logger.info("macOS 提示: 如果快捷键无响应，请前往 系统设置 > 隐私与安全性 > 辅助功能 ")
        logger.info("将终端（Terminal/iTerm/VSCode）添加到辅助功能列表并开启权限")


async def main_mic() -> None:
    """
    麦克风模式主函数

    启动实时语音识别，监听快捷键开始/结束录音。
    """
    # 初始化生命周期
    lifecycle.initialize(logger=logger, exit_on_signal=True)

    from util.client.output import ResultProcessor
    from util.client.startup import setup_client_components

    logger.info("=" * 50)
    logger.info("CapsWriter Offline Client 正在启动（麦克风模式）")
    logger.info(f"版本: {__version__}")
    logger.info(f"日志级别: {Config.log_level}")

    # 初始化所有组件
    state = setup_client_components(BASE_DIR)

    processor = ResultProcessor(state)
    state.processor = processor
    wait_shutdown = asyncio.create_task(lifecycle.wait_for_shutdown())
    try:
        while not lifecycle.is_shutting_down:
            # 连接管理器内部负责重试，断线后持续等待远端恢复。
            process_task = asyncio.create_task(processor.process_loop())
            try:
                await asyncio.wait(
                    (process_task, wait_shutdown), return_when=asyncio.FIRST_COMPLETED
                )
                if wait_shutdown.done():
                    break
                await process_task
            except Exception:
                logger.exception("接收循环异常，准备重连")
            finally:
                if not process_task.done():
                    process_task.cancel()
                    await asyncio.gather(process_task, return_exceptions=True)
            await asyncio.wait((wait_shutdown,), timeout=Config.ws_retry_delay)
    finally:
        wait_shutdown.cancel()
        await asyncio.gather(wait_shutdown, return_exceptions=True)


async def main_file(files: List[Path]) -> None:
    """
    文件转录模式主函数
    
    Args:
        files: 要转录的文件列表
    """
    # 初始化生命周期
    lifecycle.initialize(logger=logger, exit_on_signal=True)

    from util.client.state import get_state
    from util.client.transcribe import FileTranscriber, SrtAdjuster
    from util.client.ui import TipsDisplay
    
    logger.info("=" * 50)
    logger.info("CapsWriter Offline Client 正在启动（文件转录模式）")
    logger.info(f"版本: {__version__}")
    logger.info(f"日志级别: {Config.log_level}")
    logger.info(f"待处理文件: {[str(f) for f in files]}")
    
    state = get_state()
    TipsDisplay.show_file_tips()
    
    srt_adjuster = SrtAdjuster()
    
    for file in files:
        if lifecycle.is_shutting_down:
            break

        logger.info(f"正在处理文件: {file}")
        
        if file.suffix in ['.txt', '.json', '.srt']:
            srt_adjuster.adjust(file)
        else:
            transcriber = FileTranscriber(state, file)
            if await transcriber.check():
                await transcriber.send()
                await transcriber.receive()
        
        logger.info(f"文件处理完成: {file}")
    
    # 关闭连接
    if state.websocket:
        await state.websocket.close()
    
    logger.info("所有文件已处理完成")
    input('\n按回车退出\n')


def init_mic() -> None:
    """初始化并运行麦克风模式"""

    # 注册清理函数
    lifecycle.register_on_shutdown(cleanup_client_resources)

    try:
        asyncio.run(main_mic())
        lifecycle.cleanup() # 正常退出清理
    except KeyboardInterrupt:
        # 有了 lifecycle，通常这一步不会被触发，除非 signal handler 没生效
        # 或者在非 async 阶段被中断
        logger.info("收到停止信号...")
        lifecycle.cleanup()
    except asyncio.CancelledError:
        logger.info("任务已取消...")
        lifecycle.cleanup()
    except Exception as e:
        logger.error(f"运行时错误: {e}", exc_info=True)
        lifecycle.cleanup()
        raise


def init_file(files: List[Path]) -> None:
    """
    初始化并运行文件转录模式
    """
    
    lifecycle.register_on_shutdown(cleanup_client_resources)

    try:
        asyncio.run(main_file(files))
        lifecycle.cleanup()
    except KeyboardInterrupt:
        logger.info("收到停止信号...")
        sys.exit(0)
    except Exception as e:
        logger.error(f"转录文件时发生错误: {e}", exc_info=True)
        raise


if __name__ == "__main__":
    # 检查 MacOS 权限
    _check_macos_permissions()
    
    # 如果参数传入文件，那就转录文件
    # 如果没有多余参数，就从麦克风输入
    if sys.argv[1:]:
        import typer
        typer.run(init_file)
    else:
        init_mic()
