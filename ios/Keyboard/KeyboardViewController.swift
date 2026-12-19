import UIKit

/// 只在输入框仍与开始听写时相同时插入结果。
@MainActor
final class KeyboardViewController: UIInputViewController {
    private enum Phase { case idle, starting, recording, stopping, waiting }
    private var phase = Phase.idle
    private let recorder = Recorder()
    private var job: Dictation?
    private var document: UUID?
    private var worker: Task<Void, Never>?
    private var timer: Timer?
    private var deadline = Date.distantFuture
    private var started = Date()
    private var heardAudio = false

    private let status = UILabel()
    private let meter = LevelMeter()
    private let action = UIButton(type: .system)
    private let fast = UIButton(type: .system)
    private var pulse: Timer?
    private let cancel = UIButton(type: .system)
    private let keys = UIStackView()
    private let accent = UIColor(red: 0.04, green: 0.43, blue: 0.39, alpha: 1)

    override func viewDidLoad() {
        super.viewDidLoad()
        recorder.onMessage = { [weak self] in self?.receive($0, data: $1, rms: $2) }
        status.font = .monospacedDigitSystemFont(ofSize: 14, weight: .medium)
        status.adjustsFontSizeToFitWidth = true
        status.minimumScaleFactor = 0.72
        status.textColor = .secondaryLabel
        cancel.setTitle("取消", for: .normal)
        cancel.addAction(UIAction { [weak self] _ in self?.reset("已取消") }, for: .touchUpInside)
        cancel.tintColor = .label
        fast.addAction(UIAction { [weak self] _ in
            guard let self, self.phase == .idle else { return }
            self.setFast(!self.recorder.standby)
        }, for: .touchUpInside)
        fast.widthAnchor.constraint(equalToConstant: 46).isActive = true
        fast.setImage(UIImage(systemName: "waveform"), for: .normal)
        fast.accessibilityLabel = "本次极速开麦"
        fast.accessibilityHint = "打开后键盘显示期间保持麦克风开启，空闲音频丢弃"
        fast.setContentCompressionResistancePriority(.required, for: .horizontal)
        let header = UIStackView(arrangedSubviews: [status, meter, fast, cancel])
        header.spacing = 8
        cancel.setContentCompressionResistancePriority(.required, for: .horizontal)
        meter.isOpaque = false
        meter.contentMode = .redraw
        meter.tintColor = accent
        meter.isHidden = true
        meter.setContentHuggingPriority(.defaultLow, for: .horizontal)
        status.setContentHuggingPriority(.defaultHigh, for: .horizontal)
        action.addAction(UIAction { [weak self] _ in self?.tap() }, for: .touchUpInside)

        keys.distribution = .fillEqually
        keys.spacing = 6
        let globe = addKey(image: "globe", label: "切换键盘")
        globe.addTarget(self, action: #selector(handleInputModeList(from:with:)), for: .allTouchEvents)
        for mark in ["，", "。", "？", "空格"] {
            let key = addKey(label: mark)
            key.addAction(UIAction { [weak self] _ in
                self?.textDocumentProxy.insertText(mark == "空格" ? " " : mark)
            }, for: .touchUpInside)
        }
        let backspace = addKey(image: "delete.left", label: "退格")
        backspace.accessibilityHint = "长按连删，左滑删除，松手前右滑恢复"
        let erase = UILongPressGestureRecognizer(target: self, action: #selector(eraseGesture))
        erase.minimumPressDuration = 0
        erase.allowableMovement = .greatestFiniteMagnitude
        backspace.addGestureRecognizer(erase)
        backspace.addAction(UIAction { [weak self] _ in
            self?.textDocumentProxy.deleteBackward()
        }, for: .primaryActionTriggered)
        addKey(image: "keyboard.chevron.compact.down", label: "收起键盘").addAction(
            UIAction { [weak self] _ in self?.dismissKeyboard() }, for: .touchUpInside)

        let stack = UIStackView(arrangedSubviews: [action, header, keys])
        stack.axis = .vertical
        stack.spacing = 10
        stack.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(stack)
        let height = view.heightAnchor.constraint(equalToConstant: 228)
        height.priority = .defaultHigh
        let safe = view.safeAreaLayoutGuide
        NSLayoutConstraint.activate([
            height, stack.leadingAnchor.constraint(equalTo: safe.leadingAnchor, constant: 12),
            stack.trailingAnchor.constraint(equalTo: safe.trailingAnchor, constant: -12),
            stack.topAnchor.constraint(equalTo: safe.topAnchor, constant: 10),
            stack.bottomAnchor.constraint(equalTo: safe.bottomAnchor, constant: -30),
            header.heightAnchor.constraint(equalToConstant: 36), keys.heightAnchor.constraint(equalToConstant: 44)
        ])
    }

    // 仅在同一次手势中保留可恢复的内容，松手或切换输入框就清空。
    private var eraseTimer: Timer?
    private var eraseDocument: UUID?
    private var erased: [String] = []
    private var anchor: CGFloat = 0
    private var sliding = false
    private var repeated = false

    private func endErase() {
        eraseTimer?.invalidate()
        eraseTimer = nil
        eraseDocument = nil
        erased.removeAll()
        if sliding || repeated { status.text = "CapsWriter" }
        sliding = false
        repeated = false
    }

    private func eraseOnce() {
        let proxy = textDocumentProxy
        guard phase == .idle, proxy.documentIdentifier == eraseDocument else { endErase(); return }
        let selected = proxy.selectedText ?? ""
        let removed = selected.isEmpty ? proxy.documentContextBeforeInput?.last.map(String.init) : selected
        if let removed, !removed.isEmpty {
            erased.append(removed)
        } else if sliding || repeated {
            return
        }
        proxy.deleteBackward()
        if sliding || repeated { status.text = "已删除 \(erased.count) 处 · 右滑恢复" }
    }

    @objc private func eraseGesture(_ gesture: UILongPressGestureRecognizer) {
        let x = gesture.location(in: view).x
        switch gesture.state {
        case .began:
            endErase()
            guard phase == .idle else { return }
            eraseDocument = textDocumentProxy.documentIdentifier
            anchor = x
            let timer = Timer(timeInterval: 0.085, repeats: true) { [weak self] timer in
                MainActor.assumeIsolated {
                    guard let self else { timer.invalidate(); return }
                    self.repeated = true
                    self.eraseOnce()
                }
            }
            timer.fireDate = Date().addingTimeInterval(0.38)
            RunLoop.main.add(timer, forMode: .common)
            eraseTimer = timer
        case .changed:
            guard eraseDocument == textDocumentProxy.documentIdentifier, phase == .idle else {
                endErase()
                return
            }
            let step: CGFloat = 14
            guard abs(x - anchor) >= step else { return }
            sliding = true
            eraseTimer?.invalidate()
            while anchor - x >= step {
                anchor -= step
                eraseOnce()
            }
            while x - anchor >= step {
                anchor += step
                guard let text = erased.popLast() else { anchor = x; break }
                textDocumentProxy.insertText(text)
                status.text = erased.isEmpty ? "已恢复" : "还可恢复 \(erased.count) 处"
            }
        case .ended:
            if !sliding && !repeated && eraseDocument != nil { eraseOnce() }
            endErase()
        default:
            endErase()
        }
    }

    private func addKey(image: String? = nil, label: String) -> UIButton {
        var style = UIButton.Configuration.filled()
        style.baseBackgroundColor = .secondarySystemGroupedBackground
        style.baseForegroundColor = .label
        style.contentInsets = .zero
        if let image { style.image = UIImage(systemName: image) }
        else { style.title = label }
        let button = UIButton(configuration: style)
        button.accessibilityLabel = label
        keys.addArrangedSubview(button)
        return button
    }

    override func viewWillAppear(_ animated: Bool) {
        super.viewWillAppear(animated)
        setFast(false)
        if hasFullAccess { recorder.prepare(in: view) }
        reset(hasFullAccess ? "CapsWriter" : "请在键盘设置中开启「允许完全访问」")
    }

    override func viewDidAppear(_ animated: Bool) {
        super.viewDidAppear(animated)
        guard phase == .idle && hasFullAccess else { return }
        let defaults = UserDefaults.standard
        var enabled = MicPreference.read()
        // 首次升级沿用旧版的明确选择，之后键盘图标只影响本次。
        if let old = defaults.object(forKey: "fastMic") as? Bool {
            if enabled == nil && MicPreference.save(old) { enabled = old }
            if enabled != nil { defaults.removeObject(forKey: "fastMic") }
        }
        if enabled == true { setFast(true) }
    }

    private func setFast(_ enabled: Bool) {
        pulse?.invalidate()
        pulse = nil
        guard enabled && hasFullAccess else {
            recorder.setStandby(false, in: view)
            fast.accessibilityValue = "关闭"
            fast.tintColor = .secondaryLabel
            if phase == .idle { status.text = hasFullAccess ? "CapsWriter" : "请先允许完全访问" }
            return
        }
        fast.tintColor = .systemYellow
        fast.accessibilityValue = "准备中"
        status.text = "CapsWriter"
        recorder.setStandby(true, in: view)
        let timer = Timer(timeInterval: 1, repeats: true) { [weak self] timer in
            MainActor.assumeIsolated {
                guard let self else { timer.invalidate(); return }
                guard self.view.window != nil else { self.setFast(false); return }
                self.recorder.invoke("heartbeat")
            }
        }
        RunLoop.main.add(timer, forMode: .common)
        pulse = timer
    }

    override func viewWillDisappear(_ animated: Bool) {
        setFast(false)
        // 普通收起保留已就绪的空闲页，正在采集时则连同页面一起释放。
        if phase != .idle && phase != .waiting { recorder.discard() }
        reset("")
        super.viewWillDisappear(animated)
    }

    override func didReceiveMemoryWarning() {
        super.didReceiveMemoryWarning()
        if phase == .idle || phase == .waiting { setFast(false); recorder.discard() }
    }

    override func textDidChange(_ textInput: UITextInput?) {
        super.textDidChange(textInput)
        if job != nil && document != textDocumentProxy.documentIdentifier { reset("输入框已切换") }
    }

    private func show(_ next: Phase, _ hint: String, timeout: TimeInterval = 0) {
        endErase()
        phase = next
        meter.isHidden = next != .recording
        status.text = hint
        deadline = Date().addingTimeInterval(timeout)
        fast.isHidden = next != .idle
        cancel.isHidden = next == .idle
        for button in keys.arrangedSubviews.dropFirst().dropLast() { button.isUserInteractionEnabled = next == .idle }
        var style = UIButton.Configuration.filled()
        style.cornerStyle = .large
        style.imagePadding = 10
        style.baseForegroundColor = .white
        style.baseBackgroundColor = next == .recording ? .systemRed : accent
        switch next {
        case .idle:
            style.image = UIImage(systemName: "mic.fill")
            style.title = "开始听写"
        case .recording:
            style.image = UIImage(systemName: "stop.fill")
            style.title = "结束并输入"
        default:
            style.showsActivityIndicator = true
            style.title = next == .starting ? "正在启动" : "正在识别"
        }
        action.configuration = style
        action.isUserInteractionEnabled = next == .idle || next == .recording
    }

    private func tap() {
        let tapped = CACurrentMediaTime()
        if phase == .recording {
            show(.stopping, "正在结束录音…", timeout: 4)
            recorder.invoke("finishRecording")
            return
        }
        guard phase == .idle, view.window != nil else { return }
        guard hasFullAccess else { reset("请在键盘设置中开启「允许完全访问」"); return }
        let request = Dictation()
        job = request
        recorder.start(in: view, id: request.id, tapped: tapped)
        guard job === request else { return }
        document = textDocumentProxy.documentIdentifier
        show(.starting, "正在准备麦克风…", timeout: 15)
        worker = Task { [weak self] in
            do {
                let text = try await request.recognize()
                guard let self, self.job === request, self.phase == .waiting else { return }
                guard self.view.window != nil, self.document == self.textDocumentProxy.documentIdentifier else {
                    self.reset("输入框已切换")
                    return
                }
                self.reset("已输入 \(text.count) 个字")
                self.textDocumentProxy.insertText(text)
            } catch {
                guard self?.job === request else { return }
                self?.reset((error as? Dictation.Failure ?? .network).localizedDescription)
            }
        }
        timer = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] timer in
            guard let self else { timer.invalidate(); return }
            MainActor.assumeIsolated { self.tick() }
        }
    }

    private func tick() {
        guard view.window != nil, document == textDocumentProxy.documentIdentifier else {
            reset("听写已取消")
            return
        }
        if Date() >= deadline {
            if phase != .waiting { setFast(false); recorder.discard() }
            reset(phase == .waiting ? "识别超时，请检查 Tailscale" : "录音超时，请检查麦克风")
        } else if phase == .recording || phase == .starting {
            recorder.invoke("heartbeat")
            if phase == .recording {
                let seconds = Int(Date().timeIntervalSince(started))
                status.text = String(format: "正在听写  %02d:%02d", seconds / 60, seconds % 60)
            }
        }
    }

    private func receive(_ kind: String, data: String, rms: Double) {
        if kind == "warm" {
            fast.tintColor = accent
            fast.accessibilityValue = "已就绪"
            return
        }
        if kind == "standbyFailed" {
            setFast(false)
            if phase == .idle { status.text = "麦克风预备中断" }
            return
        }
        guard let job else { return }
        if !["started", "audio", "final"].contains(kind) { setFast(false) }
        switch kind {
        case "started":
            started = Date()
            show(.recording, "正在听写  00:00", timeout: 5)
        case "audio", "final":
            let final = kind == "final"
            guard final ? phase == .stopping : (phase == .recording || phase == .stopping) else { return }
            heardAudio = heardAudio || rms > 0
            if final && !heardAudio { reset("未采到声音，请重试"); return }
            if phase == .recording { meter.update(rms) }
            do { try job.append(data, final: final) }
            catch { reset(error.localizedDescription); return }
            if final {
                show(.waiting, "正在等候识别结果…", timeout: 45)
            } else if phase == .recording {
                deadline = Date().addingTimeInterval(5)
            }
        case "denied": reset("请先在 CapsWriter 中允许麦克风访问")
        case "unsupported": reset("当前系统不支持键盘内录音")
        case "interrupted": reset("录音中断，请重试")
        default: reset("录音失败，请检查麦克风权限")
        }
    }

    private func reset(_ hint: String) {
        timer?.invalidate()
        timer = nil
        recorder.cancel()
        worker?.cancel()
        worker = nil
        job?.cancel()
        job = nil
        document = nil
        heardAudio = false
        meter.update(0)
        show(.idle, hint)
    }
}

/// 在状态行显示电平，避免额外占一行。按分贝映射，轻声说话也有可见反馈。
private final class LevelMeter: UIView {
    private var level: CGFloat = 0

    func update(_ rms: Double) {
        let db = 20 * log10(max(rms, 0.0001))
        let target = CGFloat(min(1, max(0, (db + 60) / 54)))
        level = rms > 0 ? max(target, level * 0.72) : 0
        setNeedsDisplay()
    }

    override func draw(_ rect: CGRect) {
        guard bounds.width > 0 else { return }
        let count = max(1, Int(bounds.width / 6))
        let step = bounds.width / CGFloat(count)
        let lit = Int(ceil(level * CGFloat(count)))
        for i in 0..<count {
            let bar = CGRect(x: CGFloat(i) * step, y: bounds.midY - 6,
                             width: max(1, step - 2), height: 12)
            tintColor.withAlphaComponent(i < lit ? 1 : 0.16).setFill()
            UIBezierPath(roundedRect: bar, cornerRadius: 2).fill()
        }
    }
}
