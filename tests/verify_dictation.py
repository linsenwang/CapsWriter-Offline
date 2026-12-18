# coding: utf-8
"""在根目录运行 PYTHONPATH=. python tests/verify_dictation.py，不操作麦克风、桌面或远端。"""
import asyncio
import base64
from contextlib import ExitStack
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import websockets

from config_client import ClientConfig as Config
from util.client.audio.recorder import send_audio
from util.client.output import text_output
from util.client.state import ClientState, Session
from util.client.udp import udp_control
from util.client.websocket_manager import receive
from util.common.opus import PROTOCOL, protocols
from util.llm.polish import build_messages, load_role, polish
from util.server.server_cosmic import Cosmic
from util.server.server_ws_recv import Recording, ws_recv
from util.tools.window_capture import _encode_image


def check_screenshot():
    """检查默认角色、实际编码及 Ollama 附图。"""
    role = load_role()
    assert role.enable_screenshot and role.screenshot_max_edge == 1280
    for quality, mime, signature in [(90, 'image/jpeg', b'\xff\xd8'), (0, 'image/png', b'\x89PNG')]:
        with patch.object(Config, 'screenshot_jpeg_quality', quality):
            image, width, height, actual = _encode_image(Path('assets/demo.png'), role.screenshot_max_edge)
            assert max(width, height) == 1280 and actual == mime
            assert base64.b64decode(image).startswith(signature)
            request = build_messages(role, '翻译这句话', dict(image_b64=image))
            assert request[-1]['images'] == [image] and request[-1]['content'].endswith('翻译这句话')


def check_segments():
    """验证 60 秒切片、4 秒重叠和末帧完整性。"""
    frame = dict(seg_duration=60, seg_overlap=4, is_final=False)
    recording = Recording(frame, False)
    frame['data'] = base64.b64encode(bytes(64000 * 68))
    first, = recording.feed(frame)
    assert len(first) == 64000 * 64
    frame.update(data='', is_final=True, audio_bytes=64000 * 68)
    last, = recording.feed(frame)
    assert len(last) == 64000 * 8
    try:
        list(recording.feed(dict(frame, audio_bytes=1)))
    except ValueError:
        return
    raise AssertionError('未拦截异常音频长度')


async def check_pipeline():
    """真实本机 WebSocket 和 Opus，模拟设备、识别和校对，验证按键到上屏。"""
    state = ClientState()
    state.send_status = Mock()
    state.write_status = Mock()
    mic = Mock()
    control = udp_control.UDPController(state)
    transport = Mock()
    control.connection_made(transport)
    control.datagram_received(b'PING', ('127.0.0.1', 0))
    assert transport.sendto.call_args.args[0].startswith(b'PONG ')
    barrier = Barrier(2, timeout=3)
    output = asyncio.Event()

    def infer(audio):
        """校验输入时长。"""
        assert len(audio) == 16000 * 4
        return '这个输入发很好用。'

    def switch():
        """确认校对和切换同时进行。"""
        barrier.wait()
        return True, '原输入法'

    def chat(**kwargs):
        """替代网络模型，返回易于校验的校对结果。"""
        assert kwargs['messages'][-1]['images'] == ['dGVzdA==']
        barrier.wait()
        return iter([SimpleNamespace(message=SimpleNamespace(content='这个输入法很好用。'))])

    def type_result(session, text, ready):
        """替代实际打字。"""
        assert ready and text == '这个输入法很好用'
        output.set()

    async with websockets.serve(ws_recv, '127.0.0.1', 0, subprotocols=protocols(False)) as server:
        with ExitStack() as stack:
            stack.enter_context(patch.object(Config, 'addr', '127.0.0.1'))
            stack.enter_context(patch.object(Config, 'port', server.sockets[0].getsockname()[1]))
            stack.enter_context(patch.object(Cosmic, 'pool', None))
            stack.enter_context(patch('util.server.server_ws_recv.recognize', infer))
            stack.enter_context(patch.object(udp_control, 'capture_focused_window',
                                             return_value={'image_b64': 'dGVzdA=='}))
            model = stack.enter_context(patch('util.llm.polish._client'))
            model.return_value.chat.side_effect = chat
            stack.enter_context(patch.object(text_output, 'switch_input', switch))
            restore = stack.enter_context(patch.object(text_output, '_input'))
            stack.enter_context(patch.object(text_output, 'type_text', type_result))
            workers = [asyncio.create_task(coro) for coro in
                       (udp_control.control(state, mic), send_audio(state), receive(state))]
            try:
                while state.websocket is None:
                    await asyncio.sleep(0.01)
                assert state.websocket.subprotocol == PROTOCOL
                control.datagram_received(b'START', None)
                while not state.recording:
                    await asyncio.sleep(0.01)
                for _ in range(20):
                    state.audio.put_nowait((state.session, np.ones((2400, 1), dtype=np.float32) * 0.1))
                control.datagram_received(b'STOP', None)
                await output.wait()
                while not restore.called:
                    await asyncio.sleep(0.01)
                restore.assert_called_once_with('select', '原输入法')
                model.return_value.chat.assert_called_once()
                control.datagram_received(b'CANCEL', None)
                assert polish(state.session, '中止', None) == ''
            finally:
                for task in workers:
                    task.cancel()
                await asyncio.gather(*workers, return_exceptions=True)


async def check_fallback():
    """校对失败保留原文，新录音打断旧输出。"""
    session = Session(None, load_role())
    with patch('util.llm.polish._client', side_effect=TimeoutError):
        assert polish(session, '测试原文', None) == '测试原文'
    state = ClientState()
    state.send_status = Mock()
    state.session = session
    with patch.object(text_output, 'switch_input', return_value=(True, None)), \
         patch.object(text_output, 'polish', side_effect=lambda *args: session.cancelled.set()), \
         patch.object(text_output, 'type_text') as out:
        await text_output.process_result(state, session, '中断测试')
        out.assert_not_called()


if __name__ == '__main__':
    check_screenshot()
    check_segments()
    asyncio.run(asyncio.wait_for(check_pipeline(), 10))
    asyncio.run(check_fallback())
    print('听写、截图校对、上屏和中断检查通过')
