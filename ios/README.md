# CapsWriter 语音键盘

支持 iOS 17 及以上。首次设置完成后，在支持第三方键盘的输入框里就能听写。识别由 Tailscale 上的 CapsWriter 服务完成，Mac 客户端可以关闭。

## 安装到 iPhone

1. 在 Mac 的 Xcode → Settings → Apple Accounts 登录开发账号。连接并解锁 iPhone，按系统提示信任电脑、启用开发者模式。
2. 打开 `CapsWriter.xcodeproj`，为 `CapsWriter` 和 `CapsWriterKeyboard` 的 Signing & Capabilities 选择同一个 Team，保留自动签名。若标识已被占用，在项目 Build Settings 中修改 `CAPSWRITER_APP_ID`，扩展会自动追加 `.keyboard`。
3. 选择 CapsWriter 方案和目标手机，按 ⌘R。若系统提示未受信任，在手机「设置 → 通用 → VPN 与设备管理」中信任对应开发者。已配对且已注册的手机也可从仓库根目录运行 `./ios/install.sh Sparv`。脚本支持用环境变量 `DEVELOPMENT_TEAM` 指定团队，个人签名到期后可重新签名安装。

本机再次安装可直接运行 `./ios/install.sh Sparv`。脚本优先读环境变量 `DEVELOPMENT_TEAM`，其次读取不纳入 Git 的 `ios/Signing.local.xcconfig`，两者均未设置时使用工程中的团队。

## 首次使用

1. 在手机打开 CapsWriter，允许麦克风访问。打开 Tailscale，连接识别服务所在网络，在 CapsWriter 点「测试连接」。该测试只发送 WebSocket 心跳。
2. 打开「设置 → 通用 → 键盘 → 键盘 → 添加新键盘」，选择 CapsWriter。点入刚添加的键盘，开启「允许完全访问」，供键盘连接识别服务。
3. 在主应用的试用框或备忘录里长按地球键，切换到 CapsWriter。点「开始听写」，看到红色按钮后说话，再点「结束并输入」。输入框会收到一次最终文本。点「取消」或收起键盘可丢弃本次结果。

密码、部分电话输入框及禁止第三方键盘的 App 会使用系统键盘。免跳转录音依赖 WebKit 当前行为，系统更新可能影响可用性。若测试连接成功但无法录音，先检查主应用的麦克风授权和键盘的完全访问权限，再切出并重新选择键盘。

## 快速开麦和退格

- 主应用「键盘设置」中的键盘、声波和麦克风图标旁是默认开关。开启后，下次切到键盘时自动准备麦克风。首次升级会沿用旧版已保存的选择。键盘右上角的声波图标只切换本次状态，灰色表示关闭，黄色表示准备中，主题绿表示已就绪。第一次打开仍需等待系统启动设备。
- 极速模式下键盘可见时麦克风保持开启，iOS 会显示橙点，可能影响音乐播放和蓝牙音频。空闲时直接丢弃声音，不向识别服务发音频。点亮起的声波图标或切走键盘即可释放麦克风。
- 退格轻点删一次，长按约 0.38 秒开始连删。按住左滑逐步删除，保持手指接触向右滑可逐步恢复。只恢复本次按住期间删除且输入框允许读取的内容，松手清空临时记录。
- 键盘在本机缓存最近十次启动的阶段耗时（毫秒），用于区分页面、开麦、引擎和首包延迟，不含音频或正文。

## 实现与数据范围

- [录音页](Keyboard/Capture.html) 随包分发。键盘出现时预加载并复用 WKWebView，使用本地 HTML 和虚拟 HTTPS 来源 `capswriter.invalid`，不请求网页。仅允许该主框架请求麦克风。键盘消失、采集异常或网页失去心跳时停止采集。
- [网络层](Shared/Dictation.swift) 固定连接 `ws://100.97.117.78:6016`，子协议为 `binary`。仅此 IP 配置了 ATS 例外。换 IP 要同步修改 Swift 和两个 Info.plist。连接依赖 Tailscale 隧道和访问策略，服务端没有额外的应用层认证，请勿将端口暴露到公网。
- 每 100 毫秒发送一批 16 kHz 单声道 float32 音频，最后一帧带总字节数。沿用 60 秒分段和 4 秒重叠。取消会关闭连接，已经发出的音频无法撤回。客户端不保存录音、不发送输入框内容或截图、不调用 Mac 的 Ollama 校对。仅合并换行并去除末尾逗号和句号。

方案参考 [Raycast 方案介绍](https://keyboardkit.com/blog/2026/11/20/raycast-has-solved-keyboard-dictation-without-main-app-round-trip)、[WKWebView 键盘听写演示](https://github.com/stephancill/ios-keyboard-dictation)和 [Apple 自定义键盘说明](https://developer.apple.com/library/archive/documentation/General/Conceptual/ExtensibilityPG/CustomKeyboard.html)。

## 验证

在 Mac 的仓库根目录运行。第一组不联网，第二组会把系统合成的固定测试句发给上面的识别服务。

```sh
node ios/Tests/VerifyCapture.mjs
xcodebuild -project ios/CapsWriter.xcodeproj -scheme CapsWriter \
  -destination 'generic/platform=iOS Simulator' build
```

```sh
tmp=$(mktemp -d)
say -v Tingting -o "$tmp/voice.aiff" "今天我们来测试一下语音输入，明天下午三点开会。"
afconvert -f WAVE -d LEF32@16000 -c 1 "$tmp/voice.aiff" "$tmp/voice.wav"
swiftc ios/Shared/Dictation.swift ios/Tests/VerifyDictation.swift -o "$tmp/verify"
"$tmp/verify" "$tmp/voice.wav"
```

真机检查时还应在录音中途收起键盘，确认麦克风指示消失；在等待结果时取消，确认没有追加文字；断开 Tailscale 后，确认失败提示不会导致重复输入。
