# coding: utf-8
"""连接远端语音服务，重连时丢弃断线录音的残帧。"""
import asyncio
import json
import websockets

from config_client import ClientConfig as Config
from util.client import logger
from util.client.output.text_output import process_result
from util.common.opus import protocols


async def receive(state):
    """持续接收结果，长句仅在最后一次拼接完成后上屏。"""
    url = f'ws://{Config.addr}:{Config.port}'
    while True:
        try:
            async with websockets.connect(
                url, subprotocols=protocols(True) if Config.mic_opus else ['binary'],
                proxy=None, open_timeout=10, ping_interval=20, ping_timeout=10, close_timeout=5,
            ) as ws:
                state.websocket = ws
                logger.info(f'识别服务已连接，协议 {ws.subprotocol}')
                async for raw in ws:
                    result = json.loads(raw)
                    session = state.session
                    if not session or session.task_id != result['task_id'] or not result['is_final']:
                        continue
                    try:
                        if result.get('error'):
                            state.send_status('DONE', '识别失败，请重试')
                        else:
                            await process_result(state, session, result['text'])
                    finally:
                        session.screenshot = None
        except Exception as exc:
            logger.warning(f'识别连接异常，2 秒后重连：{type(exc).__name__}')
        finally:
            state.websocket = None
        await asyncio.sleep(2)
