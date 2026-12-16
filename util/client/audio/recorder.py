# coding: utf-8
"""
音频录制模块

提供 AudioRecorder 类用于管理录音会话，包括开始录音、
发送音频数据到服务端、结束录音等功能。
"""

from __future__ import annotations

import asyncio
import base64
import json
import uuid
from typing import TYPE_CHECKING, Optional

import numpy as np

from config_client import ClientConfig as Config
from util.client.state import console
from util.client.audio.file_manager import AudioFileManager
from util.client.audio.processing import apply_audio_gain, create_agc
from . import logger

if TYPE_CHECKING:
    from util.client.state import ClientState

# 日志记录器


class AudioRecorder:
    """
    音频录制器
    
    管理一次完整的录音会话，包括：
    - 从音频流接收数据
    - 可选地保存到本地文件
    - 将音频数据发送到识别服务端
    """
    
    def __init__(self, state: 'ClientState'):
        """
        初始化录制器
        
        Args:
            state: 客户端状态实例
        """
        self.state = state
        self.task_id: Optional[str] = None
        self._file_manager: Optional[AudioFileManager] = None
        self._start_time: float = 0.0
        self._duration: float = 0.0
        self._cache: list = []
        # 自适应响度补偿（启用 audio_agc 时代替固定增益）
        self._agc = create_agc(48000)
        self._socket = None
        self._failed = False
        self._audio_bytes = 0

    def _resolve_gain(self) -> float:
        """
        根据当前麦克风设备名称解析应使用的增益值。

        如果回退到了系统默认设备（rank == 0），优先使用 default_device_gain；
        否则优先从 mic_devices（一体化配置）中查找匹配的增益；
        未匹配时回退到旧版 mic_device_gains 字典；
        仍无匹配时回退到全局 audio_gain。
        """
        mic_name = self.state.current_mic_name
        if not mic_name:
            return Config.audio_gain

        # 回退到系统默认设备时的专属增益
        if self.state.current_mic_rank == 0:
            default_gain = getattr(Config, 'default_device_gain', None)
            if default_gain is not None:
                logger.debug(f"系统默认麦克风 '{mic_name}' 使用 default_device_gain = {default_gain}")
                return float(default_gain)
            return Config.audio_gain

        mic_lower = mic_name.lower()

        # 优先使用新版一体化配置 mic_devices
        mic_devices = getattr(Config, 'mic_devices', None)
        if mic_devices and isinstance(mic_devices, (list, tuple)):
            for entry in mic_devices:
                if isinstance(entry, dict):
                    name_fragment = entry.get('name', '')
                    gain = entry.get('gain')
                    if isinstance(name_fragment, str) and name_fragment.lower() in mic_lower and gain is not None:
                        logger.debug(f"麦克风 '{mic_name}' 匹配 mic_devices 配置 '{name_fragment}' = {gain}")
                        return float(gain)
                elif isinstance(entry, str) and entry.lower() in mic_lower:
                    # 字符串条目没有专属增益，继续向下查找其他匹配
                    pass

        # 回退到旧版 mic_device_gains 字典
        device_gains = getattr(Config, 'mic_device_gains', None)
        if device_gains and isinstance(device_gains, dict):
            for name_fragment, gain in device_gains.items():
                if isinstance(name_fragment, str) and name_fragment.lower() in mic_lower:
                    logger.debug(f"麦克风 '{mic_name}' 匹配 mic_device_gains 配置 '{name_fragment}' = {gain}")
                    return float(gain)

        return Config.audio_gain

    def _process_audio(self, audio_data: np.ndarray) -> np.ndarray:
        """对音频数据应用响度补偿（AGC / 峰值归一化 / 固定增益，含软限幅）"""
        if getattr(Config, 'audio_agc', False):
            return self._agc.process(audio_data)
        gain = self._resolve_gain()
        return apply_audio_gain(
            audio_data,
            normalize=Config.audio_normalize,
            normalize_target=Config.audio_normalize_target,
            gain=gain,
        )
    
    def _enqueue(self, message: dict) -> None:
        """按采集顺序排队，网络积压时仍继续保存本地录音。"""
        if message['is_final']:
            message['audio_bytes'] = self._audio_bytes
        if self._failed and not message['is_final']:
            return
        state = self.state
        state.audio_pending.append((self, message))
        if state.audio_sender is None or state.audio_sender.done():
            state.audio_sender = asyncio.create_task(self._drain())

    async def _drain(self) -> None:
        """在客户端事件循环中串行发送，包括每条录音的结束帧。"""
        pending = self.state.audio_pending
        while pending:
            recorder, message = pending.popleft()
            await recorder._send_message(message)

    async def _send_message(self, message: dict) -> None:
        """同一录音绑定同一连接，发送失败后不再提交残缺录音。"""
        if not self._failed:
            if self._socket is None:
                self._socket = self.state.websocket
            try:
                if self._socket is None or self._socket is not self.state.websocket:
                    raise ConnectionError("识别连接未就绪或已更换")
                await asyncio.wait_for(self._socket.send(json.dumps(message)), timeout=15)
            except Exception as exc:
                self._failed = True
                logger.error(f"录音 {self.task_id} 发送失败，停止提交该条录音：{exc!r}")
                if isinstance(exc, asyncio.TimeoutError):
                    # 超时后关闭旧连接，让接收循环重连，清除服务端残留音频。
                    asyncio.create_task(self._socket.close())
        if self._failed and message['is_final']:
            self.state.pop_audio_file(self.task_id)
            self.state.send_status('DONE', '录音传输失败，请检查网络')

    async def record_and_send(self) -> None:
        """
        录音并发送数据
        
        从队列中读取音频数据，保存到文件（如果启用），
        并发送到服务端进行识别。
        """
        try:
            # 生成唯一任务 ID
            self.task_id = str(uuid.uuid1())
            logger.debug(f"创建录音任务，任务ID: {self.task_id}")
            
            self._start_time = 0.0
            self._duration = 0.0
            self._cache = []
            self._agc.reset()
            
            # 音频文件管理
            file_path = None
            if Config.save_audio:
                self._file_manager = AudioFileManager()
            
            # 从队列读取数据
            while task := await self.state.queue_in.get():
                self.state.queue_in.task_done()
                
                if task['type'] == 'begin':
                    self._start_time = task['time']
                    self.state.last_audio_peak = 0.0
                    logger.debug(f"录音开始，时间戳: {self._start_time}")
                    
                elif task['type'] == 'data':
                    # 在阈值之前积攒音频数据
                    if task['time'] - self._start_time < Config.threshold:
                        self._cache.append(task['data'])
                        continue
                    
                    # 创建音频文件
                    if Config.save_audio and self._file_manager and file_path is None:
                        file_path, _ = self._file_manager.create(
                            task['data'].shape[1],
                            self._start_time
                        )
                        self.state.register_audio_file(self.task_id, file_path)
                        logger.debug(f"创建音频文件: {file_path}")
                    
                    # 获取音频数据
                    if self._cache:
                        self._cache.append(task['data'])
                        data = np.concatenate(self._cache)
                        self._cache.clear()
                    else:
                        data = task['data']
                    
                    # 记录原始输入峰值（用于识别为空时判断麦克风是否根本没采到声音）
                    self.state.last_audio_peak = max(
                        self.state.last_audio_peak, float(np.abs(data).max())
                    )
                    
                    # 应用音频处理（增益/归一化）
                    data = self._process_audio(data)
                    
                    # 保存音频至本地文件
                    self._duration += len(data) / 48000
                    if Config.save_audio and self._file_manager:
                        self._file_manager.write(data)
                    
                    # 发送音频数据用于识别
                    audio = np.mean(data[::3], axis=1).tobytes()
                    self._audio_bytes += len(audio)
                    message = {
                        'task_id': self.task_id,
                        'seg_duration': Config.mic_seg_duration,
                        'seg_overlap': Config.mic_seg_overlap,
                        'is_final': False,
                        'time_start': self._start_time,
                        'time_frame': task['time'],
                        'source': 'mic',
                        'data': base64.b64encode(audio).decode('utf-8'),
                        'context': Config.context,
                    }
                    self._enqueue(message)
                    
                elif task['type'] == 'finish':
                    # 如果有缓存的数据未发送，先发送缓存
                    if self._cache:
                        data = np.concatenate(self._cache)
                        self._cache.clear()
                        
                        # 记录原始输入峰值（用于识别为空时判断麦克风是否根本没采到声音）
                        self.state.last_audio_peak = max(
                            self.state.last_audio_peak, float(np.abs(data).max())
                        )
                        
                        # 应用音频处理（增益/归一化）
                        data = self._process_audio(data)
                        
                        self._duration += len(data) / 48000
                        if Config.save_audio and self._file_manager:
                            self._file_manager.write(data)

                        audio = np.mean(data[::3], axis=1).tobytes()
                        self._audio_bytes += len(audio)
                        message = {
                            'task_id': self.task_id,
                            'seg_duration': Config.mic_seg_duration,
                            'seg_overlap': Config.mic_seg_overlap,
                            'is_final': False,
                            'time_start': self._start_time,
                            'time_frame': task['time'],
                            'source': 'mic',
                            'data': base64.b64encode(audio).decode('utf-8'),
                            'context': Config.context,
                        }
                        self._enqueue(message)

                    # 完成写入本地文件
                    if Config.save_audio and self._file_manager:
                        self._file_manager.finish()
                        logger.debug("完成音频文件写入")
                    
                    console.print(f'任务标识：{self.task_id}')
                    console.print(f'    录音时长：{self._duration:.2f}s')
                    logger.info(f"录音任务完成，任务ID: {self.task_id}, 时长: {self._duration:.2f}s")
                    if getattr(Config, 'audio_agc', False):
                        logger.debug(
                            f"AGC 结束增益: {self._agc.gain_db:.1f} dB "
                            f"({self._agc.gain:.2f}x)"
                        )
                    
                    # 告诉服务端音频片段结束了
                    message = {
                        'task_id': self.task_id,
                        'seg_duration': Config.mic_seg_duration,
                        'seg_overlap': Config.mic_seg_overlap,
                        'is_final': True,
                        'time_start': self._start_time,
                        'time_frame': task['time'],
                        'source': 'mic',
                        'data': '',
                        'context': Config.context,
                    }
                    self._enqueue(message)
                    break
                    
        except Exception as e:
            logger.error(f"录音任务错误: {e}", exc_info=True)
    
    def get_file_manager(self) -> Optional[AudioFileManager]:
        """获取当前的文件管理器"""
        return self._file_manager
