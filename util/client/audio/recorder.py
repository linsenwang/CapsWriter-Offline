# coding: utf-8
"""麦克风帧按会话顺序发送，断线后不续传残缺录音。"""
import asyncio
import base64
import json
import time

import numpy as np

from config_client import ClientConfig as Config
from util.client import logger
from util.common.opus import PROTOCOL, OpusEncoder
from .processing import LoudnessAGC


class AudioRecorder:
    """一条录音使用独立的增益状态和编码器。"""

    def __init__(self, session):
        self.session = session
        self.agc = LoudnessAGC()
        self.encoder = OpusEncoder() if session.websocket.subprotocol == PROTOCOL else None
        self.audio_bytes = 0

    async def send(self, samples):
        """把 48 kHz 输入转换为 16 kHz 单声道，None 表示录音结束。"""
        session = self.session
        final = samples is None
        audio = b''
        if not final:
            session.peak = max(session.peak, float(np.abs(samples).max()))
            audio = np.mean(self.agc.process(samples)[::3], axis=1).tobytes()
            self.audio_bytes += len(audio)
        if self.encoder:
            audio = self.encoder.encode(audio, final)
            if not audio and not final:
                return
        frame = dict(task_id=session.task_id, source='mic', is_final=final,
                     time_start=session.started, time_frame=time.time(),
                     seg_duration=Config.mic_seg_duration, seg_overlap=Config.mic_seg_overlap,
                     data=base64.b64encode(audio).decode('ascii'))
        if final:
            frame['audio_bytes'] = self.audio_bytes
        await asyncio.wait_for(session.websocket.send(json.dumps(frame)), timeout=15)


async def send_audio(state):
    """一个发送协程消费所有数据，后一次录音不能越过前一次的结束帧。"""
    recorder = None
    while True:
        session, samples = await state.audio.get()
        try:
            if session.failed:
                continue
            if session.websocket is not state.websocket or state.websocket is None:
                raise ConnectionError('录音期间识别连接已断开')
            if recorder is None or recorder.session is not session:
                recorder = AudioRecorder(session)
            await recorder.send(samples)
        except Exception as exc:
            session.failed = True
            logger.error(f'音频发送失败：{exc}')
            if session.websocket is not None:
                await session.websocket.close()
        finally:
            if samples is None:
                recorder = None
                if session.failed and session is state.session:
                    state.send_status('DONE', '录音传输失败，请检查网络')
            state.audio.task_done()
