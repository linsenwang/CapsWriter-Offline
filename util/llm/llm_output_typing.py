# coding: utf-8
"""
LLM Typing 输出模式

直接打字输出，根据 paste 参数或 Config.paste 选择：
- paste=True: 等模型输出完成后，清理思考过程再一次性粘贴
- paste=False: 等模型输出完成后，清理思考过程再统一打字
  （不再边生成边打，避免把“根据规则……”这类分析过程打进输入框）
"""
import asyncio
import platform
import re
from pynput import keyboard as pynput_keyboard

from config_client import ClientConfig as Config
from util.tools.asyncio_to_thread import to_thread
from util.client.output.text_output import TextOutput, SWITCH_SETTLE_DELAY
from util.client.clipboard import paste_text
from util.llm.llm_stop_monitor import reset, should_stop
from util.llm.llm_text_cleaner import clean_llm_output, is_close_transcript
from . import logger


# 复用 TextOutput 的输入法切换逻辑（打字前切到英文 ABC，完成后恢复）
_text_output = TextOutput()


def _has_english(text: str) -> bool:
    """判断文本中是否包含英文单词（连续 ASCII 字母）"""
    return bool(re.search(r'[A-Za-z]{2,}', text or ''))


def _type_text(content: str) -> None:
    """跨平台模拟打字，分段检查中断，避免长回答打一半停不下来。"""
    content = TextOutput.sanitize_output(content)
    if not content or should_stop():
        return

    chunk_size = 16
    if platform.system() == 'Windows':
        try:
            import keyboard
            for i in range(0, len(content), chunk_size):
                if should_stop():
                    logger.info("LLM 打字输出已中断")
                    return
                keyboard.write(content[i:i + chunk_size])
            return
        except Exception as e:
            logger.warning(f"keyboard.write 失败，回退到 pynput: {e}")

    # macOS / Linux / 回退
    try:
        controller = pynput_keyboard.Controller()
        for i in range(0, len(content), chunk_size):
            if should_stop():
                logger.info("LLM 打字输出已中断")
                return
            controller.type(content[i:i + chunk_size])
    except Exception as e:
        logger.error(f"pynput 打字失败: {e}")


async def handle_typing_mode(text: str, paste: bool = None, matched_hotwords=None, role_config=None, content=None) -> tuple:
    """打字输出模式"""
    from util.llm.llm_handler import get_handler
    from util.llm.llm_error_handler import handle_llm_error

    handler = get_handler()
    # 如果没传，则现场检测一次（兼容性）
    if not role_config or content is None:
        role_config, content = handler.detect_role(text)
    
    if not role_config:
        # 不应发生，但作为防守
        result_text = TextOutput.strip_punc(text)
        await output_text(result_text, paste)
        return (result_text, 0, 0.0)

    reset()  # 重置停止标志

    try:
        return await _polish_and_output(handler, role_config, content, matched_hotwords, paste)
    except Exception as e:
        if should_stop():
            return ("", 0, 0.0)
        result_text, _ = handle_llm_error(e, content, role_config.name if role_config else "LLM")
        result_text = TextOutput.strip_punc(result_text)
        await output_text(result_text, paste)
        return (result_text, 0, 0.0)


def _prepare_output(role_config, content: str, raw_text: str) -> str:
    """打字和粘贴共用同一套口述校验，回退时保留原始识别内容。"""
    cleaned = clean_llm_output(raw_text)
    if role_config.dictation_only and not is_close_transcript(content, cleaned):
        logger.warning("校对结果偏离口述内容，已使用识别原文")
        return TextOutput.strip_punc(content)
    return TextOutput.strip_punc(cleaned) or TextOutput.strip_punc(content)


async def _polish_and_output(handler, role_config, content, matched_hotwords, paste) -> tuple:
    """让输入法切换与同一次校对请求重叠，等完整结果通过校验后再输出。"""
    loop = asyncio.get_running_loop()
    # process 已在内部收集所有文本，无需再通过回调缓存一份。
    inference = loop.run_in_executor(
        None, handler.process, role_config, content, matched_hotwords, None, should_stop
    )
    switched = False
    try:
        if not paste and Config.switch_input_method:
            try:
                switched = await to_thread(_text_output.switch_to_english)
            except Exception as e:
                logger.warning(f"切换输入法失败，含英文时将使用粘贴：{e}")
            if switched:
                await asyncio.sleep(SWITCH_SETTLE_DELAY)

        polished_text, token_count, gen_time = await inference
        if should_stop():
            logger.info("LLM 输出已被中断，跳过上屏")
            return ("", 0, 0.0)

        final_text = _prepare_output(role_config, content, polished_text or content)
        # 校对可能把中文读音改成英文术语，按最终文本决定是否需要粘贴。
        if paste or (Config.switch_input_method and not switched and _has_english(final_text)):
            await paste_text(final_text, restore_clipboard=Config.restore_clip)
        else:
            _type_text(final_text)
        return (final_text, token_count, gen_time)
    finally:
        if switched:
            _text_output.restore_input()


async def output_text(text: str, paste: bool = None):
    """输出文本（根据 paste 或 Config.paste 选择方式）"""
    text = TextOutput.sanitize_output(text)
    if paste:
        await paste_text(text, restore_clipboard=Config.restore_clip)
        return

    # 打字模式：先切换到英文输入法，避免中文输入法干扰英文输出
    switched = False
    if Config.switch_input_method:
        switched = _text_output.switch_to_english()
        if switched:
            # 等待输入法切换真正生效，避免开头字符被中文输入法拦截
            await asyncio.sleep(SWITCH_SETTLE_DELAY)
        elif _has_english(text):
            # 切换失败且文本含英文：回退到粘贴模式，避免英文被中文输入法吞掉
            logger.warning("英文输入法切换失败且文本含英文，回退到粘贴模式")
            await paste_text(text, restore_clipboard=Config.restore_clip)
            return
    try:
        logger.debug(f"output_text: type '{text}'")
        _type_text(text)
    finally:
        if switched:
            _text_output.restore_input()
