import UIKit
import WebKit

/// 仅在键盘窗口内执行随包分发的录音页，不访问外部网页。
@MainActor
final class Recorder: NSObject, WKScriptMessageHandler, WKUIDelegate, WKNavigationDelegate {
    private let origin = URL(string: "https://capswriter.invalid/")!
    private weak var page: WKWebView?
    private var session: String?
    private var ready = false
    private(set) var standby = false

    func setStandby(_ enabled: Bool, in view: UIView) {
        standby = enabled
        if enabled {
            prepare(in: view)
            invoke("start")
        } else if ready {
            page?.evaluateJavaScript("closeAudio()")
        }
    }
    private var tapped = 0.0
    private var timing = [String: Int]()
    private var history = [[String: Int]]()

    /// 仅保留最近十次启动的阶段耗时，单位为毫秒。无录音、应用名或输入内容。
    private func mark(_ name: String) {
        timing[name] = Int((CACurrentMediaTime() - tapped) * 1000)
        if name == "首帧" || name == "失败" {
            history = Array((history + [timing]).suffix(10))
            let snapshot = history
            DispatchQueue.global(qos: .utility).async {
                let file = URL.cachesDirectory.appendingPathComponent("Startup.json")
                try? JSONEncoder().encode(snapshot).write(to: file, options: .atomic)
            }
        }
    }
    var onMessage: ((String, String, Double) -> Void)?

    /// 键盘出现时预先加载本地页。空闲时不创建音频会话，也不申请麦克风。
    func prepare(in view: UIView) {
        guard page == nil else { return }
        guard let url = Bundle.main.url(forResource: "Capture", withExtension: "html"),
              let html = try? String(contentsOf: url, encoding: .utf8) else {
            onMessage?("failed", "", 0)
            return
        }
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.allowsInlineMediaPlayback = true
        config.mediaTypesRequiringUserActionForPlayback = []
        config.userContentController.add(self, name: "audio")
        let web = WKWebView(frame: CGRect(x: 0, y: 0, width: 1, height: 1), configuration: config)
        web.uiDelegate = self
        web.navigationDelegate = self
        web.alpha = 0.01
        web.isUserInteractionEnabled = false
        web.accessibilityElementsHidden = true
        view.insertSubview(web, at: 0)
        page = web
        web.loadHTMLString(html, baseURL: origin)
    }

    func start(in view: UIView, id: String, tapped: Double) {
        self.tapped = tapped
        timing = [:]
        session = id
        prepare(in: view)
        // 冷启动时由 ready 消息继续，后续听写直接复用页面。
        invoke("start")
    }

    func invoke(_ function: String) {
        guard ready, let session = session ?? (standby ? "standby" : nil), let page else { return }
        if function == "start" && session != "standby" { mark("页面") }
        let extra = function == "start" && standby ? ", true" : ""
        page.evaluateJavaScript("\(function)('\(session)'\(extra)); void 0") { [weak self] _, error in
            guard let self, error != nil else { return }
            if self.session == session { self.onMessage?("failed", "", 0) }
            else if session == "standby" && self.standby && self.session == nil {
                self.onMessage?("standbyFailed", "", 0)
            }
        }
    }

    func cancel() {
        if ready, let session { page?.evaluateJavaScript("finishRecording('\(session)', 'cancel')") }
        session = nil
    }

    func discard() {
        if ready { page?.evaluateJavaScript("closeAudio()") }
        standby = false
        session = nil
        ready = false
        page?.configuration.userContentController.removeScriptMessageHandler(forName: "audio")
        page?.removeFromSuperview()
        page = nil
    }

    func userContentController(_ userContentController: WKUserContentController,
                               didReceive message: WKScriptMessage) {
        guard let page, message.webView === page, message.frameInfo.isMainFrame,
              let event = message.body as? [String: Any], let kind = event["kind"] as? String else { return }
        if kind == "ready" {
            ready = true
            invoke("start")
        } else if standby, session == nil, event["id"] as? String == "standby" {
            onMessage?(kind == "warm" ? "warm" : "standbyFailed", "", 0)
        } else if let session, event["id"] as? String == session {
            if kind == "started" {
                mark("开始")
                timing["开麦"] = event["mic"] as? Int
                timing["引擎"] = event["engine"] as? Int
            } else if kind == "audio" && timing["首帧"] == nil {
                mark("首帧")
            } else if kind == "failed" { mark("失败") }
            if kind == "final" { self.session = nil }
            onMessage?(kind, event["data"] as? String ?? "", event["rms"] as? Double ?? 0)
        }
    }

    func webView(_ webView: WKWebView, requestMediaCapturePermissionFor origin: WKSecurityOrigin,
                 initiatedByFrame frame: WKFrameInfo, type: WKMediaCaptureType,
                 decisionHandler: @escaping (WKPermissionDecision) -> Void) {
        let allowed = webView === page && page?.window != nil && (session != nil || standby) &&
            frame.isMainFrame && type == .microphone && origin.protocol == "https" && origin.host == self.origin.host
        decisionHandler(allowed ? .grant : .deny)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        guard webView === page else { return }
        let failure = session != nil ? "interrupted" : (standby ? "standbyFailed" : nil)
        discard()
        if let failure { onMessage?(failure, "", 0) }
    }
}
