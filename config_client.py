# coding: utf-8
"""Mac 听写配置。按键由 Hammerspoon 的 dictate 管理。"""
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


class ClientConfig:
    """音频通过 WebSocket 发送，SSH 别名仅用于 Hammerspoon 唤醒服务。"""

    addr = '100.97.117.78'
    port = 6016
    udp_control_addr = '127.0.0.1'
    udp_control_port = 6018
    udp_status_target = ('127.0.0.1', 6019)
    mic_devices = ('Wireless Mic Rx', 'AirPods Pro 2')
    idle_timeout = 10
    mic_seg_duration = 60
    mic_seg_overlap = 4
    mic_opus = True
    trash_punc = '，。,.'
    screenshot_jpeg_quality = 90  # 设为 0 使用 PNG
    log_level = 'INFO'
