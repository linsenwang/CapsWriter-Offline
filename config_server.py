# coding: utf-8
"""rmsh 常驻识别服务配置。"""


class ServerConfig:
    """Qwen3-ASR 负责听写，Ollama 负责截图校对。"""

    addr = '0.0.0.0'
    port = 6016
    model_path = 'Qwen/Qwen3-ASR-1.7B'
    backend = 'resident_vllm'
    ollama_model = 'qwen3.5:9b'
    log_level = 'INFO'
