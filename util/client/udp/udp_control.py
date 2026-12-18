# coding: utf-8
"""Hammerspoon 本地录音控制。"""
import asyncio

from config_client import ClientConfig as Config
from util.client import logger
from util.client.state import Session
from util.llm.polish import load_role
from util.tools.window_capture import capture_focused_window


class UDPController(asyncio.DatagramProtocol):
    """心跳直接应答，音频设备操作排队执行。"""

    def __init__(self, state):
        self.state = state

    def connection_made(self, transport):
        """保存本机控制端口。"""
        self.transport = transport

    def datagram_received(self, data, addr):
        """响应心跳，并接收开始、结束和中断命令。"""
        cmd = data.strip().upper()
        if cmd == b'PING':
            self.transport.sendto(f'PONG {Config.addr} {Config.port}'.encode(), addr)
        elif cmd in (b'CANCEL', b'STOP_LLM'):
            self.state.cancel()
        elif cmd in (b'START', b'STOP'):
            self.state.commands.put_nowait(cmd)


async def control(state, microphone):
    """串行打开和释放麦克风，松键时并行预取本次校对截图。"""
    while True:
        timeout = 1 if state.recording else (Config.idle_timeout if state.stream else None)
        try:
            cmd = await asyncio.wait_for(state.commands.get(), timeout=timeout)
        except asyncio.TimeoutError:
            if not state.recording:
                await asyncio.to_thread(microphone.close)
            elif state.stream is None or not state.stream.active:
                try:
                    await asyncio.to_thread(microphone.reopen)
                except Exception as exc:
                    logger.warning(f'录音中重连麦克风失败：{exc}')
            continue

        if cmd == b'START' and not state.recording:
            state.cancel()
            try:
                await asyncio.to_thread(microphone.reopen)
                state.session = Session(state.websocket, load_role())
            except Exception as exc:
                logger.error(f'启动录音失败：{exc}')
                state.send_status('DONE', '无法启动录音，请检查麦克风或配置')
                continue
            state.recording = True
        elif cmd == b'STOP' and state.recording:
            state.recording = False
            session = state.session
            if session.role.enable_screenshot:
                session.screenshot = state.loop.run_in_executor(
                    None, capture_focused_window, session.role.screenshot_max_edge, 1.0
                )
            state.audio.put_nowait((session, None))
        state.write_status()
