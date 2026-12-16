# coding: utf-8
"""在项目根目录运行 PYTHONPATH=. python tests/verify_opus.py 验证麦克风传输。"""

import numpy as np

from util.common.opus import OpusDecoder, OpusEncoder, PACKET_BYTES, PROTOCOL, protocols


def round_trip(count: int) -> None:
    """模拟 50 毫秒采集块，检查音频头尾、采样对齐和分批传输。"""
    source = (0.4 * np.sin(np.arange(count) * 0.1)).astype(np.float32)
    encoder = OpusEncoder()
    decoder = OpusDecoder()
    result = bytearray()
    for start in range(0, count, 800):
        batch = encoder.encode(source[start:start + 800].tobytes(), False)
        if batch:
            result.extend(decoder.decode(batch, False))
    tail = encoder.encode(b'', True)
    result.extend(decoder.decode(tail, True, source.nbytes - len(result)))
    assert len(result) == source.nbytes
    if count >= 3200:
        assert np.corrcoef(source, np.frombuffer(result, np.float32))[0, 1] > 0.98


def reject_broken_tail() -> None:
    """验证尾部去填充不会掩盖丢帧、重复帧或包截断。"""
    data = OpusEncoder().encode(bytes(800 * 4), True)
    for broken in (data[:-1], data[:-PACKET_BYTES], data + data[-PACKET_BYTES:]):
        try:
            OpusDecoder().decode(broken, True, 800 * 4)
        except ValueError:
            continue
        raise AssertionError('未拦截异常尾帧')


if __name__ == '__main__':
    assert protocols(True) == protocols(False) == (PROTOCOL, 'binary')
    for length in (0, 1, 215, 216, 217, 320, 800, 3199, 3200, 3201, 178400, 1200001):
        round_trip(length)
    reject_broken_tail()
    print('Opus 编解码和完整性检查通过')
