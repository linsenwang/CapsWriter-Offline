# coding: utf-8
"""在独立进程中加载一次 Qwen3-ASR，复用远端已有的常驻推理服务。"""
import re
import signal
import numpy as np

from config_server import ServerConfig as Config
from util.constants import AudioFormat


class Cosmic:
    """主进程管理进程池，子进程独占识别引擎。"""

    pool = None
    engine = None


def load_model():
    """加载后才开放 WebSocket 端口，避免客户端误判就绪。"""
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    from util.qwen_asr_hf import create_asr_engine
    Cosmic.engine = create_asr_engine(model_path=Config.model_path, backend=Config.backend)


def recognize(audio):
    """识别一个 16 kHz 单声道片段。"""
    if not audio:
        return ''
    stream = Cosmic.engine.create_stream()
    stream.accept_waveform(AudioFormat.SAMPLE_RATE, np.frombuffer(audio, dtype=np.float32))
    Cosmic.engine.decode_stream(stream)
    return re.sub(r'\s+', ' ', stream.result.text.replace('@@', '').strip())
