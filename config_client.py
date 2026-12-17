# coding: utf-8
"""Mac 语音输入配置。修改后重启客户端生效。"""

import os

__version__ = '2.5-alpha'
BASE_DIR = os.path.dirname(os.path.abspath(__file__))


class ClientConfig:
    """由 Hammerspoon 控制录音，交给 rmsh 识别并结合截图校对后上屏。"""

    # WebSocket 使用实际地址，SSH 别名 rmsh 仅用于唤醒远端服务。
    addr = '100.97.117.78'
    port = '6016'
    log_level = 'INFO'

    # 按住听写键说话，松开停止。快捷键由 Hammerspoon 的 dictate 配置管理。
    shortcuts = []
    udp_control = True
    udp_control_addr = '127.0.0.1'
    udp_control_port = 6018
    udp_status_target = ('127.0.0.1', 6019)
    threshold = 0.3

    # 按顺序选择设备，均不可用时回退到系统默认麦克风。
    mic_devices = [
        {'name': 'Wireless Mic Rx', 'gain': 20.0},
        {'name': 'AirPods Pro 2', 'gain': 4.0},
    ]
    audio_agc = True
    mic_opus = True
    mic_seg_duration = 60
    mic_seg_overlap = 4
    idle_exit_enabled = True  # 空闲时释放麦克风，保留服务连接
    idle_timeout = 10
    idle_check_interval = 1

    # 模拟打字，自动切换并恢复输入法。
    paste = False
    restore_clip = False
    switch_input_method = True
    trash_punc = '，。,.'
    save_audio = False
    save_transcript = False

    # 只用默认角色结合聚焦窗口截图校对，不触发翻译或助理。
    llm_enabled = True
    llm_default_only = True
    screenshot_jpeg_quality = 90  # 1～100，设为 0 则无损传输 PNG

    # 其他扩展功能默认关闭。
    hot = False
    hot_rule = False
    voice_commands = []
    traditional_convert = False
    enable_tray = False
    udp_broadcast = False

    # 连接超时与重试间隔（秒）
    ws_connect_timeout = 10
    ws_ping_interval = 20
    ws_ping_timeout = 10
    ws_retry_delay = 2.0
    ws_max_retries = 5

    # 自适应响度补偿。关闭后才使用固定增益或峰值归一化。
    audio_agc_target_db = -20.0
    audio_agc_max_gain_db = 30.0
    audio_agc_min_gain_db = -12.0
    audio_agc_gate_db = -55.0
    audio_agc_attack = 0.15
    audio_agc_release = 2.5
    audio_gain = 20.0
    default_device_gain = 2
    mic_device_gains = {}
    audio_normalize = False
    audio_normalize_target = 0.95

    # 兼容按需启用的扩展及文件转录。
    context = ''
    hot_thresh = 0.85
    hot_similar = 0.6
    hot_rectify = 0.6
    llm_stop_key = 'esc'
    traditional_locale = 'zh-hant'
    udp_broadcast_targets = [('127.255.255.255', 6017)]
    save_audio_limit = 0
    audio_name_len = 20
    file_seg_duration = 60
    file_seg_overlap = 4
    file_save_srt = True
    file_save_txt = True
    file_save_json = True
    file_save_merge = False
