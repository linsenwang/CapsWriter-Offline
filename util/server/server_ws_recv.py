# coding: utf-8
"""麦克风音频接收、分段和最后一次结果回传。"""
import asyncio
import json
import time
from base64 import b64decode
from collections import deque
from concurrent.futures.process import BrokenProcessPool

import websockets

from util.common.lifecycle import lifecycle
from util.common.opus import PROTOCOL, OpusDecoder
from util.constants import AudioFormat
from util.tools.chinese_itn import chinese_to_num
from util.tools.format_tools import adjust_space
from . import logger
from .server_cosmic import Cosmic, recognize
from .text_merge import merge_by_text


class Recording:
    """同一连接内按任务隔离解码状态和重叠文本。"""

    def __init__(self, frame, opus):
        duration, overlap = frame['seg_duration'], frame['seg_overlap']
        if not (1 <= duration <= 120 and 0 <= overlap < duration):
            raise ValueError('无效的听写分段长度')
        self.stride = AudioFormat.seconds_to_bytes(duration)
        self.overlap = AudioFormat.seconds_to_bytes(overlap)
        self.decoder = OpusDecoder() if opus else None
        self.data = bytearray()
        self.total = 0
        self.text = ''

    def feed(self, frame):
        """校验末帧字节数，按原分段规则留出下一片的重叠部分。"""
        final = frame['is_final']
        data = b64decode(frame['data'], validate=True)
        if self.decoder:
            remaining = frame['audio_bytes'] - self.total if final else None
            data = self.decoder.decode(data, final, remaining)
        self.total += len(data)
        if final and self.total != frame.get('audio_bytes', self.total):
            raise ValueError('录音长度不一致')
        self.data.extend(data)
        while len(self.data) >= self.stride + 2 * self.overlap:
            yield bytes(self.data[:self.stride + self.overlap])
            del self.data[:self.stride]
        if final and self.data:
            yield bytes(self.data)
            self.data.clear()


async def ws_recv(ws):
    """只处理听写，推理时让出事件循环以便接收其他连接和心跳。"""
    loop = asyncio.get_running_loop()
    active = {}
    completed = deque(maxlen=64)
    try:
        async for raw in ws:
            frame = json.loads(raw)
            key = frame['task_id']
            if frame['source'] != 'mic':
                raise ValueError('只接受麦克风音频')
            if key in completed:
                continue
            if key not in active:
                if len(active) >= 8:
                    raise ValueError('未完成的录音过多')
                active[key] = Recording(frame, ws.subprotocol == PROTOCOL)
            recording = active[key]
            submitted = time.time()
            try:
                for audio in recording.feed(frame):
                    part = await loop.run_in_executor(Cosmic.pool, recognize, audio)
                    recording.text = merge_by_text(recording.text, part)
            except BrokenProcessPool:
                logger.exception('识别进程已退出，交由 PM2 重启服务')
                lifecycle.request_shutdown()
                return
            except Exception as exc:
                logger.warning(f'识别失败：{type(exc).__name__}')
                active.pop(key)
                completed.append(key)
                await ws.send(json.dumps(dict(task_id=key, is_final=True, text='', error=True)))
                continue
            if frame['is_final']:
                active.pop(key)
                completed.append(key)
                text = chinese_to_num(adjust_space(recording.text)) if recording.text else ''
                finished = time.time()
                result = dict(task_id=key, text=text, is_final=True, time_start=frame['time_start'],
                              duration=AudioFormat.bytes_to_seconds(recording.total),
                              time_submit=submitted, time_complete=finished)
                await ws.send(json.dumps(result, ensure_ascii=False))
                logger.info(f'识别完成，长度 {len(text)}，末段耗时 {finished - submitted:.3f} 秒')
    except websockets.ConnectionClosed:
        logger.info('客户端断开连接')
    except (KeyError, ValueError, TypeError):
        await ws.close(code=1007, reason='音频帧格式错误')
