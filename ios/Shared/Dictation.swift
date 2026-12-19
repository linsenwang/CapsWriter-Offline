import Foundation

/// 每次听写独占一条连接，避免断线或取消后把残帧带入下一条。
@MainActor
final class Dictation {
    static let endpoint = URL(string: "ws://100.97.117.78:6016")!
    let id = UUID().uuidString
    private let start = Date().timeIntervalSince1970
    private let socket = URLSession.shared.webSocketTask(with: endpoint, protocols: ["binary"])
    private let queue = AsyncStream<URLSessionWebSocketTask.Message>.makeStream(
        bufferingPolicy: .bufferingOldest(50)
    )
    private var byteCount = 0

    enum Failure: LocalizedError {
        case congested, invalid, empty, recognition, network

        var errorDescription: String? {
            switch self {
            case .congested: return "网络过慢，请重试"
            case .invalid: return "识别服务返回异常"
            case .empty: return "没有听清，请再说一次"
            case .recognition: return "识别失败，请重试"
            case .network: return "连接失败，请检查 Tailscale 和服务端"
            }
        }
    }

    private struct Frame: Encodable {
        let task_id: String
        let source = "mic"
        let seg_duration = 60
        let seg_overlap = 4
        let time_start: Double
        let time_frame = Date().timeIntervalSince1970
        let data: String
        let is_final: Bool
        let audio_bytes: Int?
    }

    private struct Reply: Decodable {
        let task_id: String
        let is_final: Bool
        let text: String
        let error: Bool?
    }

    /// 原样转发网页生成的单声道 float32，末帧按原始字节数校验。
    func append(_ samples: String, final: Bool) throws {
        guard let count = Data(base64Encoded: samples)?.count, count % 4 == 0 else {
            throw Failure.invalid
        }
        byteCount += count
        if final && byteCount == 0 { throw Failure.empty }
        let frame = Frame(task_id: id, time_start: start, data: samples, is_final: final,
                          audio_bytes: final ? byteCount : nil)
        let json = try JSONEncoder().encode(frame)
        guard case .enqueued = queue.continuation.yield(.string(String(decoding: json, as: UTF8.self))) else {
            throw Failure.congested
        }
        if final { queue.continuation.finish() }
    }

    func cancel() {
        queue.continuation.finish()
        socket.cancel(with: .goingAway, reason: nil)
    }

    /// 串行发送，只有服务端确认的本次最终结果才能上屏。
    func recognize() async throws -> String {
        defer { cancel() }
        socket.resume()
        for await frame in queue.stream {
            try Task.checkCancellation()
            try await socket.send(frame)
        }
        try Task.checkCancellation()
        let message = try await socket.receive()
        let data: Data
        switch message {
        case .data(let bytes): data = bytes
        case .string(let text): data = Data(text.utf8)
        @unknown default: throw Failure.invalid
        }
        let reply = try JSONDecoder().decode(Reply.self, from: data)
        guard reply.task_id == id, reply.is_final else { throw Failure.invalid }
        guard reply.error != true else { throw Failure.recognition }
        var text = reply.text.components(separatedBy: .newlines).joined(separator: " ")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        while let last = text.last, "，。,.".contains(last) { text.removeLast() }
        guard !text.isEmpty else { throw Failure.empty }
        return text
    }

    /// 主应用只测试握手和心跳，不会启动录音。
    static func probe() async throws {
        let task = URLSession.shared.webSocketTask(with: endpoint, protocols: ["binary"])
        task.resume()
        let timeout = Task {
            try await Task.sleep(for: .seconds(6))
            task.cancel()
        }
        defer {
            timeout.cancel()
            task.cancel(with: .normalClosure, reason: nil)
        }
        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
            task.sendPing { error in
                if let error { continuation.resume(throwing: error) }
                else { continuation.resume() }
            }
        }
    }
}
