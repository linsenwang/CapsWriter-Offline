# coding: utf-8
"""按需占用麦克风，监听输入设备变化。"""
import time
import sounddevice as sd

from config_client import ClientConfig as Config
from util.client import logger


class AudioStreamManager:
    """设备启停由控制协程串行调度。"""

    def __init__(self, state):
        self.state = state
        self.index = None

    def _callback(self, samples, frames, timing, flags):
        """将音频交回事件循环，丢弃已结束会话的迟到数据。"""
        if self.state.recording:
            self.state.loop.call_soon_threadsafe(self._accept, self.state.session, samples.copy())

    def _accept(self, session, samples):
        """确保结束帧之后没有同一录音的数据帧。"""
        if self.state.recording and self.state.session is session:
            self.state.audio.put_nowait((session, samples))

    def _devices(self):
        """按配置顺序列出可用设备，最后尝试系统默认麦克风。"""
        devices = sd.query_devices()
        for name in Config.mic_devices:
            for i, device in enumerate(devices):
                if device['max_input_channels'] and name.lower() in device['name'].lower():
                    yield i, device
        yield sd.default.device[0], sd.query_devices(kind='input')

    def reopen(self):
        """复用健康的音频流，空闲释放后刷新 PortAudio 的设备列表。"""
        if self.state.stream and self.state.stream.active:
            if next(self._devices())[0] == self.index:
                return
        self.close()
        # macOS 插拔设备后要重新加载 PortAudio，才能刷新音频设备列表。
        sd._terminate()
        sd._ffi.dlclose(sd._lib)
        sd._lib = sd._ffi.dlopen(sd._libname)
        sd._initialize()
        time.sleep(0.1)
        for index, device in self._devices():
            stream = None
            try:
                stream = sd.InputStream(
                    device=index, channels=min(2, device['max_input_channels']),
                    samplerate=48000, blocksize=2400, dtype='float32', callback=self._callback,
                )
                stream.start()
            except Exception as exc:
                if stream is not None:
                    stream.close()
                logger.warning(f"无法打开麦克风 {device['name']}：{exc}")
                continue
            self.index = index
            self.state.stream = stream
            self.state.current_mic_name = device['name']
            logger.info(f"使用麦克风 {device['name']}")
            return
        raise RuntimeError('没有可用的麦克风')

    def close(self):
        """释放麦克风，保留远端连接。"""
        stream, self.state.stream = self.state.stream, None
        if stream is not None:
            stream.close()
