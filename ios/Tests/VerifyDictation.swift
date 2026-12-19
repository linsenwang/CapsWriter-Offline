import AVFAudio
import Foundation

/// 用系统合成的测试句验证真实服务，既不打开麦克风，也不往前台窗口输入。
@main
struct VerifyDictation {
    @MainActor
    static func main() async throws {
        let file = try AVAudioFile(forReading: URL(fileURLWithPath: CommandLine.arguments[1]))
        let format = file.processingFormat
        precondition(format.sampleRate == 16000 && format.channelCount == 1)
        let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: 1600)!
        try await Dictation.probe()
        print("WebSocket 心跳通过")
        let job = Dictation()
        async let result = job.recognize()
        while file.framePosition < file.length {
            try file.read(into: buffer)
            let data = Data(bytes: buffer.floatChannelData![0], count: Int(buffer.frameLength) * 4)
            try job.append(data.base64EncodedString(), final: false)
            try await Task.sleep(for: .milliseconds(20))
        }
        try job.append("", final: true)
        let text = try await result
        print("识别结果：\(text)")
        precondition(text.contains("语音输入") && text.contains("开会"))
    }
}
