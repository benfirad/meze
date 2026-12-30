import AppKit
import Foundation
import Network

/// Ultra-low-latency loopback-only (`127.0.0.1:8795`) HTTP/JSON-RPC control server embedded inside
/// Karen.app so local & SSH-bridged AI agents (T3 Code, Hermes, Antigravity, Codex) can perceive
/// and control macOS at native Skydive speeds (~10-40ms AX tree, <5ms AXPress, ~35ms SCK JPEG).
final class SkydiveServer {
    private let port: UInt16
    private let screen: ScreenSense
    private let hud: KarenHUD
    private let shield: PrivacyShield
    private let audio: AudioEngine?
    private let queue = DispatchQueue(label: "dev.hermes.karen.skydive", qos: .userInteractive, attributes: .concurrent)
    private var listener: NWListener?

    private let stateLock = NSLock()
    private var _automationBusy = false
    private var _aborted = false

    var automationBusy: Bool {
        stateLock.withLock { _automationBusy }
    }

    init(port: UInt16 = 8795, screen: ScreenSense, hud: KarenHUD, shield: PrivacyShield, audio: AudioEngine? = nil) {
        self.port = port
        self.screen = screen
        self.hud = hud
        self.shield = shield
        self.audio = audio
    }

    func start() {
        do {
            let params = NWParameters.tcp
            params.allowLocalEndpointReuse = true
            // Strictly bind to loopback only (127.0.0.1)
            params.requiredLocalEndpoint = NWEndpoint.hostPort(
                host: .ipv4(.loopback),
                port: NWEndpoint.Port(rawValue: port)!
            )
            let nwListener = try NWListener(using: params)
            nwListener.newConnectionHandler = { [weak self] conn in
                self?.handleConnection(conn)
            }
            nwListener.start(queue: queue)
            self.listener = nwListener
        } catch {
            fputs("[skydive] Failed to start loopback server on 127.0.0.1:\(port): \(error)\n", stderr)
        }
    }

    func stop() {
        triggerAbort()
        listener?.cancel()
        listener = nil
    }

    func triggerAbort() {
        stateLock.withLock { _aborted = true }
    }

    private func isAborted() -> Bool {
        stateLock.withLock { _aborted }
    }

    private func tryAcquireBusy() -> Bool {
        stateLock.withLock {
            if _automationBusy { return false }
            _automationBusy = true
            _aborted = false
            return true
        }
    }

    private func releaseBusy() {
        stateLock.withLock {
            _automationBusy = false
        }
    }

    private func handleConnection(_ conn: NWConnection) {
        conn.start(queue: queue)
        let deadline = DispatchSource.makeTimerSource(queue: queue)
        deadline.schedule(deadline: .now() + 30.0)
        deadline.setEventHandler {
            conn.cancel()
        }
        deadline.resume()
        receiveHTTPRequest(conn: conn, buffer: Data(), deadline: deadline)
    }

    private func receiveHTTPRequest(conn: NWConnection, buffer: Data, deadline: DispatchSourceTimer) {
        conn.receive(minimumIncompleteLength: 1, maximumLength: 262_144) { [weak self] data, _, isComplete, err in
            guard let self else { deadline.cancel(); conn.cancel(); return }
            if err != nil {
                deadline.cancel()
                conn.cancel()
                return
            }
            var acc = buffer
            if let data { acc.append(data) }

            if let headerEnd = acc.range(of: Data("\r\n\r\n".utf8)) {
                let headerData = acc.subdata(in: 0..<headerEnd.lowerBound)
                let bodyStart = headerEnd.upperBound
                let headerStr = String(data: headerData, encoding: .utf8) ?? ""
                let contentLength = self.parseContentLength(headerStr)
                if contentLength < 0 || contentLength > 4 * 1024 * 1024 {
                    deadline.cancel()
                    self.sendJSON(conn: conn, status: 400, payload: ["ok": false, "error": "Payload too large or invalid Content-Length"])
                    return
                }
                if acc.count - bodyStart >= contentLength {
                    deadline.cancel()
                    let body = acc.subdata(in: bodyStart..<(bodyStart + contentLength))
                    self.dispatchHTTP(headerStr: headerStr, body: body, conn: conn)
                    return
                }
            }
            if acc.count > 4 * 1024 * 1024 {
                deadline.cancel()
                self.sendJSON(conn: conn, status: 400, payload: ["ok": false, "error": "Request exceeds 4MB limit"])
                return
            }
            if isComplete {
                deadline.cancel()
                conn.cancel()
                return
            }
            self.receiveHTTPRequest(conn: conn, buffer: acc, deadline: deadline)
        }
    }

    private func parseContentLength(_ header: String) -> Int {
        for line in header.split(separator: "\r\n") {
            let low = line.lowercased()
            if low.hasPrefix("content-length:") {
                let val = line.dropFirst("content-length:".count).trimmingCharacters(in: .whitespaces)
                return Int(val) ?? 0
            }
        }
        return 0
    }

    private func dispatchHTTP(headerStr: String, body: Data, conn: NWConnection) {
        let firstLine = headerStr.split(separator: "\r\n", maxSplits: 1).first.map(String.init) ?? ""
        let parts = firstLine.split(separator: " ")
        let method = parts.first.map(String.init) ?? "GET"
        let rawTarget = parts.count > 1 ? String(parts[1]) : "/"
        let targetParts = rawTarget.split(separator: "?", maxSplits: 1)
        let path = String(targetParts[0])
        let query = targetParts.count > 1 ? parseQuery(String(targetParts[1])) : [:]

        var jsonBody: [String: Any] = [:]
        if !body.isEmpty {
            guard let obj = try? JSONSerialization.jsonObject(with: body) as? [String: Any] else {
                sendJSON(conn: conn, status: 400, payload: ["ok": false, "error": "Invalid JSON body"])
                return
            }
            jsonBody = obj
        }

        let (status, payload): (Int, [String: Any]) = route(method: method, path: path, query: query, body: jsonBody)
        sendJSON(conn: conn, status: status, payload: payload)
    }

    private func route(
        method: String,
        path: String,
        query: [String: String],
        body: [String: Any]
    ) -> (Int, [String: Any]) {
        switch (method, path) {
        case ("GET", "/health"):
            let perms = screen.checkPermissions()
            let front = DispatchQueue.main.sync { NSWorkspace.shared.frontmostApplication?.localizedName ?? "" }
            return (200, [
                "ok": true,
                "engine": "karen-skydive",
                "version": "0.4.0",
                "port": Int(port),
                "loopback_only": true,
                "shield_locked": shield.manualLocked,
                "busy": automationBusy,
                "front_app": front,
                "permissions": perms,
                "audio": audio?.debugSnapshot() ?? ["mic_permission": AudioEngine.microphonePermissionStatus()],
                "features": ["ax_tree", "vision_ocr", "warm_scstream", "som_overlay", "batch", "wait_settled"],
            ])

        case ("GET", "/apps"):
            return (200, ["ok": true, "apps": screen.listVisibleApps()])

        case ("GET", "/tree"):
            let depth = Int(query["depth"] ?? "") ?? 12
            let limit = Int(query["limit"] ?? "") ?? 120
            let compact = (query["compact"] ?? "0") == "1"
            let ocrMode = query["ocr"] ?? "auto"
            guard let hybrid = screen.captureHybridContext(maxDepth: depth, limit: limit, ocrMode: ocrMode) else {
                return (500, ["ok": false, "error": "No active application"])
            }
            let ctx = hybrid.ctx
            var resp: [String: Any] = [
                "ok": !ctx.sensitive,
                "sensitive": ctx.sensitive,
                "shield_reason": ctx.shieldReason,
                "app": ctx.appName,
                "bundle_id": ctx.bundleID,
                "title": ctx.windowTitle,
                "url": ctx.url,
                "selected_text": ctx.selectedText,
                "element_count": ctx.elements.count,
                "ocr_added": hybrid.ocrAdded,
                "elapsed_ms": round(ctx.elapsedMs * 10) / 10,
                "summary": ctx.axSummary,
            ]
            if !compact {
                resp["elements"] = ctx.elements.map { $0.toDict() }
            }
            return (200, resp)

        case ("POST", "/ocr"):
            if shield.manualLocked {
                return (403, ["ok": false, "shielded": true, "error": "PrivacyShield locked"])
            }
            let mode = body["mode"] as? String ?? "window"
            let accurate = body["accurate"] as? Bool ?? false
            guard let ocr = screen.recognizeTextOCR(mode: mode, accurate: accurate) else {
                return (500, ["ok": false, "error": "OCR failed or PrivacyShield blocked window"])
            }
            return (200, [
                "ok": true,
                "count": ocr.nodes.count,
                "source": ocr.source,
                "elapsed_ms": ocr.elapsedMs,
                "summary": ocr.nodes.map(\.compactLine).joined(separator: "\n"),
                "elements": ocr.nodes.map { $0.toDict() },
            ])

        case ("POST", "/shot"):
            if shield.manualLocked {
                return (403, ["ok": false, "shielded": true, "error": "PrivacyShield locked"])
            }
            let mode = body["mode"] as? String ?? "window"
            let maxWidth = body["max_width"] as? Int ?? 1280
            let quality = body["quality"] as? Double ?? 0.68
            let som = body["som"] as? Bool ?? false
            let outPath = body["out"] as? String
            guard let shot = screen.captureScreenJPEG(
                mode: mode,
                maxWidth: maxWidth,
                quality: quality,
                annotateSoM: som,
                force: true
            ) else {
                return (500, ["ok": false, "error": "Capture failed or PrivacyShield blocked window"])
            }
            var resp: [String: Any] = [
                "ok": true,
                "width": shot.width,
                "height": shot.height,
                "bytes": shot.data.count,
                "som": som,
                "source": shot.source,
                "changed": shot.changed,
                "elapsed_ms": shot.elapsedMs,
            ]
            if let outPath, !outPath.isEmpty {
                do {
                    try shot.data.write(to: URL(fileURLWithPath: outPath))
                    resp["path"] = outPath
                } catch {
                    return (500, ["ok": false, "error": "Write failed: \(error.localizedDescription)"])
                }
            } else {
                resp["base64"] = shot.base64
            }
            return (200, resp)

        case ("POST", "/act"):
            if shield.manualLocked {
                return (403, ["ok": false, "shielded": true, "error": "PrivacyShield locked"])
            }
            guard tryAcquireBusy() else {
                return (409, ["ok": false, "error": "Another Skydive action or batch is currently running"])
            }
            let t0 = CFAbsoluteTimeGetCurrent()
            defer { releaseBusy() }
            var res = screen.executeSingleStep(body, hud: hud)
            res["elapsed_ms"] = round((CFAbsoluteTimeGetCurrent() - t0) * 10000) / 10.0
            return (200, res)

        case ("POST", "/batch"):
            if shield.manualLocked {
                return (403, ["ok": false, "shielded": true, "error": "PrivacyShield locked"])
            }
            guard let steps = body["steps"] as? [[String: Any]], !steps.isEmpty else {
                return (400, ["ok": false, "error": "Missing non-empty 'steps' array"])
            }
            guard tryAcquireBusy() else {
                return (409, ["ok": false, "error": "Another Skydive action or batch is currently running"])
            }
            defer { releaseBusy() }
            var res = screen.runBatch(steps: steps, hud: hud) { [weak self] in
                self?.isAborted() ?? true
            }
            if (body["return_tree"] as? Bool) == true,
               let ctx = screen.captureActiveContext(onlyIfChanged: false, maxDepth: 10, limit: 80) {
                res["after_tree"] = [
                    "app": ctx.appName,
                    "title": ctx.windowTitle,
                    "url": ctx.url,
                    "element_count": ctx.elements.count,
                    "summary": ctx.axSummary,
                ]
            }
            return (200, res)

        case ("POST", "/stop"):
            triggerAbort()
            return (200, ["ok": true, "stopped": true])

        case ("POST", "/request-permissions"):
            let perms = screen.requestPermissions()
            AudioEngine.requestMicrophoneAccess()
            return (200, ["ok": true, "prompted": true, "permissions": perms, "mic_permission": AudioEngine.microphonePermissionStatus()])

        case ("POST", "/fox"):
            let st = body["state"] as? String ?? "acting"
            let x = (body["x"] as? Double).map { CGFloat($0) }
            let y = (body["y"] as? Double).map { CGFloat($0) }
            let label = body["label"] as? String ?? ""
            let pulse = body["pulse"] as? Bool ?? false
            hud.setFoxState(st, x: x, y: y, label: label, pulse: pulse)
            if let lvl = body["level"] as? Double {
                hud.updateLevel(Float(lvl))
            }
            return (200, ["ok": true, "state": st, "label": label])

        default:
            return (404, ["ok": false, "error": "Not found: \(method) \(path)"])
        }
    }

    private func parseQuery(_ q: String) -> [String: String] {
        var out: [String: String] = [:]
        for pair in q.split(separator: "&") {
            let kv = pair.split(separator: "=", maxSplits: 1)
            if kv.count == 2 {
                let k = String(kv[0]).removingPercentEncoding ?? String(kv[0])
                let v = String(kv[1]).removingPercentEncoding ?? String(kv[1])
                out[k] = v
            }
        }
        return out
    }

    private func sendJSON(conn: NWConnection, status: Int, payload: [String: Any]) {
        let bodyData = (try? JSONSerialization.data(withJSONObject: payload)) ?? Data("{}".utf8)
        let reason: String = {
            switch status {
            case 200: return "OK"
            case 400: return "Bad Request"
            case 403: return "Forbidden"
            case 404: return "Not Found"
            case 409: return "Conflict"
            default: return "Internal Server Error"
            }
        }()
        let header = "HTTP/1.1 \(status) \(reason)\r\nContent-Type: application/json; charset=utf-8\r\nContent-Length: \(bodyData.count)\r\nConnection: close\r\n\r\n"
        var resp = Data(header.utf8)
        resp.append(bodyData)
        conn.send(content: resp, completion: .contentProcessed { _ in
            conn.cancel()
        })
    }
}
