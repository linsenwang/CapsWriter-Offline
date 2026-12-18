# coding: utf-8
"""当前听写会话和外部状态通知。"""
import asyncio
import json
import socket
import time
from dataclasses import dataclass, field
from threading import Event
from uuid import uuid4

from config_client import BASE_DIR, ClientConfig as Config
from . import logger


@dataclass
class Session:
    """把截图、连接和取消信号绑定到同一条听写。"""

    websocket: object
    role: object
    task_id: str = field(default_factory=lambda: uuid4().hex)
    started: float = field(default_factory=time.time)
    cancelled: Event = field(default_factory=Event)
    screenshot: object = None
    peak: float = 0.0
    failed: bool = False


class ClientState:
    """仅在客户端事件循环中修改录音状态。"""

    def __init__(self):
        self.loop = asyncio.get_running_loop()
        self.audio = asyncio.Queue()
        self.commands = asyncio.Queue()
        self.websocket = None
        self.session = None
        self.recording = False
        self.current_mic_name = ''
        self.stream = None

    def cancel(self):
        """中断尚未结束的校对和上屏。"""
        if self.session:
            self.session.cancelled.set()

    def write_status(self):
        """原子更新 SwiftBar 读取的状态文件。"""
        data = dict(recording=self.recording, timestamp=time.time(),
                    recording_start_time=self.session.started if self.recording else 0.0)
        try:
            tmp = BASE_DIR / 'status.json.tmp'
            tmp.write_text(json.dumps(data), encoding='utf-8')
            tmp.replace(BASE_DIR / 'status.json')
        except OSError as exc:
            logger.warning(f'写入录音状态失败：{exc}')

    async def heartbeat(self):
        """空闲时也刷新菜单栏状态。"""
        while True:
            self.write_status()
            await asyncio.sleep(10)

    def send_status(self, kind, message):
        """通知 Hammerspoon 显示进度。"""
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.sendto(f'STATUS:{kind}|{message}'.encode(), Config.udp_status_target)
        except OSError as exc:
            logger.warning(f'状态回传失败：{exc}')


_state = None


def get_state():
    """首次在运行中的事件循环内创建全局状态。"""
    global _state
    if _state is None:
        _state = ClientState()
    return _state
