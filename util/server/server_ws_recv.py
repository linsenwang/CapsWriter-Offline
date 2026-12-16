# coding: utf-8
"""
WebSocket 接收处理模块

处理客户端发送的音频数据，进行分段和缓冲，提交到识别队列。
"""

import json
import time
from collections import deque
from base64 import b64decode

import websockets

from util.server.server_cosmic import console, Cosmic
from util.server.server_classes import Task
from util.constants import AudioFormat
from util.common.opus import PROTOCOL, OpusDecoder
from util.tools.my_status import Status
from . import logger



# 麦克风接收状态指示器
status_mic = Status('正在接收音频', spinner='point')


class AudioCache:
    """
    音频缓冲区
    
    用于缓存接收到的音频数据，直到达到分段阈值后提交处理。
    """
    def __init__(self):
        self.decoder = None
        self.chunks: bytes = b''    # 音频数据缓冲
        self.offset: float = 0.0    # 当前偏移时间（秒）
        self.byte_count: int = 0    # 累计接收字节数
    
    @property
    def duration(self) -> float:
        """缓冲区音频时长（秒）"""
        return AudioFormat.bytes_to_seconds(len(self.chunks))
    
    @property
    def total_duration(self) -> float:
        """累计接收的音频总时长（秒）"""
        return AudioFormat.bytes_to_seconds(self.byte_count)
    
    def reset(self) -> None:
        """重置缓冲区"""
        self.decoder = None
        self.chunks = b''
        self.offset = 0.0
        self.byte_count = 0


async def message_handler(websocket, message: dict, cache: AudioCache) -> None:
    """
    处理客户端发送的音频消息
    
    根据消息中的分段参数，将音频数据分段后提交到识别队列。
    """
    queue_in = Cosmic.queue_in

    global status_mic
    source = message['source']
    is_final = message['is_final']
    is_start = not bool(cache.chunks)

    # 获取 id
    task_id = message['task_id']
    socket_id = str(websocket.id)
    context = message.get('context', '')

    # 从消息中获取分段参数（由客户端决定）
    seg_duration = message['seg_duration']
    seg_overlap = message['seg_overlap']
    seg_threshold = seg_duration + seg_overlap * 2

    try:
        # 文件转录仍用原始音频。解压后再计数、切片，保持识别器输入格式不变。
        data = b64decode(message['data'], validate=True)
        if source == 'mic' and getattr(websocket, 'subprotocol', None) == PROTOCOL:
            if cache.decoder is None:
                cache.decoder = OpusDecoder()
            remaining = message['audio_bytes'] - cache.byte_count if is_final else None
            data = cache.decoder.decode(data, is_final, remaining)
        cache.chunks += data
        cache.byte_count += len(data)

        if not is_final:
            # 打印状态消息
            if source == 'mic':
                status_mic.start()
            if source == 'file' and is_start:
                console.print('正在接收音频文件...')
                logger.info(f"开始接收音频文件，任务ID: {task_id}")

            # 若缓冲已达到分段阈值，将片段作为任务提交
            segment_bytes = AudioFormat.seconds_to_bytes(seg_duration + seg_overlap)
            stride_bytes = AudioFormat.seconds_to_bytes(seg_duration)
            
            while cache.duration >= seg_threshold:
                segment_data = cache.chunks[:segment_bytes]
                cache.chunks = cache.chunks[stride_bytes:]
                
                task = Task(
                    source=source,
                    data=segment_data,
                    offset=cache.offset,
                    task_id=task_id,
                    socket_id=socket_id,
                    overlap=seg_overlap,
                    is_final=False,
                    time_start=message['time_start'],
                    time_submit=time.time(),
                    context=context
                )
                cache.offset += seg_duration
                queue_in.put(task)
                logger.debug(
                    f"提交音频片段，任务ID: {task_id}, "
                    f"偏移: {cache.offset}s, 缓冲区: {len(cache.chunks)} bytes"
                )

        else:  # is_final
            expected = message.get('audio_bytes')
            if expected is not None and expected != cache.byte_count:
                raise ValueError(
                    f"录音 {task_id} 长度不一致，预期 {expected} 字节，收到 {cache.byte_count} 字节"
                )
            if source == 'mic':
                status_mic.stop()
            elif source == 'file':
                print(f'音频文件接收完毕，时长 {cache.total_duration:.2f}s')
                logger.info(f"音频文件接收完毕，任务ID: {task_id}, 时长: {cache.total_duration:.2f}s")

            # 提交最终片段
            task = Task(
                source=source,
                data=cache.chunks,
                offset=cache.offset,
                task_id=task_id,
                socket_id=socket_id,
                overlap=seg_overlap,
                is_final=True,
                time_start=message['time_start'],
                time_submit=time.time(),
                context=context
            )
            queue_in.put(task)
            Cosmic.last_task_submit_time = time.time()
            logger.debug(f"提交最终片段，任务ID: {task_id}, 数据大小: {len(cache.chunks)} bytes")

            # 重置缓冲区
            cache.reset()

    except Exception as e:
        logger.error(f"音频数据处理错误，任务ID: {task_id}: {e}", exc_info=True)
        raise


async def ws_recv(websocket) -> None:
    """
    WebSocket 接收主函数
    
    处理单个客户端连接，接收音频数据并分发处理。
    """
    global status_mic

    # 登记 socket 到连接池
    sockets = Cosmic.sockets
    sockets_id = Cosmic.sockets_id
    socket_id = str(websocket.id)
    sockets[socket_id] = websocket
    sockets_id.append(socket_id)
    console.print(f'接客了：{websocket}\n', style='yellow')
    logger.info(f"新客户端连接: {websocket}, ID: {socket_id}")

    # 同一连接内按任务隔离，限制未完成任务数量，忽略旧版客户端迟到的帧。
    caches = {}
    completed = deque(maxlen=64)

    # 接收并处理消息
    try:
        async for message in websocket:
            # 解析 JSON 消息
            message = json.loads(message)
            task_id = message['task_id']
            if task_id in completed:
                logger.warning(f"丢弃已结束任务的迟到音频：{task_id}")
                continue
            if task_id not in caches:
                if len(caches) >= 8:
                    raise ValueError("同一连接未完成的录音过多")
                caches[task_id] = AudioCache()
            await message_handler(websocket, message, caches[task_id])
            if message['is_final']:
                del caches[task_id]
                completed.append(task_id)

        console.print("ConnectionClosed...")
        logger.info(f"客户端正常关闭连接: {socket_id}")
        
    except websockets.ConnectionClosed:
        console.print("ConnectionClosed...")
        logger.warning(f"客户端连接已关闭: {socket_id}")
    except websockets.InvalidState:
        console.print("InvalidState...")
        logger.error(f"WebSocket 状态异常: {socket_id}")
    except Exception as e:
        console.print("Exception:", e)
        logger.error(f"WebSocket 接收异常，客户端ID {socket_id}: {e}", exc_info=True)
    finally:
        # 清理资源
        status_mic.stop()
        status_mic.on = False
        sockets.pop(socket_id, None)
        if socket_id in sockets_id:
            sockets_id.remove(socket_id)
        
        # 清理识别结果缓存，防止内存泄漏
        from util.server.server_recognize import clear_results_by_socket_id
        clear_results_by_socket_id(socket_id)
        
        logger.debug(f"客户端资源已清理: {socket_id}")
