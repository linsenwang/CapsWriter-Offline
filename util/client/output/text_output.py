# coding: utf-8
"""macOS 输入法切换、文字校验和上屏。"""
import asyncio
import re
import subprocess
import time

import pyclip
from pynput import keyboard

from config_client import BASE_DIR, ClientConfig as Config
from util.client import logger
from util.llm.llm_text_cleaner import sanitize_for_typing
from util.llm.polish import polish

_TOOL = BASE_DIR / 'util' / 'tools' / 'switch_input'
_ABC = 'com.apple.keylayout.ABC'


def _input(*args):
    """使用本机 TIS 工具查询或选择输入法。"""
    result = subprocess.run([str(_TOOL), *args], capture_output=True, text=True,
                            timeout=2, check=True)
    return result.stdout.strip().partition(' ')[0]


def switch_input():
    """返回是否可打字及需要恢复的输入法。"""
    previous = None
    try:
        current = _input('current')
        if current == _ABC:
            return True, None
        if current:
            _input('select', _ABC)
            previous = current
            for _ in range(10):
                if _input('current') == _ABC:
                    time.sleep(0.15)
                    return True, previous
                time.sleep(0.03)
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning(f'英文输入法切换失败：{exc}')
    return False, previous


def type_text(session, text, ready):
    """移除回车，分段检查中断。无法切换输入法时用粘贴保护英文。"""
    text = sanitize_for_typing(text)
    if not text or session.cancelled.is_set():
        return
    controller = keyboard.Controller()
    if not ready and re.search(r'[a-zA-Z]', text):
        pyclip.copy(text)
        with controller.pressed(keyboard.Key.cmd):
            controller.tap('v')
        return
    for index in range(0, len(text), 16):
        if session.cancelled.is_set():
            return
        controller.type(text[index:index + 16])


async def process_result(state, session, text):
    """并行准备输入法和校对请求，仅输出当前会话的最终结果。"""
    text = text.strip().rstrip(Config.trash_punc)
    if session.cancelled.is_set():
        return
    if not text:
        hint = '未识别到语音' if session.peak else f'麦克风 {state.current_mic_name} 没有采到声音'
        state.send_status('DONE', hint)
        return

    state.send_status('PROCESSING', '✨ 润色中...')
    message = '✅ 完成'
    previous = None
    switch = state.loop.run_in_executor(None, switch_input)
    try:
        image = None
        if session.screenshot:
            try:
                image = await session.screenshot
            except Exception:
                logger.warning('截图不可用，继续纯文字校对')
        result = await asyncio.to_thread(polish, session, text, image)
        ready, previous = await asyncio.shield(switch)
        if not session.cancelled.is_set():
            type_text(session, result.rstrip(Config.trash_punc), ready)
    except Exception:
        logger.exception('听写上屏失败')
        message = '上屏失败，请检查辅助功能权限'
    finally:
        if previous is None and not switch.cancelled():
            _, previous = await switch
        if previous:
            try:
                await asyncio.to_thread(_input, 'select', previous)
            except (OSError, subprocess.SubprocessError) as exc:
                logger.warning(f'恢复输入法失败：{exc}')
        if session is state.session and not state.recording:
            state.send_status('DONE', message)
