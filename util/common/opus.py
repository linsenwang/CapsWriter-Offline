# coding: utf-8
"""麦克风传输使用的 Opus 编解码。每次录音独立维护编解码状态。"""

from functools import lru_cache
from struct import pack

import numpy as np

from util.constants import AudioFormat

PROTOCOL = 'capswriter.opus.v1'
# 单声道，32 kbps 固定码率，每帧 20 毫秒。
FRAME_SAMPLES = 320
PACKET_BYTES = 80
# OpusHead 用 48 kHz 标记预跳过的采样数，libopus 默认延迟为 6.5 毫秒。
HEADER = pack('<8sBBHIhB', b'OpusHead', 1, 1, 312, 16000, 0, 0)


@lru_cache(maxsize=2)
def protocols(encode: bool) -> tuple:
    """只在本端可用时声明 Opus，兼容只支持原始音频的对端。"""
    try:
        if encode:
            OpusEncoder()
        else:
            OpusDecoder()
    except (ImportError, OSError, ValueError, RuntimeError):
        return ('binary',)
    return (PROTOCOL, 'binary')


class OpusEncoder:
    """将 16 kHz 单声道 float32 编码成定长包，合并小包减少网络开销。"""

    def __init__(self):
        import av

        self.codec = av.CodecContext.create('libopus', 'w')
        self.codec.sample_rate = AudioFormat.SAMPLE_RATE
        self.codec.layout = 'mono'
        self.codec.format = 'flt'
        self.codec.bit_rate = 32000
        self.codec.options = {'vbr': 'off', 'frame_duration': '20'}
        self.codec.open()
        if self.codec.frame_size != FRAME_SAMPLES or self.codec.extradata != HEADER:
            raise ValueError('Opus 编码参数与传输协议不符')
        self.pending = bytearray()

    def encode(self, pcm: bytes, final: bool) -> bytes:
        """每约 200 毫秒发一批，结束时立即冲刷尾帧和编码器延迟。"""
        import av

        self.pending.extend(pcm)
        if not final and len(self.pending) < AudioFormat.seconds_to_bytes(0.2):
            return b''
        packets = []
        if self.pending:
            samples = np.frombuffer(self.pending, dtype=np.float32).reshape(1, -1)
            frame = av.AudioFrame.from_ndarray(samples, format='flt', layout='mono')
            frame.sample_rate = AudioFormat.SAMPLE_RATE
            packets.extend(self.codec.encode(frame))
            self.pending = bytearray()
        if final:
            packets.extend(self.codec.encode(None))
        if any(packet.size != PACKET_BYTES for packet in packets):
            raise ValueError('Opus 编码包长度异常')
        return b''.join(bytes(packet) for packet in packets)


class OpusDecoder:
    """恢复识别器所需的 16 kHz 单声道 float32，去除编码延迟和尾部补零。"""

    def __init__(self):
        import av

        self.codec = av.CodecContext.create('libopus', 'r')
        self.codec.extradata = HEADER
        self.codec.open()
        self.resampler = av.AudioResampler(format='flt', layout='mono', rate=AudioFormat.SAMPLE_RATE)

    def decode(self, data: bytes, final: bool, remaining: int = None) -> bytes:
        """尾部最多去掉不足一帧的填充，整帧缺失或重复均视为传输错误。"""
        import av

        if len(data) % PACKET_BYTES or len(data) > 500 * PACKET_BYTES:
            raise ValueError('Opus 音频包长度异常')
        output = bytearray()
        for pos in range(0, len(data), PACKET_BYTES):
            packet = av.Packet(data[pos:pos + PACKET_BYTES])
            for frame in self.codec.decode(packet):
                for chunk in self.resampler.resample(frame):
                    output.extend(chunk.to_ndarray().tobytes())
        if final:
            for chunk in self.resampler.resample(None):
                output.extend(chunk.to_ndarray().tobytes())
            if (remaining is None or remaining < 0 or remaining % AudioFormat.BYTES_PER_SAMPLE
                    or not 0 <= len(output) - remaining < FRAME_SAMPLES * AudioFormat.BYTES_PER_SAMPLE):
                raise ValueError('Opus 尾帧与录音原始长度不一致')
            del output[remaining:]
        return bytes(output)
