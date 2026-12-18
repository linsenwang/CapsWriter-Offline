# coding: utf-8
"""rmsh 听写服务入口。"""
import asyncio
import multiprocessing
from concurrent.futures import ProcessPoolExecutor

import websockets

from config_server import ServerConfig as Config
from util.common.lifecycle import lifecycle
from util.common.opus import protocols
from util.logger import setup_logger
from util.server.ollama_lifecycle import ollama_lifecycle
from util.server.server_cosmic import Cosmic, load_model
from util.server.server_ws_recv import ws_recv


async def main():
    """就绪后开始监听，退出时回收模型与进程。"""
    logger = setup_logger('server', Config.log_level)
    lifecycle.initialize()
    with lifecycle.resources:
        Cosmic.pool = ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context('spawn'))
        lifecycle.register_on_shutdown(Cosmic.pool.shutdown)
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(Cosmic.pool, load_model)
        if lifecycle.is_shutting_down:
            return
        if Config.ollama_model:
            lifecycle.register_on_shutdown(ollama_lifecycle.unload)
            await loop.run_in_executor(None, ollama_lifecycle.initialize, Config.ollama_model)
        async with websockets.serve(ws_recv, Config.addr, Config.port,
                                    subprotocols=protocols(False), max_size=2**20):
            logger.info(f'语音服务已就绪，端口 {Config.port}')
            await lifecycle.shutdown.wait()


if __name__ == '__main__':
    asyncio.run(main())
