import AppKit
import Foundation

/// Bidirectional WebSocket client linking macOS Karen.app to the local (or configured) KAREN hub
/// with event-driven AXUIElement sync, PrivacyShield awareness, and live Hermes event rendering.
final class KarenClient {
    private let serverURLs: [URL]
    private var serverIndex = 0
    private var connectedOnce = false
    private var task: URLSessionWebSocketTask?
    private let session = URLSession(configuration: .default)
    private let hud: KarenHUD
    private let audio: AudioEngine
    private let screen: ScreenSense
    private let shield: PrivacyShield
    private var isActive = false
    private var contextTimer: Timer?
    private var autoStandbyWork: DispatchWorkItem?
    private var stepWatchdogWork: DispatchWorkItem?
    private var reconnectWork: DispatchWorkItem?
    private var reconnectRound = 0
    private var turnCompletedPendingStandby = false
    private var playingProgressCue = false
    private var pendingWakeText: String?
    private var lastPushedSummaryHash: Int = 0
    private var pendingToolCalls: Int = 0
    private var delegationBusy = false
    private var lastFieldPoint: CGPoint?
    private(set) var automationBusy = false

    var onStateChanged: ((Bool) -> Void)?

    init(hud: KarenHUD, audio: AudioEngine, screen: ScreenSense, shield: PrivacyShield) {
        self.hud = hud
        self.audio = audio
        self.screen = screen
        self.shield = shield

        var urls: [URL] = []
        if let list = (ProcessInfo.processInfo.environment["MEZE_WS_URLS"] ?? ProcessInfo.processInfo.environment["KAREN_WS_URLS"]) {
            for item in list.split(separator: ",") {
                if let u = URL(string: item.trimmingCharacters(in: .whitespaces)) {
                    urls.append(u)
                }
            }
        }
        if let single = (ProcessInfo.processInfo.environment["MEZE_WS_URL"] ?? ProcessInfo.processInfo.environment["KAREN_WS_URL"]), let u = URL(string: single) {
            urls.insert(u, at: 0)
        }
        if urls.isEmpty {
            urls.append(URL(string: "ws://127.0.0.1:8792/ws/live")!)
        }
        self.serverURLs = urls

        // Push AX context immediately when the user switches apps (event-driven, 0 wasted tokens)
        self.screen.onAppChanged = { [weak self] in
            self?.pushAXContext(onlyIfChanged: true)
        }
    }

    var active: Bool { isActive }

    func toggle() {
        if isActive { stop(reason: "Standby") } else { start() }
    }

    func start(initialText: String? = nil) {
        guard !isActive else { return }
        isActive = true
        serverIndex = 0
        reconnectRound = 0
        connectedOnce = false
        lastPushedSummaryHash = 0
        pendingToolCalls = 0
        delegationBusy = false
        playingProgressCue = false
        lastFieldPoint = nil
        pendingWakeText = initialText
        reconnectWork?.cancel()
        reconnectWork = nil
        onStateChanged?(true)
        // Show the 3D MEZE Fox immediately on ⌥Space / wake word so there is zero dead delay while connecting!
        hud.setFoxState("thinking", label: "Bağlanıyor")

        audio.onSpeechStarted = { [weak self] in
            DispatchQueue.main.async {
                guard let self, self.isActive else { return }
                self.audio.busyMode = false
                if self.playingProgressCue {
                    self.playingProgressCue = false
                    self.audio.interruptPlayback()
                }
                self.cancelAutoStandby()
                self.cancelStepWatchdog()
                self.hud.setFoxState("listening", label: "Dinliyor")
            }
        }
        audio.onSpeechChunk = { [weak self] b64, rate in
            self?.sendJSON(["type": "audio", "data": b64, "sample_rate": rate])
        }
        audio.onSpeechEnd = { [weak self] in
            guard let self else { return }
            self.audio.busyMode = true
            self.sendJSON(["type": "audio_end"])
            DispatchQueue.main.async {
                if self.isActive {
                    self.hud.setFoxState("thinking", label: "İşleniyor")
                    self.armStepWatchdog(seconds: 34.0)
                }
            }
        }
        audio.onPlaybackFinished = { [weak self] in
            DispatchQueue.main.async {
                guard let self, self.isActive else { return }
                if self.playingProgressCue {
                    // Finished speaking 'Düşünüyorum, az bekler misin?' -> stay in thinking spinner while work continues!
                    self.playingProgressCue = false
                    return
                }
                if self.turnCompletedPendingStandby {
                    self.turnCompletedPendingStandby = false
                    if self.pendingToolCalls == 0 && !self.automationBusy && !self.delegationBusy {
                        self.audio.busyMode = false
                        self.cancelStepWatchdog()
                        self.hud.setFoxState("listening", label: "Dinliyor")
                        self.scheduleAutoStandby(seconds: 45.0)
                    }
                }
            }
        }
        audio.onLevelUpdate = { [weak self] level in
            self?.hud.updateLevel(level)
        }

        do {
            try audio.start()
        } catch {
            hud.show(status: "KAREN · Microphone error", subtitle: error.localizedDescription, color: .systemRed)
            stop(reason: "Microphone permission required")
            return
        }

        connectCurrentURL()
    }

    private func connectCurrentURL() {
        guard isActive, serverIndex < serverURLs.count else {
            stop(reason: "KAREN hub unreachable (run `hermes karen start`)")
            return
        }
        let url = serverURLs[serverIndex]
        hud.show(
            status: "KAREN · Connecting...",
            subtitle: "\(url.host ?? "127.0.0.1"):\(url.port ?? 8792)",
            color: .systemYellow
        )

        var req = URLRequest(url: url)
        if let token = ProcessInfo.processInfo.environment["KAREN_TOKEN"], !token.isEmpty {
            req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        }
        let ws = session.webSocketTask(with: req)
        self.task = ws
        ws.resume()

        DispatchQueue.main.async { [weak self] in
            guard let self else { return }
            self.contextTimer?.invalidate()
            // Gentle diff poll catches window-title / selection / OCR changes off main thread
            self.contextTimer = Timer.scheduledTimer(withTimeInterval: 3.5, repeats: true) { [weak self] _ in
                DispatchQueue.global(qos: .utility).async {
                    self?.pushAXContext(onlyIfChanged: true)
                }
            }
        }
        receiveNext()
    }

    private func cancelAutoStandby() {
        autoStandbyWork?.cancel()
        autoStandbyWork = nil
    }

    private func cancelStepWatchdog() {
        stepWatchdogWork?.cancel()
        stepWatchdogWork = nil
    }

    /// Prevents Karen.app from EVER staying frozen in 'İşleniyor / Kontrol ediyor' if a long network/tool turn drops.
    private func armStepWatchdog(seconds: TimeInterval = 34.0) {
        cancelStepWatchdog()
        let work = DispatchWorkItem { [weak self] in
            guard let self, self.isActive else { return }
            if self.automationBusy || self.delegationBusy || self.audio.playing {
                self.armStepWatchdog(seconds: 20.0)
                return
            }
            self.pendingToolCalls = 0
            self.playingProgressCue = false
            self.audio.busyMode = false
            self.hud.setFoxState("listening", label: "Dinliyor")
            self.scheduleAutoStandby(seconds: 18.0)
        }
        stepWatchdogWork = work
        DispatchQueue.main.asyncAfter(deadline: .now() + seconds, execute: work)
    }

    private func scheduleAutoStandby(seconds: TimeInterval) {
        cancelAutoStandby()
        let work = DispatchWorkItem { [weak self] in
            guard let self, self.isActive else { return }
            if self.automationBusy || self.delegationBusy || self.pendingToolCalls > 0 || self.audio.playing {
                // Still working — reschedule instead of cutting off mid-action!
                self.scheduleAutoStandby(seconds: 18.0)
                return
            }
            self.stop(reason: "Tamamlandı")
        }
        autoStandbyWork = work
        DispatchQueue.main.asyncAfter(deadline: .now() + seconds, execute: work)
    }

    func stop(reason: String = "Beklemede") {
        if !Thread.isMainThread {
            DispatchQueue.main.async { self.stop(reason: reason) }
            return
        }
        guard isActive else { return }
        isActive = false
        automationBusy = false
        delegationBusy = false
        pendingToolCalls = 0
        playingProgressCue = false
        turnCompletedPendingStandby = false
        pendingWakeText = nil
        cancelAutoStandby()
        cancelStepWatchdog()
        reconnectWork?.cancel()
        reconnectWork = nil
        contextTimer?.invalidate()
        contextTimer = nil
        audio.stop()
        task?.cancel(with: .normalClosure, reason: nil)
        task = nil
        onStateChanged?(false)
        hud.setFoxState("idle")
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.7) { [weak self] in
            if self?.isActive == false { self?.hud.hide() }
        }
    }

    func sendScreenSnapshot() {
        guard isActive else { return }
        if shield.manualLocked {
            hud.show(status: "KAREN · PrivacyShield Locked", subtitle: "Unlock (⌥⇧P) before sending screen frames", color: .systemOrange)
            return
        }
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            guard let self, self.isActive else { return }
            if let b64 = self.screen.captureActiveWindowJPEG(force: true) {
                self.sendJSON(["type": "video", "data": b64])
                self.hud.show(status: "KAREN · Active window frame sent", color: .systemGreen)
            } else {
                self.hud.show(status: "KAREN · Window shielded or capture unavailable", color: .systemOrange)
            }
        }
    }

    func syncShieldLock(_ locked: Bool) {
        if isActive {
            sendJSON(["type": "shield_toggle", "locked": locked])
        }
        hud.show(
            status: locked ? "🛡️ PrivacyShield LOCKED" : "KAREN · PrivacyShield Auto",
            subtitle: locked ? "Screen vision & AX reading paused" : "Sensitive windows auto-protected",
            color: locked ? .systemOrange : .systemCyan
        )
        if !isActive {
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.8) { [weak self] in
                if self?.isActive == false { self?.hud.hide() }
            }
        }
    }

    private func pushAXContext(onlyIfChanged: Bool) {
        guard isActive else { return }
        if Thread.isMainThread {
            DispatchQueue.global(qos: .userInitiated).async { [weak self] in
                self?.pushAXContext(onlyIfChanged: onlyIfChanged)
            }
            return
        }
        // Lightweight <12ms AX-only push for background/initial sync (zero screenshot/OCR overhead until needed!)
        guard let ctx = screen.captureActiveContext(onlyIfChanged: false, maxDepth: 9, limit: 75) else { return }
        var hasher = Hasher()
        hasher.combine(ctx.appName)
        hasher.combine(ctx.windowTitle)
        hasher.combine(ctx.url)
        hasher.combine(ctx.selectedText)
        hasher.combine(ctx.sensitive)
        hasher.combine(ctx.axSummary.prefix(900))
        let digest = hasher.finalize()
        if onlyIfChanged && digest == lastPushedSummaryHash {
            return
        }
        lastPushedSummaryHash = digest

        let sub = ctx.sensitive
            ? "🛡️ PrivacyShield: \(ctx.shieldReason)"
            : "\(ctx.appName) · \(ctx.windowTitle.prefix(44))"
        hud.updateSubtitle(sub)
        sendJSON([
            "type": "ax_context",
            "app": ctx.appName,
            "bundle_id": ctx.bundleID,
            "title": ctx.windowTitle,
            "url": ctx.url,
            "selected_text": ctx.selectedText,
            "summary": ctx.axSummary
        ])
    }

    private func sendJSON(_ obj: [String: Any]) {
        guard let ws = task,
              let data = try? JSONSerialization.data(withJSONObject: obj),
              let str = String(data: data, encoding: .utf8) else { return }
        ws.send(.string(str)) { _ in }
    }

    private func receiveNext() {
        task?.receive { [weak self] result in
            guard let self, self.isActive else { return }
            switch result {
            case .success(let msg):
                self.connectedOnce = true
                self.reconnectRound = 0
                if case .string(let text) = msg,
                   let data = text.data(using: .utf8),
                   let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
                    self.handleServerMessage(json)
                }
                self.receiveNext()
            case .failure(let err):
                self.task?.cancel()
                self.task = nil
                if !self.connectedOnce && self.serverIndex + 1 < self.serverURLs.count {
                    self.serverIndex += 1
                    self.connectCurrentURL()
                } else if self.reconnectRound < 5 {
                    self.reconnectRound += 1
                    self.serverIndex = 0
                    self.connectedOnce = false
                    DispatchQueue.main.async { [weak self] in
                        guard let self, self.isActive else { return }
                        self.hud.setFoxState("thinking", label: "Yeniden bağlanıyor")
                        let work = DispatchWorkItem { [weak self] in
                            guard let self, self.isActive else { return }
                            self.connectCurrentURL()
                        }
                        self.reconnectWork?.cancel()
                        self.reconnectWork = work
                        DispatchQueue.main.asyncAfter(deadline: .now() + 1.2, execute: work)
                    }
                } else {
                    DispatchQueue.main.async { [weak self] in
                        guard let self, self.isActive else { return }
                        self.hud.setFoxState("alert", label: "Sunucuya ulaşılamadı")
                        DispatchQueue.main.asyncAfter(deadline: .now() + 2.0) { [weak self] in
                            self?.stop(reason: "Disconnected (\(err.localizedDescription))")
                        }
                    }
                }
            }
        }
    }

    private func handleServerMessage(_ m: [String: Any]) {
        let type = m["type"] as? String ?? ""
        switch type {
        case "ready":
            lastFieldPoint = nil
            hud.setFoxState("listening", label: "Dinliyor")
            DispatchQueue.global(qos: .userInitiated).async { [weak self] in
                guard let self, self.isActive else { return }
                // Fast <12ms AX context only — do NOT upload unsolicited JPEG frames on ready so voice prefill stays <550ms!
                self.pushAXContext(onlyIfChanged: false)
            }
            if let trailing = pendingWakeText, !trailing.isEmpty {
                pendingWakeText = nil
                sendJSON(["type": "text", "text": trailing])
            } else {
                DispatchQueue.main.async { [weak self] in
                    self?.scheduleAutoStandby(seconds: 25.0)
                }
            }
        case "progress_audio":
            let label = m["label"] as? String ?? "Düşünüyorum, az bekler misin?"
            let chunks = m["chunks"] as? [String] ?? []
            DispatchQueue.main.async { [weak self] in
                guard let self, self.isActive else { return }
                self.cancelAutoStandby()
                self.armStepWatchdog(seconds: 34.0)
                let pt = self.lastFieldPoint
                self.hud.setFoxState("thinking", x: pt?.x, y: pt?.y, label: label)
                if !self.audio.playing && !chunks.isEmpty {
                    self.playingProgressCue = true
                    for b64 in chunks {
                        self.audio.playPCM24k(base64: b64)
                    }
                }
            }
        case "audio":
            DispatchQueue.main.async { [weak self] in
                guard let self else { return }
                self.lastFieldPoint = nil
                self.cancelAutoStandby()
                self.cancelStepWatchdog()
                // If MEZE was in the middle of saying 'Düşünüyorum, çok az daha bekler misin?', cut smoothly into the real reply!
                if self.playingProgressCue {
                    self.playingProgressCue = false
                    self.audio.interruptPlayback()
                }
                self.hud.setFoxState("speaking", label: "Konuşuyor")
            }
            if let b64 = m["data"] as? String {
                audio.playPCM24k(base64: b64)
            }
        case "turn_complete":
            DispatchQueue.main.async { [weak self] in
                guard let self, self.isActive else { return }
                if self.pendingToolCalls > 0 || self.automationBusy || self.delegationBusy {
                    return
                }
                self.cancelStepWatchdog()
                if self.audio.playing && !self.playingProgressCue {
                    self.turnCompletedPendingStandby = true
                } else {
                    self.audio.busyMode = false
                    self.hud.setFoxState("listening", label: "Dinliyor")
                    self.scheduleAutoStandby(seconds: 45.0)
                }
            }
        case "barge_in":
            audio.interruptPlayback()
            hud.setFoxState("listening", label: "Dinliyor")
        case "transcript":
            break
        case "thinking":
            DispatchQueue.main.async { [weak self] in
                guard let self else { return }
                self.cancelAutoStandby()
                let pt = self.lastFieldPoint
                self.hud.setFoxState("thinking", x: pt?.x, y: pt?.y, label: "Düşünüyor")
            }
        case "tool_start":
            let name = m["name"] as? String ?? ""
            let args = m["args"] as? [String: Any] ?? [:]
            let actDetail = (args["action"] as? String) ?? (args["app_name"] as? String) ?? ""
            if let xn = args["x"] as? NSNumber, let yn = args["y"] as? NSNumber {
                lastFieldPoint = CGPoint(x: xn.doubleValue, y: yn.doubleValue)
            }
            DispatchQueue.main.async { [weak self] in
                guard let self else { return }
                self.audio.busyMode = true
                self.pendingToolCalls += 1
                if name == "ask_hermes" {
                    self.delegationBusy = true
                }
                self.cancelAutoStandby()
                self.armStepWatchdog(seconds: 34.0)
                // For desktop_action, let client_action drive the fox directly to the target without yanking it back to dock first!
                if name == "desktop_action" {
                    return
                }
                let rawLabel = actDetail.isEmpty ? name : actDetail
                let clean = rawLabel.replacingOccurrences(of: "_", with: " ")
                let pt = self.lastFieldPoint
                self.hud.setFoxState("thinking", x: pt?.x, y: pt?.y, label: clean.isEmpty ? "Düşünüyor" : clean)
            }
        case "hermes_tool":
            let tool = m["tool"] as? String ?? ""
            DispatchQueue.main.async { [weak self] in
                self?.audio.busyMode = true
                self?.delegationBusy = true
                self?.cancelAutoStandby()
                self?.armStepWatchdog(seconds: 40.0)
                self?.hud.setFoxState("thinking", label: tool.isEmpty ? "İşleniyor" : tool)
            }
        case "tool_done":
            DispatchQueue.main.async { [weak self] in
                guard let self else { return }
                self.pendingToolCalls = max(0, self.pendingToolCalls - 1)
                self.cancelAutoStandby()
                self.armStepWatchdog(seconds: 30.0)
                // Stay right beside the last target while checking `after_elements` between chained steps!
                let pt = self.lastFieldPoint
                self.hud.setFoxState("thinking", x: pt?.x, y: pt?.y, label: "Kontrol ediyor")
            }
        case "hud_notify":
            let title = m["title"] as? String ?? "MEZE"
            let body = m["message"] as? String ?? ""
            let level = m["level"] as? String ?? "info"
            let color: NSColor = (level == "urgent") ? .systemRed : (level == "warn" ? .systemOrange : .systemCyan)
            hud.show(status: "\(title): \(body)", color: color)
            if level == "urgent" || level == "warn" {
                hud.setFoxState("alert", label: body)
            }
        case "hud_highlight":
            let x = CGFloat(m["x"] as? Double ?? 200)
            let y = CGFloat(m["y"] as? Double ?? 200)
            let w = CGFloat(m["width"] as? Double ?? 180)
            let h = CGFloat(m["height"] as? Double ?? 48)
            let label = m["label"] as? String ?? "Target"
            let duration = m["duration"] as? Double ?? 3.5
            hud.highlight(x: x, y: y, width: w, height: h, label: label, duration: duration)
        case "approval_alert":
            let summary = m["summary"] as? String ?? "Onay gerekiyor"
            let kind = m["kind"] as? String ?? "approval"
            hud.show(
                status: "⚠️ E.D.I.T.H. Onay Gerekli (\(kind))",
                subtitle: "Onayla: \(summary)",
                color: .systemOrange
            )
            hud.setFoxState("alert", label: "Onay: \(summary.prefix(24))")
        case "approval_settled":
            hud.show(status: "MEZE · Onay tamam", color: .systemGreen)
            hud.setFoxState("listening", label: "MEZE · Dinliyor")
        case "shield_state":
            let locked = m["locked"] as? Bool ?? false
            shield.manualLocked = locked
            if locked {
                hud.setFoxState("shield", label: "Gizlilik Kilidi")
            } else if isActive {
                hud.setFoxState("listening", label: "Dinliyor")
                pushAXContext(onlyIfChanged: false)
            } else {
                hud.setFoxState("idle", label: "")
            }
        case "delegation_done":
            DispatchQueue.main.async { [weak self] in
                self?.delegationBusy = false
            }
            let summary = m["summary"] as? String ?? "Hermes task complete"
            hud.show(status: "KAREN · \(summary)", color: .systemCyan)
        case "idle_sleep":
            stop(reason: "Bekleme modu")
        case "disconnected":
            let reason = m["reason"] as? String ?? "Bağlantı kapandı"
            stop(reason: reason)
        case "client_action":
            let reqID = m["id"] as? String ?? ""
            let args = m["args"] as? [String: Any] ?? [:]
            let actLower = (args["action"] as? String ?? "").lowercased()
            DispatchQueue.main.async { [weak self] in self?.cancelAutoStandby() }
            DispatchQueue.global(qos: .userInteractive).async { [weak self] in
                guard let self else { return }
                self.automationBusy = true
                var res = self.executeClientAction(args)
                if let rx = (res["x"] as? NSNumber)?.doubleValue, let ry = (res["y"] as? NSNumber)?.doubleValue {
                    DispatchQueue.main.async { [weak self] in
                        self?.lastFieldPoint = CGPoint(x: rx, y: ry)
                    }
                }
                // Fast action-aware settle + <120ms `.fast` hybrid AX/OCR (no double screenshot, no unsolicited JPEG upload!)
                if actLower != "capture_screen" {
                    let settleUs: useconds_t = {
                        switch actLower {
                        case "open_app", "focus_app", "batch": return 130_000
                        case "click_point", "click", "double_click", "dclick", "act_element": return 85_000
                        default: return 30_000
                        }
                    }()
                    usleep(settleUs)
                    if let hybrid = self.screen.captureHybridContext(maxDepth: 9, limit: 75, ocrMode: "fast"),
                       !hybrid.ctx.sensitive {
                        res["after_app"] = hybrid.ctx.appName
                        res["after_title"] = hybrid.ctx.windowTitle
                        if !hybrid.ctx.url.isEmpty { res["after_url"] = hybrid.ctx.url }
                        res["after_element_count"] = hybrid.ctx.elements.count
                        res["after_ocr_elements"] = hybrid.ocrAdded
                        res["after_elements"] = String(hybrid.ctx.axSummary.prefix(2200))
                    }
                }
                self.automationBusy = false
                self.sendJSON(["type": "client_result", "id": reqID, "result": res])
            }
        case "error":
            let err = m["error"] as? String ?? "Error"
            hud.show(status: "⚠️ \(err)", color: .systemRed)
            hud.setFoxState("alert", label: "Hata: \(err.prefix(24))")
            DispatchQueue.main.asyncAfter(deadline: .now() + 2.2) { [weak self] in
                self?.stop(reason: "Hata")
            }
        default:
            break
        }
    }

    private func executeClientAction(_ args: [String: Any]) -> [String: Any] {
        let action = (args["action"] as? String ?? "").lowercased()
        switch action {
        case "capture_screen":
            let mode = args["mode"] as? String ?? "window"
            let som = args["som"] as? Bool ?? true
            let force = args["force"] as? Bool ?? true
            let hybrid = screen.captureHybridContext(maxDepth: 10, limit: 110, ocrMode: "accurate")
            if let ctx = hybrid?.ctx, ctx.sensitive {
                return ["ok": false, "shielded": true, "error": "PrivacyShield active: \(ctx.shieldReason)"]
            }
            var resp: [String: Any] = ["ok": true]
            if let ctx = hybrid?.ctx {
                resp["app"] = ctx.appName
                resp["title"] = ctx.windowTitle
                if !ctx.url.isEmpty { resp["url"] = ctx.url }
                if !ctx.selectedText.isEmpty { resp["selected_text"] = ctx.selectedText }
                resp["element_count"] = ctx.elements.count
                resp["ocr_elements"] = hybrid?.ocrAdded ?? 0
                resp["visible_screen_content"] = String(ctx.axSummary.prefix(3400))
            }
            if let shot = screen.captureScreenJPEG(mode: mode, maxWidth: 1280, quality: 0.68, annotateSoM: som, force: force) {
                sendJSON(["type": "video", "data": shot.base64])
                resp["sent_frame"] = true
                resp["width"] = shot.width
                resp["height"] = shot.height
                resp["elapsed_ms"] = shot.elapsedMs
                return resp
            }
            if hybrid != nil {
                resp["sent_frame"] = false
                return resp
            }
            return ["ok": false, "error": "PrivacyShield blocked capture or Screen Recording permission missing"]
        case "batch":
            guard let steps = args["steps"] as? [[String: Any]], !steps.isEmpty else {
                return ["ok": false, "error": "Missing steps array for batch"]
            }
            return screen.runBatch(steps: steps, hud: hud) { [weak self] in
                self?.isActive == false
            }
        default:
            return screen.executeSingleStep(args, hud: hud)
        }
    }
}
