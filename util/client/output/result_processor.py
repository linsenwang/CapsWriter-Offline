# coding: utf-8
"""
识别结果处理模块

提供 ResultProcessor 类用于处理服务端返回的识别结果。
"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import TYPE_CHECKING

from websockets.exceptions import ConnectionClosedError, ConnectionClosedOK

from config_client import ClientConfig as Config
from util.client.state import console
from util.client.websocket_manager import WebSocketManager
from util.client.output.text_output import TextOutput
from . import logger
from util.common.lifecycle import lifecycle

if TYPE_CHECKING:
    from util.client.state import ClientState



class ResultProcessor:
    """
    识别结果处理器
    
    负责处理服务端返回的识别结果：
    - 接收 WebSocket 消息
    - 执行热词替换
    - 可选地调用 LLM 进行润色
    - 输出最终文本
    - 保存录音和日记
    """
    
    def __init__(self, state: 'ClientState'):
        """
        初始化结果处理器

        Args:
            state: 客户端状态实例
        """
        self.state = state
        self._ws_manager = WebSocketManager(state)
        self._text_output = TextOutput()
        self._voice_cmd_manager = None
        if Config.voice_commands:
            from util.client.voice_command import VoiceCommandManager
            self._voice_cmd_manager = VoiceCommandManager(Config.voice_commands)
        self._exit_event = asyncio.Event()
        self._loop = asyncio.get_running_loop()  # 保存事件循环引用
        self._status_pending = False  # 已发出 PROCESSING、但还没发出终态状态
        
        # 预创建 DiaryWriter，避免每次消息都创建新实例
        if Config.save_transcript:
            from util.client.diary.diary_writer import DiaryWriter
            self._diary_writer = DiaryWriter()
        else:
            self._diary_writer = None

    def request_exit(self):
        """请求退出处理循环（线程安全）"""
        logger.info("收到退出请求，设置退出事件")

        # 线程安全地设置事件
        if self._loop.is_running():
            self._loop.call_soon_threadsafe(self._exit_event.set)
            logger.debug("已通过 call_soon_threadsafe 设置退出事件")
        else:
            self._exit_event.set()
            logger.debug("已直接设置退出事件")
    
    def _build_empty_hint(self) -> str:
        """
        生成"识别结果为空"时的提示文案
        
        麦克风原始峰值恒为 0，说明根本没有采到声音（设备选错、蓝牙耳机掉线、
        盒盖状态下内置麦克风被系统禁用、或守护进程没有麦克风权限），
        这与"说了话但没听清"是两种情况，需要分开提示。
        """
        import math
        
        peak = float(getattr(self.state, 'last_audio_peak', 0.0) or 0.0)
        mic_name = self.state.current_mic_name or '未知设备'
        if peak <= 0.0:
            return f'⚠️ 未识别：麦克风 {mic_name} 完全没有采到声音，请检查设备'
        db = 20 * math.log10(peak)
        return f'⚠️ 未识别到语音（麦克风 {mic_name}，峰值 {db:.0f} dBFS）'

    def _flush_pending_status(self) -> None:
        """
        兜底发送终态状态
        
        如果已经发出 PROCESSING 状态、却没走到任何终态（识别为空、处理异常等），
        外部工具（Hammerspoon / SwiftBar 等）会一直停在"处理中"。
        """
        if not self._status_pending:
            return
        self._status_pending = False
        self.state.send_status('DONE', '✅ 完成')

    def _log_modifier_key_state(self) -> None:
        """
        检测并记录当前按下的所有键
        
        用于调试按键卡住问题。
        """
        try:
            import platform
            if platform.system() == 'Windows':
                import keyboard
                
                # 获取所有当前按下的键
                pressed_keys = keyboard._pressed_events
                
                # if pressed_keys:
                key_names = list(pressed_keys.keys())
                logger.debug(f"当前按下的键: {key_names}")
        except Exception as e:
            logger.debug(f"检测按键状态失败: {e}")
    
    async def process_loop(self) -> None:
        """主处理循环"""
        if not await self._ws_manager.connect():
            logger.warning("WebSocket 连接检查失败")
            return

        console.print('[green]连接成功\n')
        logger.info("WebSocket 连接成功")

        # 启动一个长期的后台任务等待退出事件，避免每次循环都创建/取消
        exit_task = asyncio.create_task(self._exit_event.wait())

        try:
            while True:
                # 检查退出事件
                if self._exit_event.is_set() or lifecycle.is_shutting_down:
                    logger.info("检测到退出事件，停止处理循环")
                    break

                # 创建一个任务来接收消息
                recv_task = asyncio.create_task(self.state.websocket.recv())

                # 等待任意一个任务完成
                done, pending = await asyncio.wait(
                    [recv_task, exit_task],
                    return_when=asyncio.FIRST_COMPLETED
                )

                # 如果是退出请求，取消接收任务并退出
                if exit_task in done:
                    recv_task.cancel()
                    try:
                        await recv_task
                    except asyncio.CancelledError:
                        pass
                    break

                # 如果是接收任务完成，处理消息
                if recv_task in done:
                    try:
                        message = recv_task.result()
                        # 再次检查退出标志
                        if lifecycle.is_shutting_down:
                            logger.info("处理消息前检测到退出请求")
                            break
                        await self._handle_message(message)
                    except asyncio.CancelledError:
                        raise
                    except ConnectionClosedError:
                        logger.warning("WebSocket 连接已断开")
                        break
                    except ConnectionClosedOK:
                        logger.info("WebSocket 连接已正常关闭 (1001)")
                        break
                    except Exception as e:
                        logger.error(f"处理消息时发生错误: {e}", exc_info=True)
                        raise
                    finally:
                        # 兜底：异常或提前返回时，也要给外部工具一个终态状态
                        self._flush_pending_status()

        except ConnectionClosedError:
            console.print('[red]连接断开\n')
            logger.error("WebSocket 连接断开")
        except ConnectionClosedOK:
            console.print('[yellow]连接已正常关闭\n')
            logger.info("WebSocket 连接已正常关闭")
        except asyncio.CancelledError:
            logger.info("处理循环被取消")
            raise
        except Exception as e:
            logger.error(f"接收结果时发生错误: {e}", exc_info=True)
            print(e)
        finally:
            # 确保退出任务被取消
            if not exit_task.done():
                exit_task.cancel()
                try:
                    await exit_task
                except asyncio.CancelledError:
                    pass
            self._cleanup()

    async def _handle_message(self, message: str) -> None:
        """处理接收到的消息"""
        # 再次检查退出标志
        if lifecycle.is_shutting_down:
            return

        message = json.loads(message)

        if not message['is_final']:
            return

        text = message['text']
        delay = message['time_complete'] - message['time_submit']
        logger.info(f"收到最终识别结果，长度 {len(text)}，时延 {delay:.2f} 秒")

        # 发送处理状态（录音结束后的识别/处理阶段）
        self.state.send_status('PROCESSING', '📝 处理中...')
        self._status_pending = True

        # 繁体转换
        if Config.traditional_convert:
            try:
                from util.zhconv import convert as zhconv_convert
                text = zhconv_convert(text, Config.traditional_locale)
                logger.debug(f"繁体转换后: {text[:50]}{'...' if len(text) > 50 else ''}")
            except Exception as e:
                logger.warning(f"繁体转换失败: {e}")

        potential_hotwords = []
        if Config.hot or (Config.llm_enabled and self.state.hotword_manager):
            correction = self.state.hotword_manager.get_phoneme_corrector().correct(text, k=10)
            potential_hotwords = correction.similars
            if Config.hot:
                text = correction.text

        text = TextOutput.strip_punc(text)
        if Config.hot_rule:
            text = self.state.hotword_manager.get_rule_corrector().substitute(text)

        # 保存最近一次识别结果
        self.state.last_recognition_text = text

        # 如果处理后文本为空或仅空白，直接丢弃，但必须给用户一个明确提示，而不是静默消失
        if not text or not text.strip():
            hint = self._build_empty_hint()
            logger.warning(f"识别结果为空，跳过后续处理和输出（{hint}）")
            console.print(f'    {hint}', style='yellow')
            self.state.send_status('DONE', hint)
            self._status_pending = False
            console.line()
            return

        # 语音命令匹配检查
        matched_cmd = self._voice_cmd_manager and self._voice_cmd_manager.match(text)
        if matched_cmd:
            console.print(f'    语音命令：[cyan]{matched_cmd.raw_pattern}[/cyan] -> [green]{matched_cmd.target}[/green]')
            success = self._voice_cmd_manager.execute(matched_cmd)
            if success:
                console.print('    命令执行成功')
            else:
                console.print('    [red]命令执行失败[/red]')
            console.line()
            # 语音命令执行后，跳过文本输出、录音保存、日记等后续流程
            self.state.send_status('DONE', '✅ 完成')
            self._status_pending = False
            return

        # macOS 直接打字，不为每条听写启动 AppleScript 查询窗口标题。
        paste = Config.paste
        if not paste and sys.platform != 'darwin':
            from util.tools.window_detector import get_active_window_info
            window_info = get_active_window_info() or {}
            paste = window_info.get('title') in ('weixin', '微信', 'wechat', 'WeChat')

        # LLM 处理和输出
        llm_result = None
        if Config.llm_enabled:
            from util.llm.llm_process_text import llm_process_text
            llm_result = await llm_process_text(
                text,
                paste=paste,
                matched_hotwords=potential_hotwords  # 传递上下文热词给 LLM
            )
        else:
            await self._text_output.output(text, paste=paste)
            self.state.set_output_text(text)

        # 保存录音文件
        file_audio = None
        if Config.save_audio:
            # 重命名音频文件
            file_path = self.state.pop_audio_file(message['task_id'])
            if file_path:
                from util.client.audio.file_manager import AudioFileManager
                file_manager = AudioFileManager()
                file_manager.file_path = file_path
                file_audio = file_manager.rename(text, message['time_start'])
                logger.debug(f"保存录音文件: {file_audio}")

        # 保存转录结果到日记文件 (独立开关，不依赖 save_audio)
        if Config.save_transcript and self._diary_writer:
            self._diary_writer.write(text, message['time_start'], file_audio)
            logger.debug("写入 MD 日记文件")

        # 校对记录与文字日记共用保存开关，避免在后台日志中输出原文。
        if Config.save_transcript and llm_result and llm_result.processed:
            from util.llm.llm_write_md import write_llm_md
            write_llm_md(
                llm_result.input_text,
                llm_result.result,
                llm_result.role_name,
                message['time_start'],
                file_audio
            )
            logger.debug("写入 LLM MD 文件")

        # 发送完成状态
        self.state.send_status('DONE', '✅ 完成')
        self._status_pending = False

        # 检测修饰键状态（调试用）
        self._log_modifier_key_state()

        console.line()
    
    def _cleanup(self) -> None:
        """清理资源"""
        if self.state.websocket is not None:
            try:
                if self.state.websocket.closed:
                    self.state.websocket = None
                    logger.debug("WebSocket 连接已清理")
            except Exception:
                self.state.websocket = None
