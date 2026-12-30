import AppKit
import ApplicationServices
import CoreGraphics
import Foundation
import ImageIO
import ScreenCaptureKit
import UniformTypeIdentifiers
import Vision

/// Tag written to `CGEventField.eventSourceUserData` on every synthetic KAREN/Skydive event
/// so the human-takeover kill-switch never self-triggers on our own cursor movements.
let kKarenSyntheticEventTag: Int64 = 0x4B524E01

struct AXElementNode {
    let id: Int
    let role: String
    let title: String
    let valuePreview: String
    let frame: CGRect
    let enabled: Bool
    let element: AXUIElement?

    var centerX: Int { Int(frame.midX.rounded()) }
    var centerY: Int { Int(frame.midY.rounded()) }

    func toDict() -> [String: Any] {
        var d: [String: Any] = [
            "id": id,
            "role": role,
            "title": title,
            "x": centerX,
            "y": centerY,
            "w": Int(frame.width.rounded()),
            "h": Int(frame.height.rounded()),
            "enabled": enabled,
        ]
        if !valuePreview.isEmpty {
            d["value"] = valuePreview
        }
        return d
    }

    var compactLine: String {
        let shortRole = role.hasPrefix("AX") ? String(role.dropFirst(2)) : role
        let valPart = valuePreview.isEmpty ? "" : " val=\"\(valuePreview.prefix(32))\""
        return "[\(id)] \(shortRole) \"\(title.prefix(56))\"\(valPart) @(\(centerX),\(centerY)) \(Int(frame.width))x\(Int(frame.height))"
    }
}

struct ScreenContext {
    let appName: String
    let bundleID: String
    let windowTitle: String
    let url: String
    let selectedText: String
    let axSummary: String
    let elements: [AXElementNode]
    let sensitive: Bool
    let shieldReason: String
    let elapsedMs: Double
}

/// High-speed Skydive-grade macOS perception & control engine:
/// - Deep AXUIElement tree with Chromium/Electron AXManualAccessibility activation
/// - Cached `@id` AXElementNode map enabling <3ms background AXPress / AXValue actions
/// - Hardware-accelerated ScreenCaptureKit + ImageIO JPEG + optional Set-of-Mark (SoM) overlay
/// - Full tagged CGEvent suite (click/dclick/rclick/drag/scroll/chunked-or-paste typing/full shortcuts)
/// - Atomic compound batch runner with per-step PrivacyShield & kill-switch checks
final class ScreenSense {
    private let shield: PrivacyShield
    private var lastFrameDigest: Int = 0
    private var lastContextDigest: Int = 0
    private var elementCache: [Int: AXElementNode] = [:]
    private var cachedShareable: (ts: TimeInterval, content: SCShareableContent)?
    private var enabledManualAXPids: Set<pid_t> = []
    private let lock = NSLock()
    private var workspaceObserver: NSObjectProtocol?
    let warmStream = WarmStreamBuffer()

    var onAppChanged: (() -> Void)?

    private static let interactiveRoles: Set<String> = [
        "AXButton", "AXLink", "AXTextField", "AXTextArea", "AXSearchField",
        "AXComboBox", "AXCheckBox", "AXRadioButton", "AXPopUpButton",
        "AXMenuButton", "AXMenuItem", "AXTab", "AXTabButton",
        "AXDisclosureTriangle", "AXSlider", "AXIncrementor", "AXSwitch",
        "AXToolbarButton"
    ]

    private static let passthroughRoles: Set<String> = [
        "AXWindow", "AXGroup", "AXScrollArea", "AXSplitGroup", "AXLayoutArea",
        "AXTabGroup", "AXToolbar", "AXWebArea", "AXList", "AXOutline",
        "AXTable", "AXRow", "AXCell", "AXSheet", "AXPopover", "AXDrawer", "AXBox", "AXGeneric"
    ]

    init(shield: PrivacyShield) {
        self.shield = shield
        workspaceObserver = NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didActivateApplicationNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            self?.invalidateShareableCache()
            self?.onAppChanged?()
        }
    }

    deinit {
        if let obs = workspaceObserver {
            NSWorkspace.shared.notificationCenter.removeObserver(obs)
        }
    }

    func invalidateShareableCache() {
        lock.withLock { cachedShareable = nil }
    }

    // MARK: - Permissions & Apps

    func checkPermissions() -> [String: Bool] {
        let ax = AXIsProcessTrusted()
        let screen = CGPreflightScreenCaptureAccess()
        return ["accessibility": ax, "screen_recording": screen]
    }

    /// Triggers official macOS TCC permission prompts for Accessibility and Screen Recording
    /// so macOS registers the current binary's signature in System Settings automatically.
    func requestPermissions() -> [String: Bool] {
        let work: () -> [String: Bool] = {
            let opts = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary
            let ax = AXIsProcessTrustedWithOptions(opts)
            let screen = CGRequestScreenCaptureAccess()
            return ["accessibility": ax, "screen_recording": screen]
        }
        return Thread.isMainThread ? work() : DispatchQueue.main.sync(execute: work)
    }

    func listVisibleApps() -> [[String: Any]] {
        let runOnMain: () -> [[String: Any]] = {
            let frontPid = NSWorkspace.shared.frontmostApplication?.processIdentifier ?? -1
            return NSWorkspace.shared.runningApplications
                .filter { $0.activationPolicy == .regular && !$0.isTerminated }
                .map { app in
                    [
                        "name": app.localizedName ?? "",
                        "bundle_id": app.bundleIdentifier ?? "",
                        "pid": Int(app.processIdentifier),
                        "active": app.processIdentifier == frontPid,
                        "hidden": app.isHidden,
                    ]
                }
        }
        return Thread.isMainThread ? runOnMain() : DispatchQueue.main.sync(execute: runOnMain)
    }

    // MARK: - Deep AXUIElement Tree + Set-of-Mark Cache

    func captureActiveContext(
        onlyIfChanged: Bool = false,
        maxDepth: Int = 12,
        limit: Int = 120
    ) -> ScreenContext? {
        let t0 = CFAbsoluteTimeGetCurrent()
        let frontInfo: (name: String, bundleID: String, pid: pid_t)? = {
            let fetch: () -> (String, String, pid_t)? = {
                guard let front = NSWorkspace.shared.frontmostApplication else { return nil }
                return (front.localizedName ?? "App", front.bundleIdentifier ?? "", front.processIdentifier)
            }
            return Thread.isMainThread ? fetch() : DispatchQueue.main.sync(execute: fetch)
        }()
        guard let frontInfo else {
            return nil
        }
        let appName = frontInfo.name
        let bundleID = frontInfo.bundleID
        let pid = frontInfo.pid
        let appElem = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(appElem, 0.6)

        // Enable Chromium / Electron / WebView accessibility tree once per PID
        ensureManualAccessibility(appElem: appElem, pid: pid)

        var title = ""
        var url = ""
        var selectedText = ""
        var nodes: [AXElementNode] = []

        var focusedWin: CFTypeRef?
        if AXUIElementCopyAttributeValue(appElem, kAXFocusedWindowAttribute as CFString, &focusedWin) == .success,
           let win = focusedWin,
           CFGetTypeID(win) == AXUIElementGetTypeID() {
            let axWin = win as! AXUIElement
            title = axString(axWin, kAXTitleAttribute as CFString) ?? ""
            url = axString(axWin, "AXDocument" as CFString) ?? ""

            let verdict = shield.evaluate(appName: appName, bundleID: bundleID, windowTitle: title, url: url)
            if verdict.blocked {
                let elapsed = (CFAbsoluteTimeGetCurrent() - t0) * 1000.0
                lock.withLock { elementCache.removeAll() }
                let shielded = ScreenContext(
                    appName: appName,
                    bundleID: bundleID,
                    windowTitle: "[PRIVACY SHIELD ACTIVE]",
                    url: "",
                    selectedText: "",
                    axSummary: "PrivacyShield active: \(verdict.reason). Content withheld.",
                    elements: [],
                    sensitive: true,
                    shieldReason: verdict.reason,
                    elapsedMs: elapsed
                )
                return acceptOrDedupe(shielded, onlyIfChanged: onlyIfChanged)
            }

            // Capture focused element selected text (never AXSecureTextField)
            var focusedElem: CFTypeRef?
            if AXUIElementCopyAttributeValue(appElem, kAXFocusedUIElementAttribute as CFString, &focusedElem) == .success,
               let fEl = focusedElem,
               CFGetTypeID(fEl) == AXUIElementGetTypeID() {
                let axFocused = fEl as! AXUIElement
                let role = axString(axFocused, kAXRoleAttribute as CFString) ?? ""
                if role != "AXSecureTextField" {
                    if let sel = axString(axFocused, kAXSelectedTextAttribute as CFString), !sel.isEmpty {
                        selectedText = String(sel.prefix(600))
                    }
                }
            }

            var visited = 0
            let maxVisits = max(800, limit * 10)
            let winBounds = axFrame(axWin)?.insetBy(dx: -12, dy: -12)
            collectAX(
                axWin,
                depth: 0,
                maxDepth: maxDepth,
                limit: limit,
                visibleBounds: winBounds,
                visited: &visited,
                maxVisits: maxVisits,
                into: &nodes,
                detectedURL: &url
            )
        } else {
            let verdict = shield.evaluate(appName: appName, bundleID: bundleID, windowTitle: "", url: "")
            if verdict.blocked {
                let elapsed = (CFAbsoluteTimeGetCurrent() - t0) * 1000.0
                lock.withLock { elementCache.removeAll() }
                let shielded = ScreenContext(
                    appName: appName,
                    bundleID: bundleID,
                    windowTitle: "[PRIVACY SHIELD ACTIVE]",
                    url: "",
                    selectedText: "",
                    axSummary: "PrivacyShield active: \(verdict.reason).",
                    elements: [],
                    sensitive: true,
                    shieldReason: verdict.reason,
                    elapsedMs: elapsed
                )
                return acceptOrDedupe(shielded, onlyIfChanged: onlyIfChanged)
            }
        }

        // Re-check after URL discovery inside browser AX tree
        let postVerdict = shield.evaluate(appName: appName, bundleID: bundleID, windowTitle: title, url: url)
        if postVerdict.blocked {
            let elapsed = (CFAbsoluteTimeGetCurrent() - t0) * 1000.0
            lock.withLock { elementCache.removeAll() }
            let shielded = ScreenContext(
                appName: appName,
                bundleID: bundleID,
                windowTitle: "[PRIVACY SHIELD ACTIVE]",
                url: "",
                selectedText: "",
                axSummary: "PrivacyShield active: \(postVerdict.reason).",
                elements: [],
                sensitive: true,
                shieldReason: postVerdict.reason,
                elapsedMs: elapsed
            )
            return acceptOrDedupe(shielded, onlyIfChanged: onlyIfChanged)
        }

        // Cache live AXUIElement handles for <3ms background `actElement(id:)`
        var newCache: [Int: AXElementNode] = [:]
        newCache.reserveCapacity(nodes.count)
        for node in nodes {
            newCache[node.id] = node
        }
        lock.withLock { elementCache = newCache }

        let elapsed = (CFAbsoluteTimeGetCurrent() - t0) * 1000.0
        let summary = nodes.map(\.compactLine).joined(separator: "\n")
        let ctx = ScreenContext(
            appName: appName,
            bundleID: bundleID,
            windowTitle: title,
            url: url,
            selectedText: selectedText,
            axSummary: summary,
            elements: nodes,
            sensitive: false,
            shieldReason: "",
            elapsedMs: elapsed
        )
        return acceptOrDedupe(ctx, onlyIfChanged: onlyIfChanged)
    }

    private func ensureManualAccessibility(appElem: AXUIElement, pid: pid_t) {
        let needsInit: Bool = lock.withLock {
            if enabledManualAXPids.contains(pid) { return false }
            enabledManualAXPids.insert(pid)
            return true
        }
        if needsInit {
            AXUIElementSetAttributeValue(appElem, "AXManualAccessibility" as CFString, kCFBooleanTrue)
            AXUIElementSetAttributeValue(appElem, "AXEnhancedUserInterface" as CFString, kCFBooleanTrue)
        }
    }

    private func acceptOrDedupe(_ ctx: ScreenContext, onlyIfChanged: Bool) -> ScreenContext? {
        var hasher = Hasher()
        hasher.combine(ctx.appName)
        hasher.combine(ctx.windowTitle)
        hasher.combine(ctx.url)
        hasher.combine(ctx.selectedText)
        hasher.combine(ctx.sensitive)
        hasher.combine(ctx.axSummary.prefix(600))
        let digest = hasher.finalize()
        return lock.withLock {
            if onlyIfChanged && digest == lastContextDigest {
                return nil
            }
            lastContextDigest = digest
            return ctx
        }
    }

    // MARK: - Background AX Element Actions (<3ms, no cursor steal when supported)

    func cachedElement(id: Int) -> AXElementNode? {
        lock.withLock { elementCache[id] }
    }

    func actElement(id: Int, op: String = "press", value: String? = nil) -> [String: Any] {
        let t0 = CFAbsoluteTimeGetCurrent()
        guard let node = cachedElement(id: id) else {
            return ["ok": false, "error": "Element @\(id) not in cache. Call tree first."]
        }
        if let axEl = node.element {
            let role = axString(axEl, kAXRoleAttribute as CFString) ?? node.role
            if role == "AXSecureTextField" {
                return ["ok": false, "shielded": true, "error": "PrivacyShield blocked AXSecureTextField."]
            }
        }

        let opLower = op.lowercased()
        switch opLower {
        case "press", "click":
            if let axEl = node.element, AXUIElementPerformAction(axEl, kAXPressAction as CFString) == .success {
                let ms = (CFAbsoluteTimeGetCurrent() - t0) * 1000.0
                return ["ok": true, "id": id, "method": "ax_press", "x": node.centerX, "y": node.centerY, "ms": round(ms * 10) / 10]
            }
            // Fallback (or OCRText element): precise CGEvent click at element center
            clickPoint(x: Double(node.centerX), y: Double(node.centerY))
            let ms = (CFAbsoluteTimeGetCurrent() - t0) * 1000.0
            let method = node.element == nil ? "ocr_cg_click" : "cg_click_fallback"
            return ["ok": true, "id": id, "method": method, "x": node.centerX, "y": node.centerY, "ms": round(ms * 10) / 10]

        case "focus":
            let ok = (node.element != nil) && (AXUIElementSetAttributeValue(node.element!, kAXFocusedAttribute as CFString, kCFBooleanTrue) == .success)
            if !ok {
                clickPoint(x: Double(node.centerX), y: Double(node.centerY))
            }
            let ms = (CFAbsoluteTimeGetCurrent() - t0) * 1000.0
            return ["ok": true, "id": id, "method": ok ? "ax_focus" : "cg_click_focus", "ms": round(ms * 10) / 10]

        case "double_click", "dclick":
            clickPoint(x: Double(node.centerX), y: Double(node.centerY), button: "left", clicks: 2)
            let ms = (CFAbsoluteTimeGetCurrent() - t0) * 1000.0
            return ["ok": true, "id": id, "method": "cg_double_click", "x": node.centerX, "y": node.centerY, "ms": round(ms * 10) / 10]

        case "right_click", "rclick":
            clickPoint(x: Double(node.centerX), y: Double(node.centerY), button: "right", clicks: 1)
            let ms = (CFAbsoluteTimeGetCurrent() - t0) * 1000.0
            return ["ok": true, "id": id, "method": "cg_right_click", "x": node.centerX, "y": node.centerY, "ms": round(ms * 10) / 10]

        case "set_value", "type":
            let text = value ?? ""
            if let axEl = node.element, AXUIElementSetAttributeValue(axEl, kAXValueAttribute as CFString, text as CFTypeRef) == .success {
                let ms = (CFAbsoluteTimeGetCurrent() - t0) * 1000.0
                return ["ok": true, "id": id, "method": "ax_set_value", "chars": text.count, "ms": round(ms * 10) / 10]
            }
            // Fallback: focus element then fast-type
            clickPoint(x: Double(node.centerX), y: Double(node.centerY))
            usleep(25_000)
            typeText(text)
            let ms = (CFAbsoluteTimeGetCurrent() - t0) * 1000.0
            return ["ok": true, "id": id, "method": "cg_type_fallback", "chars": text.count, "ms": round(ms * 10) / 10]

        default:
            return ["ok": false, "error": "Unsupported element op: \(op)"]
        }
    }

    // MARK: - Apple Vision Neural Engine OCR + Hybrid Perception

    func recognizeTextOCR(
        mode: String = "window",
        accurate: Bool = false,
        maxWidth: Int = 1280
    ) -> (nodes: [AXElementNode], elapsedMs: Double, source: String)? {
        let t0 = CFAbsoluteTimeGetCurrent()
        guard let ctx = captureActiveContext(onlyIfChanged: false, maxDepth: 4, limit: 20), !ctx.sensitive else {
            return nil
        }
        let pid: pid_t? = Thread.isMainThread
            ? NSWorkspace.shared.frontmostApplication?.processIdentifier
            : DispatchQueue.main.sync { NSWorkspace.shared.frontmostApplication?.processIdentifier }

        guard let cap = captureCGImageFast(mode: mode, pid: pid, maxWidth: maxWidth) else {
            return nil
        }
        let nodes = runVisionOCR(on: cap.image, sourceFrame: cap.sourceFrame, accurate: accurate, startId: 1)
        let ms = round((CFAbsoluteTimeGetCurrent() - t0) * 10000) / 10.0
        return (nodes, ms, cap.source)
    }

    /// Hybrid Skydive perception: AXUIElement first, then Apple Vision Neural Engine OCR
    /// automatically when `ocrMode == "always"` or (`ocrMode == "auto"` and AX returned <8 elements).
    func captureHybridContext(
        maxDepth: Int = 12,
        limit: Int = 120,
        ocrMode: String = "auto"
    ) -> (ctx: ScreenContext, ocrAdded: Int)? {
        let t0 = CFAbsoluteTimeGetCurrent()
        guard let base = captureActiveContext(onlyIfChanged: false, maxDepth: maxDepth, limit: limit) else {
            return nil
        }
        if base.sensitive {
            return (base, 0)
        }
        let modeLower = ocrMode.lowercased()
        let chromeLabels: Set<String> = [
            "axbutton", "axcheckbox", "axgroup", "axwindow", "axtoolbar",
            "button", "checkbox", "group", "window", "toolbar",
            "close", "minimize", "zoom", "full screen",
            "this button also has an action to zoom the window",
            "este botón también tiene una acción para ampliar la vent"
        ]
        let meaningfulElements = base.elements.filter { el in
            let t = el.title.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            return !t.isEmpty && !chromeLabels.contains(t)
        }
        let meaningfulCount = meaningfulElements.count
        // Detect windows where AX only exposes top toolbars or left tab rails (e.g. Zen vertical tabs up to x=620, Screen Sharing, Electron)
        let minY = base.elements.map { $0.frame.minY }.min() ?? 0
        let minX = base.elements.map { $0.frame.minX }.min() ?? 0
        let maxX = base.elements.map { $0.frame.maxX }.max() ?? 1400
        let spanW = max(200.0, maxX - minX)
        let rightContentCount = meaningfulElements.filter { el in
            CGFloat(el.centerY) > (minY + 95.0) && !(spanW > 700.0 && CGFloat(el.centerX) < (minX + spanW * 0.44))
        }.count
        let shouldRunOCR = (modeLower == "always" || modeLower == "accurate" || modeLower == "fast")
            || (modeLower == "auto" && (meaningfulCount < 10 || rightContentCount < 8))
        guard shouldRunOCR else {
            return (base, 0)
        }

        let pid: pid_t? = Thread.isMainThread
            ? NSWorkspace.shared.frontmostApplication?.processIdentifier
            : DispatchQueue.main.sync { NSWorkspace.shared.frontmostApplication?.processIdentifier }
        guard let cap = captureCGImageFast(mode: "window", pid: pid, maxWidth: 1360) else {
            return (base, 0)
        }

        // Apple Vision .accurate runs in ~340ms on M1 Pro Neural Engine and reads Turkish/Spanish/English UI cleanly
        let useAccurate = (modeLower != "fast")
        let ocrRaw = runVisionOCR(on: cap.image, sourceFrame: cap.sourceFrame, accurate: useAccurate, startId: base.elements.count + 1)
        var merged = base.elements
        var added = 0
        // Guarantee OCR its own dedicated budget (+75 items) so browser tab sidebars NEVER starve out the actual visible web page!
        let maxMerged = limit + 75
        for item in ocrRaw {
            if merged.count >= maxMerged || added >= 75 { break }
            // Deduplicate against existing AX boxes within 18px center distance
            let dup = merged.contains { existing in
                abs(existing.centerX - item.centerX) < 18 && abs(existing.centerY - item.centerY) < 14
            }
            if !dup {
                let reindexed = AXElementNode(
                    id: merged.count + 1,
                    role: item.role,
                    title: item.title,
                    valuePreview: "",
                    frame: item.frame,
                    enabled: true,
                    element: nil
                )
                merged.append(reindexed)
                added += 1
            }
        }

        var newCache: [Int: AXElementNode] = [:]
        newCache.reserveCapacity(merged.count)
        for n in merged { newCache[n.id] = n }
        lock.withLock { elementCache = newCache }

        let totalMs = (CFAbsoluteTimeGetCurrent() - t0) * 1000.0
        let enriched = ScreenContext(
            appName: base.appName,
            bundleID: base.bundleID,
            windowTitle: base.windowTitle,
            url: base.url,
            selectedText: base.selectedText,
            axSummary: merged.map(\.compactLine).joined(separator: "\n"),
            elements: merged,
            sensitive: false,
            shieldReason: "",
            elapsedMs: totalMs
        )
        return (enriched, added)
    }

    private func runVisionOCR(
        on image: CGImage,
        sourceFrame: CGRect,
        accurate: Bool,
        startId: Int
    ) -> [AXElementNode] {
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = accurate ? .accurate : .fast
        req.usesLanguageCorrection = accurate
        req.recognitionLanguages = ["tr-TR", "en-US"]

        let handler = VNImageRequestHandler(cgImage: image, options: [:])
        do {
            try handler.perform([req])
        } catch {
            return []
        }

        guard let obsList = req.results else { return [] }
        var out: [AXElementNode] = []
        var nextId = startId
        for obs in obsList {
            guard let top = obs.topCandidates(1).first else { continue }
            let text = top.string.trimmingCharacters(in: .whitespacesAndNewlines)
            if text.isEmpty || top.confidence < 0.35 { continue }
            let bb = obs.boundingBox
            // Vision bbox is normalized bottom-left; convert to macOS screen top-left coordinates
            let x = sourceFrame.origin.x + bb.origin.x * sourceFrame.width
            let y = sourceFrame.origin.y + (1.0 - bb.origin.y - bb.size.height) * sourceFrame.height
            let w = bb.size.width * sourceFrame.width
            let h = bb.size.height * sourceFrame.height
            if w < 6 || h < 6 { continue }
            out.append(AXElementNode(
                id: nextId,
                role: "OCRText",
                title: String(text.prefix(80)),
                valuePreview: "",
                frame: CGRect(x: x, y: y, width: w, height: h),
                enabled: true,
                element: nil
            ))
            nextId += 1
            if out.count >= 120 { break }
        }
        return out
    }

    // MARK: - Dynamic UI Settled Detector (replaces blind sleep)

    func waitSettled(
        timeoutMs: Int = 2500,
        quietMs: Int = 160,
        requireChange: Bool = false
    ) -> [String: Any] {
        let t0 = CFAbsoluteTimeGetCurrent()
        let timeoutSec = Double(max(100, min(10_000, timeoutMs))) / 1000.0
        let quietSec = Double(max(50, min(2000, quietMs))) / 1000.0

        let initial = warmStream.currentDigestState()
        let startDigest = initial.digest
        var sawChange = false

        while true {
            let now = CFAbsoluteTimeGetCurrent()
            let elapsed = now - t0
            let cur = warmStream.currentDigestState()
            if cur.active && cur.digest != startDigest {
                sawChange = true
            }
            if cur.active {
                let quietFor = now - cur.lastChange
                if quietFor >= quietSec && (!requireChange || sawChange || elapsed >= 0.45) {
                    return [
                        "ok": true,
                        "settled": true,
                        "changed": sawChange,
                        "stream_active": true,
                        "waited_ms": round(elapsed * 10000) / 10.0,
                    ]
                }
            }
            if elapsed >= timeoutSec {
                return [
                    "ok": true,
                    "settled": false,
                    "changed": sawChange,
                    "stream_active": cur.active,
                    "waited_ms": round(elapsed * 10000) / 10.0,
                ]
            }
            usleep(30_000)
        }
    }

    // MARK: - Hardware-Accelerated ScreenCaptureKit + Warm Stream + ImageIO JPEG + Set-of-Mark Overlay

    func captureActiveWindowJPEG(force: Bool = false) -> String? {
        captureScreenJPEG(mode: "window", maxWidth: 1280, quality: 0.68, annotateSoM: false, force: force)?.base64
    }

    func captureScreenJPEG(
        mode: String = "window",
        maxWidth: Int = 1280,
        quality: Double = 0.68,
        annotateSoM: Bool = false,
        force: Bool = false
    ) -> (base64: String, data: Data, width: Int, height: Int, elapsedMs: Double, source: String, changed: Bool)? {
        let t0 = CFAbsoluteTimeGetCurrent()
        guard let ctx = captureActiveContext(onlyIfChanged: false), !ctx.sensitive else {
            return nil
        }
        let pid: pid_t? = Thread.isMainThread
            ? NSWorkspace.shared.frontmostApplication?.processIdentifier
            : DispatchQueue.main.sync { NSWorkspace.shared.frontmostApplication?.processIdentifier }

        guard let capture = captureCGImageFast(mode: mode, pid: pid, maxWidth: maxWidth) else {
            return nil
        }

        var finalImg = capture.image
        if annotateSoM && !ctx.elements.isEmpty {
            if let annotated = drawSetOfMarkOverlay(
                image: finalImg,
                sourceFrame: capture.sourceFrame,
                elements: ctx.elements
            ) {
                finalImg = annotated
            }
        }

        guard let jpegData = encodeJPEGHardware(image: finalImg, quality: quality) else {
            return nil
        }

        var hasher = Hasher()
        let strideStep = max(1, jpegData.count / 256)
        jpegData.withUnsafeBytes { buf in
            var idx = 0
            while idx < buf.count {
                hasher.combine(buf[idx])
                idx += strideStep
            }
        }
        let digest = hasher.finalize()
        let (accept, changed): (Bool, Bool) = lock.withLock {
            let isChanged = (digest != lastFrameDigest)
            if !force && !isChanged {
                return (false, false)
            }
            lastFrameDigest = digest
            return (true, isChanged)
        }
        guard accept else { return nil }

        let elapsed = (CFAbsoluteTimeGetCurrent() - t0) * 1000.0
        return (
            base64: jpegData.base64EncodedString(),
            data: jpegData,
            width: finalImg.width,
            height: finalImg.height,
            elapsedMs: round(elapsed * 10) / 10,
            source: capture.source,
            changed: changed
        )
    }

    /// Uses the <5ms GPU warm SCStream ring-buffer when available for full-display frames,
    /// falling back cleanly to SCScreenshotManager while warming the stream in the background.
    private func captureCGImageFast(
        mode: String,
        pid: pid_t?,
        maxWidth: Int
    ) -> (image: CGImage, sourceFrame: CGRect, source: String)? {
        if mode == "full" || pid == nil {
            if let warm = warmStream.latestFrame(maxAgeSeconds: 0.8) {
                return (warm.image, warm.sourceFrame, "warm_stream")
            }
            warmStream.touch()
        } else {
            // Keep warm stream primed for wait_settled
            warmStream.touch()
        }
        if let snap = captureCGImage(mode: mode, pid: pid, maxWidth: maxWidth) {
            return (snap.image, snap.sourceFrame, "screenshot")
        }
        return nil
    }

    private func getShareableContent() async throws -> SCShareableContent {
        let now = CFAbsoluteTimeGetCurrent()
        if let cached = lock.withLock({ cachedShareable }), now - cached.ts < 1.5 {
            return cached.content
        }
        let fresh = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true)
        lock.withLock { cachedShareable = (now, fresh) }
        return fresh
    }

    private func captureCGImage(mode: String, pid: pid_t?, maxWidth: Int) -> (image: CGImage, sourceFrame: CGRect)? {
        let sem = DispatchSemaphore(value: 0)
        var result: (CGImage, CGRect)?
        Task {
            defer { sem.signal() }
            do {
                let content = try await self.getShareableContent()
                if mode == "full" || pid == nil {
                    guard let display = content.displays.first else { return }
                    let filter = SCContentFilter(display: display, excludingWindows: [])
                    let cfg = SCStreamConfiguration()
                    let scale = min(1.0, Double(maxWidth) / max(1.0, Double(display.width)))
                    cfg.width = max(1, Int(Double(display.width) * scale))
                    cfg.height = max(1, Int(Double(display.height) * scale))
                    cfg.showsCursor = true
                    let img = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: cfg)
                    result = (img, display.frame)
                } else if let pid {
                    let candidateWindows = content.windows.filter {
                        $0.owningApplication?.processID == pid && $0.windowLayer == 0 && $0.frame.width > 80 && $0.frame.height > 80
                    }
                    if let win = candidateWindows.max(by: { ($0.frame.width * $0.frame.height) < ($1.frame.width * $1.frame.height) }) {
                        let filter = SCContentFilter(desktopIndependentWindow: win)
                        let cfg = SCStreamConfiguration()
                        let scale = min(1.0, Double(maxWidth) / max(1.0, Double(win.frame.width)))
                        cfg.width = max(1, Int(Double(win.frame.width) * scale))
                        cfg.height = max(1, Int(Double(win.frame.height) * scale))
                        cfg.showsCursor = false
                        let img = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: cfg)
                        result = (img, win.frame)
                    } else if let display = content.displays.first {
                        let filter = SCContentFilter(display: display, excludingWindows: [])
                        let cfg = SCStreamConfiguration()
                        let scale = min(1.0, Double(maxWidth) / max(1.0, Double(display.width)))
                        cfg.width = max(1, Int(Double(display.width) * scale))
                        cfg.height = max(1, Int(Double(display.height) * scale))
                        cfg.showsCursor = true
                        let img = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: cfg)
                        result = (img, display.frame)
                    }
                }
            } catch {
                self.invalidateShareableCache()
                result = nil
            }
        }
        _ = sem.wait(timeout: .now() + 2.5)
        return result
    }

    private func encodeJPEGHardware(image: CGImage, quality: Double) -> Data? {
        let out = NSMutableData()
        guard let dest = CGImageDestinationCreateWithData(out, UTType.jpeg.identifier as CFString, 1, nil) else {
            return nil
        }
        let opts: [CFString: Any] = [kCGImageDestinationLossyCompressionQuality: max(0.2, min(0.95, quality))]
        CGImageDestinationAddImage(dest, image, opts as CFDictionary)
        guard CGImageDestinationFinalize(dest) else { return nil }
        return out as Data
    }

    private func drawSetOfMarkOverlay(
        image: CGImage,
        sourceFrame: CGRect,
        elements: [AXElementNode]
    ) -> CGImage? {
        let w = image.width
        let h = image.height
        guard w > 0, h > 0, sourceFrame.width > 0, sourceFrame.height > 0 else { return nil }
        let colorSpace = CGColorSpaceCreateDeviceRGB()
        guard let ctx = CGContext(
            data: nil,
            width: w,
            height: h,
            bitsPerComponent: 8,
            bytesPerRow: 0,
            space: colorSpace,
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
        ) else { return nil }

        ctx.draw(image, in: CGRect(x: 0, y: 0, width: w, height: h))

        let scaleX = CGFloat(w) / sourceFrame.width
        let scaleY = CGFloat(h) / sourceFrame.height

        let nsCtx = NSGraphicsContext(cgContext: ctx, flipped: false)
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = nsCtx

        let badgeFont = NSFont.monospacedSystemFont(ofSize: 10.5, weight: .bold)
        let attrs: [NSAttributedString.Key: Any] = [
            .font: badgeFont,
            .foregroundColor: NSColor.white,
        ]
        let strokeColor = NSColor(calibratedRed: 0.95, green: 0.36, blue: 0.12, alpha: 0.92).cgColor
        let badgeBg = NSColor(calibratedRed: 0.90, green: 0.25, blue: 0.08, alpha: 0.94).cgColor

        for node in elements.prefix(80) {
            let relX = (node.frame.origin.x - sourceFrame.origin.x) * scaleX
            let relYTop = (node.frame.origin.y - sourceFrame.origin.y) * scaleY
            let bw = node.frame.width * scaleX
            let bh = node.frame.height * scaleY
            if bw < 6 || bh < 6 || relX + bw < 0 || relX > CGFloat(w) || relYTop + bh < 0 || relYTop > CGFloat(h) {
                continue
            }
            let cgY = CGFloat(h) - relYTop - bh
            let box = CGRect(x: relX, y: cgY, width: bw, height: bh)
            ctx.setStrokeColor(strokeColor)
            ctx.setLineWidth(1.25)
            ctx.stroke(box)

            let label = "@\(node.id)" as NSString
            let tSize = label.size(withAttributes: attrs)
            let pillRect = CGRect(
                x: max(1, min(CGFloat(w) - tSize.width - 6, box.minX)),
                y: max(1, min(CGFloat(h) - tSize.height - 2, box.maxY - tSize.height - 1)),
                width: tSize.width + 5,
                height: tSize.height + 1
            )
            ctx.setFillColor(badgeBg)
            ctx.fill(pillRect)
            label.draw(at: NSPoint(x: pillRect.minX + 2.5, y: pillRect.minY + 0.5), withAttributes: attrs)
        }

        NSGraphicsContext.restoreGraphicsState()
        return ctx.makeImage()
    }

    // MARK: - Full Tagged CGEvent Suite

    private func postTagged(_ ev: CGEvent?) {
        guard let ev else { return }
        ev.setIntegerValueField(.eventSourceUserData, value: kKarenSyntheticEventTag)
        ev.post(tap: .cghidEventTap)
    }

    func openApp(named name: String) -> Bool {
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/usr/bin/open")
        proc.arguments = ["-a", name]
        do {
            try proc.run()
            proc.waitUntilExit()
            invalidateShareableCache()
            return proc.terminationStatus == 0
        } catch {
            return false
        }
    }

    func moveMouse(x: Double, y: Double) {
        let pt = CGPoint(x: x, y: y)
        let move = CGEvent(mouseEventSource: nil, mouseType: .mouseMoved, mouseCursorPosition: pt, mouseButton: .left)
        postTagged(move)
    }

    func clickPoint(x: Double, y: Double, button: String = "left", clicks: Int = 1) {
        let pt = CGPoint(x: x, y: y)
        let (downType, upType, cgBtn): (CGEventType, CGEventType, CGMouseButton) = {
            switch button.lowercased() {
            case "right": return (.rightMouseDown, .rightMouseUp, .right)
            case "middle": return (.otherMouseDown, .otherMouseUp, .center)
            default: return (.leftMouseDown, .leftMouseUp, .left)
            }
        }()

        postTagged(CGEvent(mouseEventSource: nil, mouseType: .mouseMoved, mouseCursorPosition: pt, mouseButton: cgBtn))
        let count = max(1, min(3, clicks))
        for i in 1...count {
            let down = CGEvent(mouseEventSource: nil, mouseType: downType, mouseCursorPosition: pt, mouseButton: cgBtn)
            let up = CGEvent(mouseEventSource: nil, mouseType: upType, mouseCursorPosition: pt, mouseButton: cgBtn)
            down?.setIntegerValueField(.mouseEventClickState, value: Int64(i))
            up?.setIntegerValueField(.mouseEventClickState, value: Int64(i))
            postTagged(down)
            postTagged(up)
            if i < count { usleep(25_000) }
        }
    }

    func drag(x1: Double, y1: Double, x2: Double, y2: Double, steps: Int = 8) {
        let p1 = CGPoint(x: x1, y: y1)
        let p2 = CGPoint(x: x2, y: y2)
        postTagged(CGEvent(mouseEventSource: nil, mouseType: .mouseMoved, mouseCursorPosition: p1, mouseButton: .left))
        postTagged(CGEvent(mouseEventSource: nil, mouseType: .leftMouseDown, mouseCursorPosition: p1, mouseButton: .left))
        let n = max(2, min(30, steps))
        for i in 1...n {
            let t = Double(i) / Double(n)
            let pt = CGPoint(x: x1 + (x2 - x1) * t, y: y1 + (y2 - y1) * t)
            postTagged(CGEvent(mouseEventSource: nil, mouseType: .leftMouseDragged, mouseCursorPosition: pt, mouseButton: .left))
            usleep(8_000)
        }
        postTagged(CGEvent(mouseEventSource: nil, mouseType: .leftMouseUp, mouseCursorPosition: p2, mouseButton: .left))
    }

    func scroll(dy: Int32, dx: Int32 = 0, x: Double? = nil, y: Double? = nil) {
        if let x, let y {
            moveMouse(x: x, y: y)
            usleep(10_000)
        }
        if let ev = CGEvent(scrollWheelEvent2Source: nil, units: .line, wheelCount: 2, wheel1: dy, wheel2: dx, wheel3: 0) {
            postTagged(ev)
        }
    }

    /// Hybrid ultra-fast text entry:
    /// - Short single-line text (<=60 chars): chunked UTF-16 CGEvent (up to 16 units per event)
    /// - Long or multiline text: atomic clipboard paste (`Cmd+V`) with original pasteboard restore
    func typeText(_ text: String) {
        guard !text.isEmpty else { return }
        if text.count > 60 || text.contains("\n") || text.contains("\t") {
            pasteTextPreservingClipboard(text)
            return
        }
        let src = CGEventSource(stateID: .hidSystemState)
        let units = Array(text.utf16)
        var idx = 0
        while idx < units.count {
            let end = min(units.count, idx + 16)
            var slice = Array(units[idx..<end])
            let down = CGEvent(keyboardEventSource: src, virtualKey: 0, keyDown: true)
            let up = CGEvent(keyboardEventSource: src, virtualKey: 0, keyDown: false)
            down?.keyboardSetUnicodeString(stringLength: slice.count, unicodeString: &slice)
            up?.keyboardSetUnicodeString(stringLength: slice.count, unicodeString: &slice)
            postTagged(down)
            postTagged(up)
            idx = end
            if idx < units.count { usleep(6_000) }
        }
    }

    private func pasteTextPreservingClipboard(_ text: String) {
        let work: () -> Void = {
            let pb = NSPasteboard.general
            let prevString = pb.string(forType: .string)
            pb.clearContents()
            pb.setString(text, forType: .string)
            let stampedCount = pb.changeCount
            _ = self.sendShortcut("cmd+v")
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.14) {
                if let prevString, pb.changeCount == stampedCount {
                    pb.clearContents()
                    pb.setString(prevString, forType: .string)
                }
            }
        }
        if Thread.isMainThread { work() } else { DispatchQueue.main.sync(execute: work) }
    }

    func sendShortcut(_ combo: String) -> Bool {
        let parts = combo.lowercased().split(separator: "+").map { $0.trimmingCharacters(in: .whitespaces) }
        guard let keyName = parts.last, let keyCode = Self.keyCodeMap[keyName] else { return false }
        var flags: CGEventFlags = []
        for mod in parts.dropLast() {
            switch mod {
            case "cmd", "command", "meta", "super": flags.insert(.maskCommand)
            case "shift": flags.insert(.maskShift)
            case "alt", "opt", "option": flags.insert(.maskAlternate)
            case "ctrl", "control": flags.insert(.maskControl)
            case "fn": flags.insert(.maskSecondaryFn)
            default: break
            }
        }
        let src = CGEventSource(stateID: .hidSystemState)
        guard let down = CGEvent(keyboardEventSource: src, virtualKey: keyCode, keyDown: true),
              let up = CGEvent(keyboardEventSource: src, virtualKey: keyCode, keyDown: false) else {
            return false
        }
        down.flags = flags
        up.flags = flags
        postTagged(down)
        postTagged(up)
        return true
    }

    // MARK: - Skydive Atomic Compound Batch Runner

    func runBatch(
        steps: [[String: Any]],
        hud: KarenHUD?,
        abortCheck: () -> Bool
    ) -> [String: Any] {
        let t0 = CFAbsoluteTimeGetCurrent()
        var results: [[String: Any]] = []
        var aborted = false

        for (index, step) in steps.enumerated() {
            if abortCheck() {
                aborted = true
                results.append(["step": index, "ok": false, "aborted": true, "error": "Kill-switch activated"])
                break
            }
            // Per-step PrivacyShield check
            if shield.manualLocked {
                aborted = true
                results.append(["step": index, "ok": false, "shielded": true, "error": "PrivacyShield locked"])
                break
            }

            let st0 = CFAbsoluteTimeGetCurrent()
            let res = executeSingleStep(step, hud: hud)
            let sms = round((CFAbsoluteTimeGetCurrent() - st0) * 10000) / 10.0
            var enriched = res
            enriched["step"] = index
            enriched["ms"] = sms
            results.append(enriched)
            if (res["ok"] as? Bool) == false && (step["continue_on_error"] as? Bool) != true {
                break
            }
            // Brief 35ms visual beat between non-wait batch steps so cursor glide stays crisp & fast
            let actName = (step["action"] as? String ?? "").lowercased()
            if index + 1 < steps.count && actName != "wait" && actName != "sleep" && actName != "wait_settled" {
                usleep(35_000)
            }
        }

        let totalMs = round((CFAbsoluteTimeGetCurrent() - t0) * 10000) / 10.0
        return [
            "ok": !aborted && results.allSatisfy { ($0["ok"] as? Bool) == true },
            "aborted": aborted,
            "steps_run": results.count,
            "total_ms": totalMs,
            "results": results,
        ]
    }

    /// Resolves the screen coordinates of the currently focused UI input (or active window header)
    /// so the 3D Fox always runs directly beside the exact field being typed into or operated on.
    func focusedOrWindowPoint() -> CGPoint? {
        let pid: pid_t? = Thread.isMainThread
            ? NSWorkspace.shared.frontmostApplication?.processIdentifier
            : DispatchQueue.main.sync { NSWorkspace.shared.frontmostApplication?.processIdentifier }
        guard let pid else { return nil }
        let appElem = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(appElem, 0.5)

        var focusedElem: CFTypeRef?
        if AXUIElementCopyAttributeValue(appElem, kAXFocusedUIElementAttribute as CFString, &focusedElem) == .success,
           let fEl = focusedElem,
           CFGetTypeID(fEl) == AXUIElementGetTypeID(),
           let r = self.axFrame(fEl as! AXUIElement),
           r.width >= 8, r.height >= 8, r.width < 1600 {
            return CGPoint(x: min(r.maxX, r.minX + 180), y: r.midY)
        }

        var focusedWin: CFTypeRef?
        if AXUIElementCopyAttributeValue(appElem, kAXFocusedWindowAttribute as CFString, &focusedWin) == .success,
           let win = focusedWin,
           CFGetTypeID(win) == AXUIElementGetTypeID(),
           let r = self.axFrame(win as! AXUIElement),
           r.width >= 60, r.height >= 60 {
            return CGPoint(x: r.midX, y: min(r.maxY - 24, r.minY + 72))
        }
        return nil
    }

    func executeSingleStep(_ args: [String: Any], hud: KarenHUD?) -> [String: Any] {
        let action = (args["action"] as? String ?? "").lowercased()
        switch action {
        case "open_app", "focus_app":
            let name = args["app_name"] as? String ?? (args["app"] as? String ?? "")
            guard !name.isEmpty else { return ["ok": false, "error": "Missing app_name"] }
            let ok = openApp(named: name)
            usleep(120_000)
            if let pt = focusedOrWindowPoint() {
                hud?.setFoxState("acting", x: pt.x, y: pt.y, label: name, pulse: true)
            } else {
                hud?.showGhostAction(name)
            }
            return ["ok": ok, "app": name]

        case "ax_tree", "tree":
            let depth = args["depth"] as? Int ?? 12
            let limit = args["limit"] as? Int ?? 120
            guard let ctx = captureActiveContext(onlyIfChanged: false, maxDepth: depth, limit: limit) else {
                return ["ok": false, "error": "No active app"]
            }
            return [
                "ok": !ctx.sensitive,
                "sensitive": ctx.sensitive,
                "app": ctx.appName,
                "bundle_id": ctx.bundleID,
                "title": ctx.windowTitle,
                "url": ctx.url,
                "element_count": ctx.elements.count,
                "summary": ctx.axSummary,
                "elapsed_ms": round(ctx.elapsedMs * 10) / 10,
            ]

        case "act_element":
            let id = (args["id"] as? NSNumber)?.intValue ?? 0
            let op = args["op"] as? String ?? "press"
            let val = args["value"] as? String ?? (args["text"] as? String)
            if let node = cachedElement(id: id) {
                let cleanTitle = node.title.isEmpty ? "#\(id)" : String(node.title.prefix(20))
                hud?.showClickRipple(x: CGFloat(node.centerX), y: CGFloat(node.centerY), label: cleanTitle)
            }
            return actElement(id: id, op: op, value: val)

        case "click_point", "click":
            guard let pt = resolveTargetPoint(args) else {
                return ["ok": false, "error": "Missing x/y coordinates or valid cached element id"]
            }
            let button = args["button"] as? String ?? "left"
            let clicks = (args["clicks"] as? NSNumber)?.intValue ?? 1
            let lbl = !pt.label.isEmpty ? pt.label : (clicks > 1 ? "Çift tık" : "Tıkla")
            hud?.showClickRipple(x: CGFloat(pt.x), y: CGFloat(pt.y), label: lbl)
            clickPoint(x: pt.x, y: pt.y, button: button, clicks: clicks)
            return ["ok": true, "x": pt.x, "y": pt.y, "button": button, "clicks": clicks]

        case "double_click", "dclick":
            guard let pt = resolveTargetPoint(args) else {
                return ["ok": false, "error": "Missing x/y coordinates or valid cached element id"]
            }
            let lbl = !pt.label.isEmpty ? pt.label : "Çift tık"
            hud?.showClickRipple(x: CGFloat(pt.x), y: CGFloat(pt.y), label: lbl)
            clickPoint(x: pt.x, y: pt.y, button: "left", clicks: 2)
            return ["ok": true, "x": pt.x, "y": pt.y, "clicks": 2]

        case "right_click", "rclick":
            guard let pt = resolveTargetPoint(args) else {
                return ["ok": false, "error": "Missing x/y coordinates or valid cached element id"]
            }
            let lbl = !pt.label.isEmpty ? pt.label : "Sağ tık"
            hud?.showClickRipple(x: CGFloat(pt.x), y: CGFloat(pt.y), label: lbl)
            clickPoint(x: pt.x, y: pt.y, button: "right", clicks: 1)
            return ["ok": true, "x": pt.x, "y": pt.y, "button": "right"]

        case "move", "hover":
            guard let pt = resolveTargetPoint(args) else {
                return ["ok": false, "error": "Missing x/y coordinates or valid cached element id"]
            }
            hud?.moveGhostCursor(x: CGFloat(pt.x), y: CGFloat(pt.y), label: pt.label.isEmpty ? "Hedef" : pt.label, pulse: false)
            moveMouse(x: pt.x, y: pt.y)
            return ["ok": true, "x": pt.x, "y": pt.y]

        case "drag":
            let x1 = args["x1"] as? Double ?? 0
            let y1 = args["y1"] as? Double ?? 0
            let x2 = args["x2"] as? Double ?? 0
            let y2 = args["y2"] as? Double ?? 0
            let steps = args["steps"] as? Int ?? 8
            hud?.moveGhostCursor(x: CGFloat(x1), y: CGFloat(y1), label: "Sürükle", pulse: true)
            drag(x1: x1, y1: y1, x2: x2, y2: y2, steps: steps)
            hud?.moveGhostCursor(x: CGFloat(x2), y: CGFloat(y2), label: "Bırak", pulse: false)
            return ["ok": true, "from": [x1, y1], "to": [x2, y2]]

        case "scroll":
            let dy = Int32(args["dy"] as? Int ?? -5)
            let dx = Int32(args["dx"] as? Int ?? 0)
            let x = args["x"] as? Double
            let y = args["y"] as? Double
            let dir = dy < 0 ? "Kaydır ↓" : "Kaydır ↑"
            if let x, let y {
                hud?.moveGhostCursor(x: CGFloat(x), y: CGFloat(y), label: dir, pulse: false)
            } else {
                hud?.showGhostAction(dir)
            }
            scroll(dy: dy, dx: dx, x: x, y: y)
            return ["ok": true, "dy": Int(dy), "dx": Int(dx)]

        case "type_text", "type":
            let text = args["text"] as? String ?? ""
            let preview = String(text.prefix(24))
            if let pt = focusedOrWindowPoint() {
                hud?.setFoxState("typing", x: pt.x, y: pt.y, label: preview)
            } else {
                hud?.setFoxState("typing", label: preview)
            }
            typeText(text)
            return ["ok": true, "chars": text.count]

        case "shortcut", "key":
            let combo = args["shortcut"] as? String ?? (args["combo"] as? String ?? (args["text"] as? String ?? ""))
            let pretty = combo
                .replacingOccurrences(of: "cmd+", with: "⌘")
                .replacingOccurrences(of: "shift+", with: "⇧")
                .replacingOccurrences(of: "alt+", with: "⌥")
                .replacingOccurrences(of: "opt+", with: "⌥")
                .replacingOccurrences(of: "ctrl+", with: "⌃")
                .uppercased()
            if let pt = focusedOrWindowPoint() {
                hud?.setFoxState("typing", x: pt.x, y: pt.y, label: pretty, pulse: true)
            } else {
                hud?.setFoxState("typing", label: pretty)
            }
            let ok = sendShortcut(combo)
            return ["ok": ok, "shortcut": combo]

        case "wait", "sleep":
            let ms = max(0, min(10_000, args["ms"] as? Int ?? 100))
            usleep(useconds_t(ms) * 1000)
            return ["ok": true, "waited_ms": ms]

        case "wait_settled":
            let timeoutMs = args["timeout_ms"] as? Int ?? 2500
            let quietMs = args["quiet_ms"] as? Int ?? 160
            let reqChange = args["require_change"] as? Bool ?? false
            return waitSettled(timeoutMs: timeoutMs, quietMs: quietMs, requireChange: reqChange)

        case "ocr":
            let mode = args["mode"] as? String ?? "window"
            let accurate = args["accurate"] as? Bool ?? false
            guard let res = recognizeTextOCR(mode: mode, accurate: accurate) else {
                return ["ok": false, "error": "OCR failed or PrivacyShield blocked window"]
            }
            return [
                "ok": true,
                "count": res.nodes.count,
                "source": res.source,
                "elapsed_ms": res.elapsedMs,
                "summary": res.nodes.map(\.compactLine).joined(separator: "\n"),
            ]

        case "highlight":
            let x = CGFloat(args["x"] as? Double ?? 200)
            let y = CGFloat(args["y"] as? Double ?? 200)
            let w = CGFloat(args["width"] as? Double ?? 120)
            let h = CGFloat(args["height"] as? Double ?? 40)
            let label = args["label"] as? String ?? "Target"
            let duration = args["duration"] as? Double ?? 2.0
            hud?.highlight(x: x, y: y, width: w, height: h, label: label, duration: duration)
            return ["ok": true]

        default:
            return ["ok": false, "error": "Unsupported action: \(action)"]
        }
    }

    /// Resolves target coordinates from either explicit `(x, y)` or a cached `[id]` element node,
    /// preventing accidental `(0, 0)` top-left clicks when Gemini calls `double_click(id=2)`.
    private func resolveTargetPoint(_ args: [String: Any]) -> (x: Double, y: Double, label: String)? {
        if let xNum = args["x"] as? NSNumber, let yNum = args["y"] as? NSNumber {
            let xv = xNum.doubleValue
            let yv = yNum.doubleValue
            if xv > 0 || yv > 0 {
                return (xv, yv, "")
            }
        }
        if let idNum = args["id"] as? NSNumber, let node = cachedElement(id: idNum.intValue) {
            return (Double(node.centerX), Double(node.centerY), String(node.title.prefix(20)))
        }
        return nil
    }

    // MARK: - Full macOS Virtual KeyCode Map

    private static let keyCodeMap: [String: CGKeyCode] = [
        "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9,
        "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17,
        "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25,
        "7": 26, "-": 27, "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33,
        "i": 34, "p": 35, "enter": 36, "return": 36, "l": 37, "j": 38, "'": 39,
        "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46, ".": 47,
        "tab": 48, "space": 49, "`": 50, "backspace": 51, "delete": 51,
        "esc": 53, "escape": 53,
        "f5": 96, "f6": 97, "f7": 98, "f3": 99, "f8": 100, "f9": 101, "f11": 103,
        "f10": 109, "f12": 111, "home": 115, "pageup": 116, "forwarddelete": 117,
        "f4": 118, "end": 119, "f2": 120, "pagedown": 121, "f1": 122,
        "left": 123, "right": 124, "down": 125, "up": 126
    ]

    // MARK: - AX Helpers

    private func axString(_ el: AXUIElement, _ attr: CFString) -> String? {
        var val: CFTypeRef?
        guard AXUIElementCopyAttributeValue(el, attr, &val) == .success else { return nil }
        if let s = val as? String { return s }
        if let u = val as? URL { return u.absoluteString }
        return nil
    }

    private func axBool(_ el: AXUIElement, _ attr: CFString, default def: Bool) -> Bool {
        var val: CFTypeRef?
        guard AXUIElementCopyAttributeValue(el, attr, &val) == .success else { return def }
        return (val as? Bool) ?? def
    }

    private func axFrame(_ el: AXUIElement) -> CGRect? {
        var posRef: CFTypeRef?
        var sizeRef: CFTypeRef?
        guard AXUIElementCopyAttributeValue(el, kAXPositionAttribute as CFString, &posRef) == .success,
              AXUIElementCopyAttributeValue(el, kAXSizeAttribute as CFString, &sizeRef) == .success,
              let pVal = posRef, CFGetTypeID(pVal) == AXValueGetTypeID(),
              let sVal = sizeRef, CFGetTypeID(sVal) == AXValueGetTypeID() else {
            return nil
        }
        var pt = CGPoint.zero
        var sz = CGSize.zero
        guard AXValueGetValue(pVal as! AXValue, .cgPoint, &pt),
              AXValueGetValue(sVal as! AXValue, .cgSize, &sz) else {
            return nil
        }
        return CGRect(origin: pt, size: sz)
    }

    private func collectAX(
        _ el: AXUIElement,
        depth: Int,
        maxDepth: Int,
        limit: Int,
        visibleBounds: CGRect?,
        visited: inout Int,
        maxVisits: Int,
        into out: inout [AXElementNode],
        detectedURL: inout String
    ) {
        if depth > maxDepth || out.count >= limit || visited >= maxVisits { return }
        visited += 1

        let role = axString(el, kAXRoleAttribute as CFString) ?? ""
        if role == "AXSecureTextField" { return }

        if detectedURL.isEmpty && (role == "AXWebArea" || role == "AXTextField" || role == "AXComboBox") {
            if let u = axString(el, "AXURL" as CFString), !u.isEmpty {
                detectedURL = u
            } else if (role == "AXTextField" || role == "AXComboBox"),
                      let val = axString(el, kAXValueAttribute as CFString),
                      (val.hasPrefix("http://") || val.hasPrefix("https://")) {
                detectedURL = val
            }
        }

        let isInteractive = Self.interactiveRoles.contains(role)
        let title = (axString(el, kAXTitleAttribute as CFString)
            ?? axString(el, kAXDescriptionAttribute as CFString)
            ?? axString(el, kAXPlaceholderValueAttribute as CFString)
            ?? axString(el, kAXHelpAttribute as CFString)
            ?? "").trimmingCharacters(in: .whitespacesAndNewlines)

        let rawVal = (role == "AXTextField" || role == "AXTextArea" || role == "AXSearchField" || role == "AXComboBox")
            ? (axString(el, kAXValueAttribute as CFString) ?? "")
            : ""
        let valPreview = String(rawVal.trimmingCharacters(in: .whitespacesAndNewlines).prefix(48))

        let includeStatic = (role == "AXStaticText" && !title.isEmpty && title.count <= 80 && depth <= 7)
        if (isInteractive || includeStatic), let r = axFrame(el), r.width >= 6, r.height >= 6 {
            // Skip scrolled-offscreen items (e.g. 60 offscreen Zen vertical tabs at y=-557 or y=2300)
            let isOnScreen = visibleBounds?.contains(CGPoint(x: r.midX, y: r.midY)) ?? true
            let label = !title.isEmpty ? title : (!valPreview.isEmpty ? valPreview : role)
            if isOnScreen && (isInteractive || !title.isEmpty) {
                let enabled = axBool(el, kAXEnabledAttribute as CFString, default: true)
                out.append(AXElementNode(
                    id: out.count + 1,
                    role: role,
                    title: String(label.prefix(80)),
                    valuePreview: valPreview,
                    frame: r,
                    enabled: enabled,
                    element: el
                ))
            }
        }

        if !Self.passthroughRoles.contains(role) && !isInteractive && depth > 3 {
            return
        }

        var childrenRef: CFTypeRef?
        let attr: CFString = (role == "AXTable" || role == "AXOutline")
            ? (kAXVisibleRowsAttribute as CFString)
            : (kAXChildrenAttribute as CFString)

        if AXUIElementCopyAttributeValue(el, attr, &childrenRef) == .success,
           let children = childrenRef as? [AXUIElement] {
            for child in children {
                if out.count >= limit || visited >= maxVisits { break }
                collectAX(
                    child,
                    depth: depth + 1,
                    maxDepth: maxDepth,
                    limit: limit,
                    visibleBounds: visibleBounds,
                    visited: &visited,
                    maxVisits: maxVisits,
                    into: &out,
                    detectedURL: &detectedURL
                )
            }
        }
    }
}
