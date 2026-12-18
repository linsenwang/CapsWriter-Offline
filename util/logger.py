# coding: utf-8
"""两端共用的本地轮转日志。"""
import logging
from datetime import date
from logging.handlers import RotatingFileHandler
from pathlib import Path


def setup_logger(name, level='INFO'):
    """每个进程只为同名日志安装一次处理器。"""
    logger = logging.getLogger(name)
    logger.setLevel(level)
    if not logger.handlers:
        folder = Path(__file__).resolve().parents[1] / 'logs'
        folder.mkdir(exist_ok=True)
        file = RotatingFileHandler(
            folder / f'{name}_{date.today():%Y%m%d}.log',
            maxBytes=10 * 1024 * 1024, backupCount=5, encoding='utf-8',
        )
        file.setFormatter(logging.Formatter(
            '%(asctime)s - %(name)s - %(levelname)s - [%(filename)s:%(lineno)d] - %(message)s'
        ))
        logger.addHandler(file)
        logger.propagate = False
    return logger


get_logger = logging.getLogger
