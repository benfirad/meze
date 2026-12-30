import AppKit
import Foundation
import WebKit

/// Minimal, crisp Retina Fox silhouette icon for KAREN in the macOS menu bar.
enum KarenBrandMark {
    enum MenuState {
        case standby
        case wakeWord
        case live
        case shielded
    }

    static func menuBarImage(state: MenuState) -> NSImage {
        let size = NSSize(width: 18, height: 18)
        let img = NSImage(size: size, flipped: false) { _ in
            guard let ctx = NSGraphicsContext.current?.cgContext else { return false }
            let fillColor: NSColor
            switch state {
            case .standby, .wakeWord:
                fillColor = .labelColor
            case .live:
                fillColor = NSColor(calibratedRed: 0.91, green: 0.42, blue: 0.17, alpha: 1.0)
            case .shielded:
                fillColor = NSColor(calibratedRed: 0.96, green: 0.62, blue: 0.04, alpha: 1.0)
            }

            func pt(_ x: CGFloat, _ y: CGFloat) -> CGPoint {
                let s: CGFloat = 18.0 / 64.0
                return CGPoint(x: x * s, y: 18.0 - y * s)
            }

            // Fox silhouette (ears + head)
            ctx.setFillColor(fillColor.cgColor)
            ctx.beginPath()
            ctx.move(to: pt(10, 12))
            ctx.addLine(to: pt(25, 24))
            ctx.addLine(to: pt(39, 24))
            ctx.addLine(to: pt(54, 12))
            ctx.addLine(to: pt(50, 34))
            ctx.addLine(to: pt(32, 54))
            ctx.addLine(to: pt(14, 34))
            ctx.closePath()
            ctx.fillPath()

            // Cut out eyes for clarity at 18px
            ctx.saveGState()
            ctx.setBlendMode(.clear)
            for (ex, ey) in [(24.5, 34.0), (39.5, 34.0)] {
                let p = pt(CGFloat(ex), CGFloat(ey))
                ctx.addArc(center: p, radius: 1.35, startAngle: 0, endAngle: .pi * 2, clockwise: false)
                ctx.fillPath()
            }
            ctx.restoreGState()
            return true
        }
        img.isTemplate = (state == .standby || state == .wakeWord)
        return img
    }
}

/// Static 24x24 geometric Fox badge for the basic floating status bar.
final class KarenFoxBadgeView: NSView {
    var accentColor: NSColor = NSColor(calibratedRed: 0.91, green: 0.42, blue: 0.17, alpha: 1.0) {
        didSet { needsDisplay = true }
    }

    override func draw(_ dirtyRect: NSRect) {
        super.draw(dirtyRect)
        guard let ctx = NSGraphicsContext.current?.cgContext else { return }
        let s = min(bounds.width, bounds.height) / 64.0
        func pt(_ x: CGFloat, _ y: CGFloat) -> CGPoint {
            CGPoint(x: x * s, y: bounds.height - y * s)
        }
        func fillPoly(_ pts: [(CGFloat, CGFloat)], color: CGColor) {
            ctx.setFillColor(color)
            ctx.beginPath()
            for (idx, p) in pts.enumerated() {
                if idx == 0 { ctx.move(to: pt(p.0, p.1)) } else { ctx.addLine(to: pt(p.0, p.1)) }
            }
            ctx.closePath()
            ctx.fillPath()
        }

        let fox = accentColor.cgColor
        let cream = NSColor(calibratedRed: 0.97, green: 0.91, blue: 0.83, alpha: 1.0).cgColor
        let dark = NSColor(calibratedRed: 0.10, green: 0.09, blue: 0.08, alpha: 1.0).cgColor

        fillPoly([(10, 12), (25, 24), (14, 34)], color: fox)
        fillPoly([(54, 12), (39, 24), (50, 34)], color: fox)
        fillPoly([(14, 34), (25, 24), (39, 24), (50, 34), (32, 54)], color: fox)
        fillPoly([(14, 34), (25, 38), (32, 54)], color: cream)
        fillPoly([(50, 34), (39, 38), (32, 54)], color: cream)

        ctx.setFillColor(dark)
        for (ex, ey) in [(24.5, 34.0), (39.5, 34.0)] {
            ctx.addArc(center: pt(CGFloat(ex), CGFloat(ey)), radius: 2.3 * s, startAngle: 0, endAngle: .pi * 2, clockwise: false)
            ctx.fillPath()
        }
        fillPoly([(28.5, 47), (35.5, 47), (32, 52.5)], color: dark)
    }
}

/// Simple solid border box for on-screen element highlighting (zero sci-fi reticle clutter).
final class BasicHighlightBoxView: NSView {
    var borderColor: NSColor = NSColor(calibratedRed: 0.91, green: 0.42, blue: 0.17, alpha: 1.0)

    override func draw(_ dirtyRect: NSRect) {
        super.draw(dirtyRect)
        guard let ctx = NSGraphicsContext.current?.cgContext else { return }
        let r = bounds.insetBy(dx: 1.5, dy: 1.5)
        ctx.setFillColor(borderColor.withAlphaComponent(0.08).cgColor)
        ctx.fill(r)
        ctx.setStrokeColor(borderColor.cgColor)
        ctx.setLineWidth(2.0)
        ctx.stroke(r)
    }
}

/// Skydive-style animated virtual cursor with live action pill badge and click ripple (0% idle CPU).
final class SkydiveGhostCursorView: NSView {
    private var badgeText: String = ""
    private var accentColor: NSColor = NSColor(calibratedRed: 0.91, green: 0.42, blue: 0.17, alpha: 1.0)
    private var rippleProgress: CGFloat = 0
    private var rippleTimer: Timer?

    func update(badge: String, color: NSColor? = nil, pulse: Bool = false) {
        self.badgeText = badge
        if let color { self.accentColor = color }
        if pulse {
            startRipple()
        }
        needsDisplay = true
    }

    private func startRipple() {
        rippleTimer?.invalidate()
        rippleProgress = 0.05
        rippleTimer = Timer.scheduledTimer(withTimeInterval: 1.0 / 60.0, repeats: true) { [weak self] t in
            guard let self else { t.invalidate(); return }
            self.rippleProgress += 0.075
            if self.rippleProgress >= 1.0 {
                self.rippleProgress = 0
                t.invalidate()
                self.rippleTimer = nil
            }
            self.needsDisplay = true
        }
    }

    override func draw(_ dirtyRect: NSRect) {
        super.draw(dirtyRect)
        guard let ctx = NSGraphicsContext.current?.cgContext else { return }

        // Cursor tip is placed at (24, bounds.height - 24) so ripple ring has room on all sides
        let tip = CGPoint(x: 24, y: bounds.height - 24)

        // 1. Click ripple ring
        if rippleProgress > 0 && rippleProgress < 1.0 {
            let radius = 6.0 + rippleProgress * 18.0
            let alpha = (1.0 - rippleProgress) * 0.85
            ctx.saveGState()
            ctx.setStrokeColor(accentColor.withAlphaComponent(alpha).cgColor)
            ctx.setLineWidth(2.4 * (1.0 - rippleProgress * 0.5))
            ctx.addArc(center: tip, radius: radius, startAngle: 0, endAngle: .pi * 2, clockwise: false)
            ctx.strokePath()
            ctx.restoreGState()
        }

        // 2. Crisp Skydive arrow cursor with shadow + white outline + KAREN orange fill
        ctx.saveGState()
        ctx.setShadow(offset: CGSize(width: 0, height: -2), blur: 5, color: NSColor.black.withAlphaComponent(0.45).cgColor)
        let path = CGMutablePath()
        path.move(to: tip)
        path.addLine(to: CGPoint(x: tip.x, y: tip.y - 21))
        path.addLine(to: CGPoint(x: tip.x + 5.5, y: tip.y - 16))
        path.addLine(to: CGPoint(x: tip.x + 9.5, y: tip.y - 24))
        path.addLine(to: CGPoint(x: tip.x + 12.8, y: tip.y - 22.5))
        path.addLine(to: CGPoint(x: tip.x + 8.8, y: tip.y - 14.5))
        path.addLine(to: CGPoint(x: tip.x + 15.5, y: tip.y - 14.5))
        path.closeSubpath()

        ctx.addPath(path)
        ctx.setFillColor(accentColor.cgColor)
        ctx.fillPath()

        ctx.addPath(path)
        ctx.setStrokeColor(NSColor.white.cgColor)
        ctx.setLineWidth(1.6)
        ctx.setLineJoin(.round)
        ctx.strokePath()
        ctx.restoreGState()

        // 3. Live action pill badge next to the cursor
        if !badgeText.isEmpty {
            let font = NSFont.systemFont(ofSize: 11.5, weight: .semibold)
            let attrs: [NSAttributedString.Key: Any] = [
                .font: font,
                .foregroundColor: NSColor.white,
            ]
            let nsStr = badgeText as NSString
            let textSize = nsStr.size(withAttributes: attrs)
            let padX: CGFloat = 9
            let pillH: CGFloat = 22
            let pillW = min(bounds.width - tip.x - 22, textSize.width + padX * 2)
            let pillRect = CGRect(x: tip.x + 16, y: tip.y - 30, width: pillW, height: pillH)

            let pillPath = CGPath(roundedRect: pillRect, cornerWidth: 11, cornerHeight: 11, transform: nil)
            ctx.saveGState()
            ctx.setShadow(offset: CGSize(width: 0, height: -2), blur: 6, color: NSColor.black.withAlphaComponent(0.35).cgColor)
            ctx.addPath(pillPath)
            ctx.setFillColor(NSColor(calibratedRed: 0.09, green: 0.09, blue: 0.10, alpha: 0.92).cgColor)
            ctx.fillPath()
            ctx.addPath(pillPath)
            ctx.setStrokeColor(accentColor.withAlphaComponent(0.9).cgColor)
            ctx.setLineWidth(1.2)
            ctx.strokePath()
            ctx.restoreGState()

            let drawRect = CGRect(
                x: pillRect.minX + padX,
                y: pillRect.minY + (pillH - textSize.height) / 2 - 0.5,
                width: pillW - padX * 2,
                height: textSize.height
            )
            nsStr.draw(in: drawRect, withAttributes: attrs)
        }
    }
}

/// Transparent click-through full-screen WKWebView hosting the Three.js 3D "Fox Drop" overlay.
final class FoxDropWebOverlay: NSObject, WKNavigationDelegate {
    private var window: NSWindow?
    private var webView: WKWebView?
    private var isLoaded = false
    private var hideWork: DispatchWorkItem?

    func setup() {
        DispatchQueue.main.async { [weak self] in
            guard let self, let primary = NSScreen.screens.first ?? NSScreen.main else { return }
            guard let htmlURL = Bundle.main.url(forResource: "fox_drop", withExtension: "html") else {
                return
            }

            let win = NSWindow(
                contentRect: primary.frame,
                styleMask: [.borderless],
                backing: .buffered,
                defer: false
            )
            win.isOpaque = false
            win.backgroundColor = .clear
            win.hasShadow = false
            win.level = .screenSaver
            win.ignoresMouseEvents = true
            win.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]

            let cfg = WKWebViewConfiguration()
            cfg.preferences.setValue(true, forKey: "allowFileAccessFromFileURLs")
            let wv = WKWebView(frame: NSRect(origin: .zero, size: primary.frame.size), configuration: cfg)
            wv.navigationDelegate = self
            wv.setValue(false, forKey: "drawsBackground")
            wv.autoresizingMask = [.width, .height]

            win.contentView = wv
            win.orderOut(nil)

            self.window = win
            self.webView = wv
            wv.loadFileURL(htmlURL, allowingReadAccessTo: htmlURL.deletingLastPathComponent())
        }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        isLoaded = true
        if let glbURL = Bundle.main.url(forResource: "Fox", withExtension: "glb"),
           let glbData = try? Data(contentsOf: glbURL) {
            let b64 = glbData.base64EncodedString()
            webView.evaluateJavaScript("window.bootFoxGLB && window.bootFoxGLB(\"\(b64)\");", completionHandler: nil)
        }
    }

    var ready: Bool { isLoaded && webView != nil && window != nil }

    func setState(_ state: String, x: CGFloat? = nil, y: CGFloat? = nil, label: String = "", pulse: Bool = false) -> Bool {
        guard ready, let wv = webView, let win = window else { return false }
        if state == "idle" {
            hide()
            return true
        }
        if let primary = NSScreen.screens.first ?? NSScreen.main, win.frame != primary.frame {
            win.setFrame(primary.frame, display: false)
        }
        win.orderFrontRegardless()
        let encodedLabel: String = {
            if let data = try? JSONSerialization.data(withJSONObject: [label]),
               let arr = String(data: data, encoding: .utf8),
               arr.count >= 2 {
                return String(arr.dropFirst().dropLast())
            }
            return "\"\""
        }()
        let xJS = x.map { "\(Double($0))" } ?? "null"
        let yJS = y.map { "\(Double($0))" } ?? "null"
        let js = "window.foxState && window.foxState(\"\(state)\", \(xJS), \(yJS), \(encodedLabel), \(pulse ? "true" : "false"));"
        wv.evaluateJavaScript(js, completionHandler: nil)

        hideWork?.cancel()
        // Let fox_drop.html own its smooth off-screen exit sprint (2.6s + run-off) instead of hard-cutting NSWindow at 3.4s!
        let sticky = (state == "listening" || state == "speaking" || state == "thinking" || state == "shield")
        if !sticky {
            let work = DispatchWorkItem { [weak self] in
                self?.window?.orderOut(nil)
            }
            hideWork = work
            DispatchQueue.main.asyncAfter(deadline: .now() + 4.4, execute: work)
        }
        return true
    }

    func updateAudioLevel(_ level: Float) {
        guard ready, let wv = webView else { return }
        wv.evaluateJavaScript("window.foxLevel && window.foxLevel(\(Double(level)));", completionHandler: nil)
    }

    func move(x: CGFloat, y: CGFloat, label: String, pulse: Bool) -> Bool {
        setState("acting", x: x, y: y, label: label, pulse: pulse)
    }

    func hide() {
        hideWork?.cancel()
        webView?.evaluateJavaScript("window.foxHide && window.foxHide();", completionHandler: nil)
        let work = DispatchWorkItem { [weak self] in
            self?.window?.orderOut(nil)
        }
        hideWork = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.65, execute: work)
    }
}

/// Basic, zero-animation floating status bar + Three.js 3D Fox Drop virtual cursor for KAREN Fox (0% idle CPU).
final class KarenHUD {
    private var barWindow: NSWindow?
    private var containerView: NSView?
    private var foxView: KarenFoxBadgeView?
    private var primaryLabel: NSTextField?
    private var secondaryLabel: NSTextField?
    private var highlightWindow: NSWindow?
    private var cursorWindow: NSWindow?
    private var cursorView: SkydiveGhostCursorView?
    private var cursorHideWork: DispatchWorkItem?
    private var lastGhostPoint: CGPoint = CGPoint(x: 640, y: 400)
    private let foxDrop3D = FoxDropWebOverlay()

    func setup() {
        DispatchQueue.main.async {
            guard let screen = NSScreen.main else { return }
            let width: CGFloat = 390
            let height: CGFloat = 48
            let frame = NSRect(
                x: (screen.frame.width - width) / 2,
                y: screen.visibleFrame.maxY - height - 12,
                width: width,
                height: height
            )
            let win = NSWindow(contentRect: frame, styleMask: [.borderless], backing: .buffered, defer: false)
            win.isOpaque = false
            win.backgroundColor = .clear
            win.level = .floating
            win.ignoresMouseEvents = true
            win.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]

            let container = NSVisualEffectView(frame: NSRect(x: 0, y: 0, width: width, height: height))
            container.material = .popover
            container.blendingMode = .behindWindow
            container.state = .active
            container.wantsLayer = true
            container.layer?.cornerRadius = 10
            container.layer?.borderWidth = 0

            let fox = KarenFoxBadgeView(frame: NSRect(x: 11, y: (height - 22) / 2, width: 22, height: 22))
            container.addSubview(fox)

            let primary = NSTextField(labelWithString: "MEZE · Hazır")
            primary.frame = NSRect(x: 40, y: 24, width: width - 52, height: 17)
            primary.font = NSFont.systemFont(ofSize: 12.5, weight: .semibold)
            primary.textColor = .labelColor
            primary.lineBreakMode = .byTruncatingTail
            container.addSubview(primary)

            let secondary = NSTextField(labelWithString: "Gizlilik: Otomatik · Esc×2 durdur")
            secondary.frame = NSRect(x: 40, y: 7, width: width - 52, height: 15)
            secondary.font = NSFont.systemFont(ofSize: 11.0, weight: .regular)
            secondary.textColor = .secondaryLabelColor
            secondary.lineBreakMode = .byTruncatingTail
            container.addSubview(secondary)

            win.contentView = container
            win.orderOut(nil)

            self.barWindow = win
            self.containerView = container
            self.foxView = fox
            self.primaryLabel = primary
            self.secondaryLabel = secondary
            self.foxDrop3D.setup()
        }
    }

    func show(status: String, subtitle: String? = nil, color: NSColor = NSColor(calibratedRed: 0.91, green: 0.42, blue: 0.17, alpha: 1.0)) {
        DispatchQueue.main.async {
            self.primaryLabel?.stringValue = status
            if let subtitle {
                self.secondaryLabel?.stringValue = subtitle
            }
            self.foxView?.accentColor = color
            self.containerView?.layer?.borderColor = color.withAlphaComponent(0.55).cgColor
            // Avoid duplicate HUDs: when the 3D MEZE Fox overlay is active, keep the legacy 2D bar hidden
            if self.foxDrop3D.ready {
                self.barWindow?.orderOut(nil)
            } else {
                self.barWindow?.orderFrontRegardless()
            }
        }
    }

    func updateSubtitle(_ subtitle: String) {
        DispatchQueue.main.async {
            self.secondaryLabel?.stringValue = subtitle
        }
    }

    private var lastLevelSent: Float = -1
    private var lastLevelTs: TimeInterval = 0

    func updateLevel(_ level: Float) {
        let now = CFAbsoluteTimeGetCurrent()
        if now - lastLevelTs < 0.125 && abs(level - lastLevelSent) < 0.08 { return }
        lastLevelTs = now
        lastLevelSent = level
        DispatchQueue.main.async {
            self.foxDrop3D.updateAudioLevel(level)
        }
    }

    /// Sets the 3D MEZE Fox visual state (listening, thinking, acting, typing, shield, alert, idle)
    /// with state-appropriate posture, accessories, and smart screen positioning.
    func setFoxState(_ state: String, x: CGFloat? = nil, y: CGFloat? = nil, label: String = "", pulse: Bool = false) {
        DispatchQueue.main.async { [weak self] in
            guard let self else { return }
            if let x, let y {
                self.lastGhostPoint = CGPoint(x: x, y: y)
            }
            if self.foxDrop3D.setState(state, x: x, y: y, label: label, pulse: pulse) {
                self.cursorWindow?.orderOut(nil)
                return
            }
            if state == "idle" {
                self.cursorWindow?.orderOut(nil)
            } else if let x, let y {
                self.moveGhostCursor(x: x, y: y, label: label, pulse: pulse)
            } else {
                self.showGhostAction(label, pulse: pulse)
            }
        }
    }

    func hide() {
        DispatchQueue.main.async {
            self.barWindow?.orderOut(nil)
            self.highlightWindow?.orderOut(nil)
            self.cursorWindow?.orderOut(nil)
            self.foxDrop3D.hide()
        }
    }

    func highlight(x: CGFloat, y: CGFloat, width: CGFloat, height: CGFloat, label: String, duration: TimeInterval = 3.5) {
        DispatchQueue.main.async { [weak self] in
            guard let self, let primary = NSScreen.screens.first ?? NSScreen.main else { return }
            let w = max(48, width)
            let h = max(32, height)
            // CGEvent / AX coordinates use primary display's top-left origin across all monitors.
            let cocoaY = primary.frame.height - y - h
            let rect = NSRect(x: x, y: cocoaY, width: w, height: h)

            let win = NSWindow(contentRect: rect, styleMask: [.borderless], backing: .buffered, defer: false)
            win.isOpaque = false
            win.backgroundColor = .clear
            win.level = .screenSaver
            win.ignoresMouseEvents = true
            win.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]

            let box = BasicHighlightBoxView(frame: NSRect(origin: .zero, size: rect.size))
            if !label.isEmpty {
                let tag = NSTextField(labelWithString: " \(label) ")
                tag.font = NSFont.systemFont(ofSize: 11, weight: .semibold)
                tag.textColor = .black
                tag.backgroundColor = NSColor(calibratedRed: 0.91, green: 0.42, blue: 0.17, alpha: 1.0)
                tag.drawsBackground = true
                tag.sizeToFit()
                tag.frame.origin = NSPoint(x: 4, y: rect.height - tag.frame.height - 4)
                box.addSubview(tag)
            }

            win.contentView = box
            win.orderFrontRegardless()
            self.highlightWindow?.orderOut(nil)
            self.highlightWindow = win

            DispatchQueue.main.asyncAfter(deadline: .now() + duration) { [weak self] in
                if self?.highlightWindow === win {
                    win.orderOut(nil)
                    self?.highlightWindow = nil
                }
            }
        }
    }

    /// Smoothly glides the Skydive virtual cursor to screen coordinates (top-left origin),
    /// shows what action is happening in a crisp live badge, pulses on click, and auto-hides after 2.4s.
    func moveGhostCursor(x: CGFloat, y: CGFloat, label: String, pulse: Bool = false) {
        DispatchQueue.main.async { [weak self] in
            guard let self, let primary = NSScreen.screens.first ?? NSScreen.main else { return }
            self.lastGhostPoint = CGPoint(x: x, y: y)

            // Prefer the Three.js 3D Fox Drop overlay when ready; seamlessly fall back to 2D vector cursor
            if self.foxDrop3D.move(x: x, y: y, label: label, pulse: pulse) {
                self.cursorWindow?.orderOut(nil)
                return
            }

            let winW: CGFloat = 290
            let winH: CGFloat = 68
            // Align cursor tip (24, winH - 24) precisely onto screen point (x, y)
            let cocoaTipY = primary.frame.height - y
            let originX = x - 24
            let originY = cocoaTipY - (winH - 24)
            let targetFrame = NSRect(x: originX, y: originY, width: winW, height: winH)

            if self.cursorWindow == nil {
                let win = NSWindow(contentRect: targetFrame, styleMask: [.borderless], backing: .buffered, defer: false)
                win.isOpaque = false
                win.backgroundColor = .clear
                win.level = .screenSaver
                win.ignoresMouseEvents = true
                win.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
                let view = SkydiveGhostCursorView(frame: NSRect(origin: .zero, size: targetFrame.size))
                win.contentView = view
                self.cursorWindow = win
                self.cursorView = view
            }

            guard let win = self.cursorWindow, let view = self.cursorView else { return }
            view.update(badge: label, pulse: pulse)
            win.alphaValue = 1.0
            let wasVisible = win.isVisible
            win.orderFrontRegardless()

            if wasVisible {
                NSAnimationContext.runAnimationGroup { ctx in
                    ctx.duration = 0.14
                    ctx.timingFunction = CAMediaTimingFunction(name: .easeOut)
                    win.animator().setFrame(targetFrame, display: true)
                }
            } else {
                win.setFrame(targetFrame, display: true)
            }

            self.cursorHideWork?.cancel()
            let hideItem = DispatchWorkItem { [weak self] in
                guard let self, let w = self.cursorWindow else { return }
                NSAnimationContext.runAnimationGroup({ ctx in
                    ctx.duration = 0.25
                    w.animator().alphaValue = 0.0
                }, completionHandler: {
                    if w.alphaValue <= 0.02 {
                        w.orderOut(nil)
                    }
                })
            }
            self.cursorHideWork = hideItem
            DispatchQueue.main.asyncAfter(deadline: .now() + 2.4, execute: hideItem)
        }
    }

    /// Updates the virtual cursor badge at its current/mouse location (for keyboard/app/wait actions).
    func showGhostAction(_ label: String, pulse: Bool = false) {
        DispatchQueue.main.async { [weak self] in
            guard let self, let primary = NSScreen.screens.first ?? NSScreen.main else { return }
            let pt: CGPoint
            if self.cursorWindow?.isVisible == true {
                pt = self.lastGhostPoint
            } else {
                let m = NSEvent.mouseLocation
                pt = CGPoint(x: m.x, y: primary.frame.height - m.y)
            }
            self.moveGhostCursor(x: pt.x, y: pt.y, label: label, pulse: pulse)
        }
    }

    /// Brief Skydive-style visual click indicator (0% idle CPU, auto-dismisses in 0.55s).
    func showClickRipple(x: CGFloat, y: CGFloat, label: String = "") {
        moveGhostCursor(x: x, y: y, label: label.isEmpty ? "Click" : label, pulse: true)
    }
}
