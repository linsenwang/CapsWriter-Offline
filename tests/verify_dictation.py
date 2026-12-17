# coding: utf-8
"""运行 PYTHONPATH=. python tests/verify_dictation.py，无需麦克风、远端或真实打字。"""

import asyncio
import base64
import json
import sys
import time
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from contextlib import ExitStack
from unittest.mock import AsyncMock, Mock, patch

from config_client import ClientConfig as Config
from util.client.cleanup import cleanup_client_resources
from util.client.output import ResultProcessor
from util.client.startup import setup_client_components
from util.client.state import ClientState
from util.client.udp import UDPController
from util.server.server_classes import Task
from util.server.server_recognize import recognize


async def check_client():
    """验证按需打开麦克风、输出、空结果及可选模块隔离。"""
    with ExitStack() as stack:
        stack.enter_context(patch.object(ClientState, '_write_status_file'))
        stack.enter_context(patch.object(UDPController, 'start'))
        stack.enter_context(patch('util.client.global_hotkey.get_global_hotkey_manager'))
        stack.enter_context(patch('util.llm.llm_handler.LLMFileWatcher'))
        prefetch = stack.enter_context(patch('util.tools.window_capture.start_prefetch'))
        stack.enter_context(patch('util.tools.window_capture.take_prefetched', return_value={
            'image_b64': 'dGVzdA==', 'width': 640, 'height': 480,
        }))
        stack.enter_context(patch('util.tools.window_capture.capture_focused_window', side_effect=AssertionError))
        stack.enter_context(patch.object(Config, 'switch_input_method', False))
        output = stack.enter_context(patch('util.llm.llm_output_typing._type_text'))
        stack.enter_context(patch('util.llm.llm_output_typing.paste_text', side_effect=AssertionError))
        diary = stack.enter_context(patch('util.llm.llm_write_md.write_llm_md'))
        process = stack.enter_context(patch('util.llm.llm_processor.LLMProcessor.process',
                                            return_value=('语音测试。', 4, 0.1)))
        from util.llm import get_handler
        state = setup_client_components('.')
        try:
            assert state.stream is None and '__udp__' in state.shortcut_handler.tasks
            # 用模拟音频流和连接验证首次按键，避免访问系统麦克风或发送音频。
            state.stream_manager.reopen = Mock(return_value=Mock())
            state.websocket = SimpleNamespace(subprotocol='binary', send=AsyncMock())
            addr = ('127.0.0.1', 0)
            state.udp_controller._handle_command('START', addr)
            assert state.recording
            state.stream_manager.reopen.assert_called_once()
            state.udp_controller._handle_command('STOP', addr)
            assert not state.recording
            task = state.shortcut_handler.tasks['__udp__']
            await asyncio.wait_for(asyncio.wrap_future(task.task), 2)
            await state.audio_sender
            assert json.loads(state.websocket.send.call_args.args[0])['is_final']
            state.websocket = None

            processor = ResultProcessor(state)
            handler = get_handler()
            role, content = handler.detect_role('翻译这句话')
            assert role.dictation_only and role.enable_screenshot and content == '翻译这句话'
            assert len(handler.roles) == 1 and state.hotword_manager is None
            prefetch.assert_called_once_with(role.screenshot_max_edge)
            processor._text_output.output = AsyncMock(side_effect=AssertionError)
            state.send_status = Mock()
            result = dict(text='语音测试。', time_submit=1, time_complete=2, is_final=False)
            await processor._handle_message(json.dumps(result))
            output.assert_not_called()
            result['is_final'] = True
            await processor._handle_message(json.dumps(result))
            output.assert_called_once_with('语音测试')
            assert process.call_args.kwargs['messages'][-1]['images'] == ['dGVzdA==']
            diary.assert_not_called()
            assert state.last_output_text == '语音测试'
            assert state.send_status.call_args.args[0] == 'DONE'
            result['text'] = ''
            await processor._handle_message(json.dumps(result))
            assert output.call_count == 1
            assert '没有采到声音' in state.send_status.call_args.args[1]
            state.udp_controller._handle_command('STOP_LLM', ('127.0.0.1', 0))
        finally:
            cleanup_client_resources()
    for name in ('util.hotword', 'util.ui', 'LLM.小助理', 'LLM.翻译',
                 'util.client.transcribe', 'util.client.diary', 'util.client.voice_command'):
        assert name not in sys.modules, name


def check_screenshot():
    """验证示例截图可按配置编码，图片类型与实际数据一致。"""
    from LLM.default import screenshot_max_edge
    from util.tools.window_capture import _encode_image
    assert screenshot_max_edge == 1280
    for quality, mime, signature in [(90, 'image/jpeg', b'\xff\xd8'), (0, 'image/png', b'\x89PNG')]:
        with patch.object(Config, 'screenshot_jpeg_quality', quality):
            image, width, height, actual = _encode_image(Path('assets/demo.png'), screenshot_max_edge)
            assert max(width, height) == screenshot_max_edge and actual == mime
            assert base64.b64decode(image).startswith(signature)


async def check_parallel_output():
    """输入法准备与校对应当重叠，每次只发起一次推理，并保留中断和粘贴回退。"""
    from util.llm import llm_output_typing as typing
    role = SimpleNamespace(dictation_only=True)
    barrier = Barrier(2, timeout=3)

    def infer(*args):
        """等到输入法线程也已启动，再返回完整校对结果。"""
        barrier.wait()
        return '配置 Python。', 3, 0.1

    def switch():
        """如果串行执行，两个任务无法同时到达此处。"""
        barrier.wait()
        return True

    handler = Mock()
    handler.process.side_effect = infer
    with ExitStack() as stack:
        stack.enter_context(patch.object(Config, 'switch_input_method', True))
        stack.enter_context(patch.object(typing, 'SWITCH_SETTLE_DELAY', 0))
        prepare = stack.enter_context(patch.object(typing._text_output, 'switch_to_english', side_effect=switch))
        restore = stack.enter_context(patch.object(typing._text_output, 'restore_input'))
        output = stack.enter_context(patch.object(typing, '_type_text'))
        paste = stack.enter_context(patch.object(typing, 'paste_text'))
        stop = stack.enter_context(patch.object(typing, 'should_stop', return_value=False))
        args = (handler, role, '配置 Python', [], False)
        await typing._polish_and_output(*args)
        handler.process.assert_called_once()
        output.assert_called_once_with('配置 Python')
        restore.assert_called_once()

        handler.process.side_effect = None
        handler.process.return_value = ('配置 Python。', 3, 0.1)
        prepare.side_effect = None
        prepare.return_value = False
        await typing._polish_and_output(*args)
        paste.assert_awaited_once_with('配置 Python', restore_clipboard=Config.restore_clip)

        prepare.return_value = True
        stop.return_value = True
        assert await typing._polish_and_output(*args) == ('', 0, 0.0)
        assert handler.process.call_count == 3 and restore.call_count == 2
        assert output.call_count == paste.await_count == 1


def check_server():
    """检查长听写拼接，并确认文件转录仍生成时间戳。"""
    engine = Mock()
    stream = engine.create_stream.return_value
    for source in ('mic', 'file'):
        for final, text in [(False, '语音输入'), (True, '测试完成')]:
            stream.result = SimpleNamespace(text=text)
            if source == 'file':
                stream.result.tokens = []
                stream.result.timestamps = []
            task = Task(source, bytes(64000), 0, 0, source, '连接', final, 0, time.time())
            result = recognize(engine, None, task)
            assert result.is_final == final
        assert result.text == result.text_accu == '语音输入测试完成'
        assert len(result.timestamps) == len(result.tokens) == (0 if source == 'mic' else 8)


if __name__ == '__main__':
    assert Config.llm_enabled and Config.llm_default_only
    assert not any((Config.save_audio, Config.save_transcript, Config.udp_broadcast,
                    Config.hot, Config.hot_rule, Config.enable_tray))
    asyncio.run(check_client())
    check_screenshot()
    asyncio.run(check_parallel_output())
    check_server()
    print('语音输入检查通过')
