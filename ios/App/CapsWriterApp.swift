import AVFAudio
import SwiftUI

@main
struct CapsWriterApp: App {
    var body: some Scene {
        WindowGroup { SetupView() }
    }
}

/// 不需要主应用驻留，权限和连通性可以分别检查。
private struct SetupView: View {
    @Environment(\.scenePhase) private var phase
    @Environment(\.openURL) private var openURL
    @State private var permission = AVAudioApplication.shared.recordPermission
    @State private var fastMic = MicPreference.read() ?? false
    @State private var saveFailed = false
    @State private var testing = false
    @State private var connected: Bool?
    @State private var sample = ""
    private let teal = Color(red: 0.04, green: 0.43, blue: 0.39)

    var body: some View {
        NavigationStack {
            List {
                Section {
                    HStack {
                        Label("麦克风", systemImage: "mic.fill").font(.headline)
                        Spacer()
                        if permission == .granted {
                            Image(systemName: "checkmark.circle.fill").foregroundStyle(teal)
                        }
                    }
                    if permission == .denied {
                        Button("前往设置允许麦克风访问") {
                            if let url = URL(string: UIApplication.openSettingsURLString) { openURL(url) }
                        }
                    } else if permission != .granted {
                        Button("允许使用麦克风") {
                            Task {
                                _ = await AVAudioApplication.requestRecordPermission()
                                permission = AVAudioApplication.shared.recordPermission
                            }
                        }
                    }
                } header: { Text("第一步 · 授权") }

                Section {
                    Toggle(isOn: Binding(get: { fastMic }, set: { enabled in
                        if MicPreference.save(enabled) { fastMic = enabled }
                        else { saveFailed = true }
                    })) {
                        HStack(spacing: 8) {
                            Image(systemName: "keyboard")
                            Image(systemName: "waveform")
                                .foregroundStyle(fastMic ? teal : .secondary)
                            Image(systemName: "mic.fill")
                        }
                    }
                    .accessibilityLabel("默认极速开麦")
                    .accessibilityHint("键盘出现时开启麦克风，收起时关闭。空闲音频不会发送。")
                } header: { Text("键盘设置") }
                .alert("无法保存设置，请重试", isPresented: $saveFailed) {
                    Button("好", role: .cancel) {}
                }

                Section {
                    Label("Tailscale", systemImage: "network").font(.headline)
                        .foregroundStyle(.primary, teal)
                    HStack {
                        Text(Dictation.endpoint.absoluteString).font(.footnote.monospaced())
                            .minimumScaleFactor(0.75).lineLimit(1)
                        Spacer()
                        if testing { ProgressView() }
                        else { Button("测试连接", action: check).font(.subheadline) }
                    }
                    if let connected {
                        Label(connected ? "识别服务已连接" : "连接失败，请检查 Tailscale 和服务端",
                              systemImage: connected ? "checkmark.circle.fill" : "exclamationmark.triangle")
                            .font(.subheadline).foregroundStyle(connected ? teal : .orange)
                    }
                } header: { Text("第二步 · 连接同一 Tailscale 网络") }

                Section {
                    Label("添加 CapsWriter 键盘", systemImage: "keyboard").font(.headline)
                        .foregroundStyle(.primary, teal)
                    Text("打开「设置 → 通用 → 键盘 → 键盘 → 添加新键盘」，选择 CapsWriter。再点进该键盘，开启「允许完全访问」。")
                    TextField("在这里切换键盘试说一句话", text: $sample, axis: .vertical)
                        .lineLimit(2...5)
                } header: { Text("第三步 · 启用键盘") } footer: {
                    Text("长按地球键切到 CapsWriter，轻点开始听写，说完再点结束。\n\n完全访问用于连接识别服务。仅听写时发送音频，不上传输入框内容，不保存录音。")
                }
            }
            .scrollDismissesKeyboard(.interactively)
            .navigationTitle("CapsWriter")
            .tint(teal)
            .onChange(of: phase) {
                if phase == .active {
                    permission = AVAudioApplication.shared.recordPermission
                    fastMic = MicPreference.read() ?? false
                }
            }
        }
    }

    private func check() {
        testing = true
        connected = nil
        Task {
            defer { testing = false }
            do {
                try await Dictation.probe()
                connected = true
            } catch { connected = false }
        }
    }
}
