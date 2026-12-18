# coding: utf-8
"""客户端与服务端的信号处理和退出清理。"""
import asyncio
import signal
from contextlib import ExitStack


class LifecycleManager:
    """监听退出信号，按注册逆序释放资源。"""

    def __init__(self):
        self.resources = ExitStack()

    def initialize(self):
        """在主事件循环内安装退出处理器。"""
        self.shutdown = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, self.shutdown.set)
            self.register_on_shutdown(loop.remove_signal_handler, sig)

    def register_on_shutdown(self, callback, *args):
        """注册同步清理回调。"""
        self.resources.callback(callback, *args)

    def request_shutdown(self):
        """通知主循环退出。"""
        self.shutdown.set()

    @property
    def is_shutting_down(self):
        """查询程序是否已请求退出。"""
        return self.shutdown.is_set()

    async def run(self, *workers):
        """后台任务失败或收到退出信号时，取消其他任务并传播错误。"""
        tasks = [asyncio.create_task(coro) for coro in (*workers, self.shutdown.wait())]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            self.shutdown.set()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


lifecycle = LifecycleManager()
