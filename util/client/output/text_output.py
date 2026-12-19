# coding: utf-8
"""校对听写结果，通过 macOS 原生 Unicode 事件直接上屏。"""
import asyncio

import HIServices
import Quartz
from Foundation import NSString

from config_client import ClientConfig as Config
from util.client import logger
from util.llm.llm_text_cleaner import sanitize_for_typing
from util.llm.polish import polish

# 每次提交一小段文字，给前台应用和取消命令留出处理时间。
_CHUNK_UNITS = 16
_CHUNK_INTERVAL = 0.006


def _front_pid():
    """直接查询前台进程，避免依赖后台客户端未运行的 AppKit 事件循环。"""
    error, process = HIServices.GetFrontProcess(None)
    if error:
        raise RuntimeError('无法确定前台应用')
    error, pid = HIServices.GetProcessPID(process, None)
    if error or pid <= 0:
        raise RuntimeError('无法确定前台进程')
    return pid


def _chunks(text):
    """按 Quartz 使用的 UTF-16 长度分段，保留完整的表情和组合字符。"""
    value = NSString.stringWithString_(text)
    start = 0
    while start < value.length():
        end = min(start + _CHUNK_UNITS, value.length())
        if end < value.length():
            boundary = value.rangeOfComposedCharacterSequenceAtIndex_(end)
            end = boundary.location
            if end == start:
                # 单个组合字符可能超过分段长度，仍需整体发送。
                end += boundary.length
        size = end - start
        yield value.substringWithRange_((start, size)), size
        start = end


def _post_text(pid, text, size):
    """只携带文本，不映射到字母键、空格键或回车键。"""
    for pressed in (True, False):
        event = Quartz.CGEventCreateKeyboardEvent(None, 0xFFFF, pressed)
        Quartz.CGEventSetFlags(event, 0)
        Quartz.CGEventKeyboardSetUnicodeString(event, size, text)
        Quartz.CGEventPostToPid(pid, event)


async def type_text(session, text):
    """锁定首段的目标进程，中断或切换应用时停止投递。"""
    text = sanitize_for_typing(text)
    if not text or session.cancelled.is_set():
        return
    if not Quartz.CGPreflightPostEventAccess():
        raise PermissionError('没有模拟输入权限')
    pid = _front_pid()
    for index, (part, size) in enumerate(_chunks(text)):
        if index:
            await asyncio.sleep(_CHUNK_INTERVAL)
        if session.cancelled.is_set():
            return
        if index and _front_pid() != pid:
            raise InterruptedError('上屏期间已切换应用')
        _post_text(pid, part, size)


async def process_result(state, session, text):
    """校对后只输出当前会话的最终结果，不切换输入法或操作剪贴板。"""
    text = text.strip().rstrip(Config.trash_punc)
    if session.cancelled.is_set():
        return
    if not text:
        hint = '未识别到语音' if session.peak else f'麦克风 {state.current_mic_name} 没有采到声音'
        state.send_status('DONE', hint)
        return

    state.send_status('PROCESSING', '✨ 润色中...')
    message = '✅ 完成'
    try:
        image = None
        if session.screenshot:
            try:
                image = await session.screenshot
            except Exception:
                logger.warning('截图不可用，继续纯文字校对')
        result = await asyncio.to_thread(polish, session, text, image)
        if not session.cancelled.is_set():
            await type_text(session, result.rstrip(Config.trash_punc))
    except InterruptedError:
        message = '已切换应用，停止输入剩余文字'
    except Exception:
        logger.exception('听写上屏失败')
        message = '上屏失败，请检查辅助功能权限'
    finally:
        if session is state.session and not state.recording:
            state.send_status('DONE', message)
