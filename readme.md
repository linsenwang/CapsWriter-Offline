# CapsWriter 语音输入

Mac 和 iPhone 共用同一台语音识别服务。

## iOS 语音键盘

用 Xcode 打开 [CapsWriter 工程](ios/CapsWriter.xcodeproj)，安装后授权麦克风、连上 Tailscale，并为 CapsWriter 键盘开启「允许完全访问」。在输入框内切到该键盘，点「开始听写」，说完点「结束并输入」。详见[安装、权限和验证步骤](ios/README.md)。

## Mac 客户端

按住 Hammerspoon 的听写键说话，松开后自动校对并输入。按 Esc 或开始下一次录音可以中断上一条输出。

- 听写键由 `~/.hammerspoon/lib/shortcuts.lua` 的 `dictate` 控制。Hammerspoon 负责录音控制、聚焦窗口截图、客户端自启和远端唤醒。需要麦克风、辅助功能和屏幕录制权限。
- 使用 Hammerspoon 指定的 Python 安装 `requirements-client.txt`。入口为 `core_client.py`，不要用 PM2 启动 Mac 客户端。
- 上屏时用 macOS 原生 Unicode 事件分段输入，保留当前输入法和剪贴板。文字发给开始上屏时的前台应用。输入过程中切换到其他应用会停止后续输入，同一应用内切换窗口或输入框无法检测。为避免误发消息，换行会转成空格。
- `config_client.py` 配置服务器、设备顺序、空闲释放和截图压缩。优先使用 Wireless Mic Rx，其次使用 AirPods Pro 2，最后尝试系统默认输入。空闲 10 秒释放麦克风。
- 录音开始时 Hammerspoon 截取聚焦窗口。松键后，客户端在识别期间读取临时文件并删除，截图按比例缩到长边最多 **1280 像素**。JPEG 质量为 90，设 `screenshot_jpeg_quality = 0` 可用 PNG。
- `LLM/default.py` 配置校对模型、提示词和截图尺寸，下一次录音时加载修改。关闭截图需同时设置该文件的 `enable_screenshot = False` 和 Hammerspoon 的 `screenshotEnabled = false`。其他 Python 配置改动需要重启对应进程。
- 音频由 WebSocket 发送到 rmsh，校对时识别文字、截图、应用名和窗口标题发给该机 Ollama。截图可能包含隐私信息。默认不写录音、日记和听写正文。校对失败或偏离口述时使用识别原文。
- 本机 UDP 6018 接收 START、STOP、PING、CANCEL 和 STOP_LLM，6019 回传处理状态。`status.json` 供 SwiftBar 读取。日志在 `logs/` 下。

## rmsh 服务端

远端目录为 `~/Downloads/CapsWriter-Offline`。PM2 的 `capswriter-server` 使用 `.venv-qwen3/bin/python core_server.py`，主环境依赖见 `requirements-server.txt`。服务端部署只需要服务端代码和共用模块。

- WebSocket 监听 6016，优先协商 `capswriter.opus.v1`，也接受原始 float32 音频。按 60 秒分段并重叠 4 秒，合并后处理数字和中英间距。只处理麦克风听写。
- 识别子进程复用 rmsh 上的 Qwen3-ASR-1.7B。常驻 vLLM 使用已有的 mineru 环境和本地模型缓存，详细路径在 `util/qwen_asr_hf/resident_client.py`。保留本机共享推理套接字和 Transformers 回退。
- `config_server.py` 管理 11434 上的 Ollama 模型 `qwen3.5:9b` 随服务加载和释放。只向可信网络开放识别和校对端口。

检查服务状态可运行 `ssh rmsh 'pm2 pid capswriter-server && ollama ps'`。

## 验证

在 Mac 项目根目录执行。测试使用示例截图、模拟音频设备和本机回环连接，不向当前窗口输入文字。

```sh
PYTHONPATH=. python tests/verify_dictation.py
PYTHONPATH=. python tests/verify_opus.py
```
