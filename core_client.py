# coding: utf-8
"""Mac 听写入口，由 Hammerspoon 启动。"""
import asyncio
from pynput import keyboard

from config_client import ClientConfig as Config
from util.logger import setup_logger
from util.common.lifecycle import lifecycle
from util.client.state import get_state
from util.client.audio.stream import AudioStreamManager
from util.client.audio.recorder import send_audio
from util.client.udp.udp_control import UDPController, control
from util.client.websocket_manager import receive
from util.llm.polish import load_role


async def main():
    """启动控制、录音发送、远端接收和 SwiftBar 心跳。"""
    logger = setup_logger('client', Config.log_level)
    lifecycle.initialize()
    with lifecycle.resources:
        state = get_state()
        load_role()
        microphone = AudioStreamManager(state)
        lifecycle.register_on_shutdown(microphone.close)
        transport, _ = await state.loop.create_datagram_endpoint(
            lambda: UDPController(state), local_addr=(Config.udp_control_addr, Config.udp_control_port)
        )
        lifecycle.register_on_shutdown(transport.close)
        hotkey = keyboard.GlobalHotKeys({'<esc>': state.cancel})
        hotkey.start()
        lifecycle.register_on_shutdown(hotkey.stop)
        logger.info(f'听写客户端就绪，控制端口 {Config.udp_control_port}')
        try:
            await lifecycle.run(control(state, microphone), send_audio(state),
                                receive(state), state.heartbeat())
        finally:
            state.cancel()
            state.recording = False
            state.write_status()


if __name__ == '__main__':
    asyncio.run(main())
