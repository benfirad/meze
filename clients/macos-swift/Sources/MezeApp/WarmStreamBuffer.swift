import CoreGraphics
import CoreImage
import CoreMedia
import CoreVideo
import Foundation
import ScreenCaptureKit

/// On-demand warm ScreenCaptureKit ring-buffer (`<5ms` frame reads, 0% idle CPU).
/// Keeps a lightweight GPU-backed 8 FPS stream alive while Skydive is actively perceiving,
/// tracks perceptual frame digests for `wait_settled`, and auto-stops after `idleTimeout` seconds.
final class WarmStreamBuffer: NSObject, SCStreamOutput, SCStreamDelegate {
    private let sampleQueue = DispatchQueue(label: "dev.hermes.karen.sck.samples", qos: .userInteractive)
    private let ciContext = CIContext(options: [.useSoftwareRenderer: false])
    private let lock = NSLock()

    private var stream: SCStream?
    private var isStarting = false
    private var currentDisplayFrame: CGRect = .zero
    private var latestImage: CGImage?
    private var latestDigest: Int = 0
    private var latestFrameTime: TimeInterval = 0
    private var lastChangeTime: TimeInterval = 0
    private var lastAccessTime: TimeInterval = 0
    private var idleTimer: DispatchSourceTimer?

    private let idleTimeout: TimeInterval = 12.0

    func touch() {
        let now = CFAbsoluteTimeGetCurrent()
        var needStart = false
        lock.withLock {
            lastAccessTime = now
            if stream == nil && !isStarting {
                isStarting = true
                needStart = true
            }
        }
        if needStart {
            startStreamAsync()
        }
    }

    func latestFrame(maxAgeSeconds: TimeInterval = 1.0) -> (image: CGImage, sourceFrame: CGRect, digest: Int, lastChange: TimeInterval)? {
        touch()
        let now = CFAbsoluteTimeGetCurrent()
        return lock.withLock {
            guard let img = latestImage, now - latestFrameTime <= maxAgeSeconds else {
                return nil
            }
            return (img, currentDisplayFrame, latestDigest, lastChangeTime)
        }
    }

    func currentDigestState() -> (digest: Int, lastChange: TimeInterval, frameTime: TimeInterval, active: Bool) {
        touch()
        return lock.withLock {
            (latestDigest, lastChangeTime, latestFrameTime, stream != nil && latestImage != nil)
        }
    }

    func stop() {
        let st: SCStream? = lock.withLock {
            let s = stream
            stream = nil
            isStarting = false
            latestImage = nil
            idleTimer?.cancel()
            idleTimer = nil
            return s
        }
        if let st {
            Task { try? await st.stopCapture() }
        }
    }

    private func startStreamAsync() {
        Task {
            do {
                let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true)
                guard let display = content.displays.first else {
                    self.lock.withLock { self.isStarting = false }
                    return
                }
                let filter = SCContentFilter(display: display, excludingWindows: [])
                let cfg = SCStreamConfiguration()
                let scale = min(1.0, 1280.0 / max(1.0, Double(display.width)))
                cfg.width = max(1, Int(Double(display.width) * scale))
                cfg.height = max(1, Int(Double(display.height) * scale))
                cfg.minimumFrameInterval = CMTime(value: 1, timescale: 8) // 8 FPS warm ring-buffer
                cfg.queueDepth = 2
                cfg.showsCursor = true
                cfg.pixelFormat = kCVPixelFormatType_32BGRA

                let st = SCStream(filter: filter, configuration: cfg, delegate: self)
                try st.addStreamOutput(self, type: .screen, sampleHandlerQueue: self.sampleQueue)
                try await st.startCapture()

                self.lock.withLock {
                    self.stream = st
                    self.currentDisplayFrame = display.frame
                    self.isStarting = false
                    self.lastAccessTime = CFAbsoluteTimeGetCurrent()
                    self.scheduleIdleWatchdogLocked()
                }
            } catch {
                self.lock.withLock {
                    self.stream = nil
                    self.isStarting = false
                }
            }
        }
    }

    private func scheduleIdleWatchdogLocked() {
        idleTimer?.cancel()
        let timer = DispatchSource.makeTimerSource(queue: sampleQueue)
        timer.schedule(deadline: .now() + 3.0, repeating: 3.0)
        timer.setEventHandler { [weak self] in
            guard let self else { return }
            let now = CFAbsoluteTimeGetCurrent()
            let shouldStop: Bool = self.lock.withLock {
                self.stream != nil && (now - self.lastAccessTime) > self.idleTimeout
            }
            if shouldStop {
                self.stop()
            }
        }
        timer.resume()
        idleTimer = timer
    }

    // MARK: - SCStreamOutput

    func stream(_ stream: SCStream, didOutputSampleBuffer sampleBuffer: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .screen,
              CMSampleBufferIsValid(sampleBuffer),
              let pixelBuffer = CMSampleBufferGetImageBuffer(sampleBuffer) else {
            return
        }

        let digest = computePixelBufferDigest(pixelBuffer)
        let now = CFAbsoluteTimeGetCurrent()

        let ciImage = CIImage(cvPixelBuffer: pixelBuffer)
        let rect = CGRect(x: 0, y: 0, width: CVPixelBufferGetWidth(pixelBuffer), height: CVPixelBufferGetHeight(pixelBuffer))
        guard let cgImg = ciContext.createCGImage(ciImage, from: rect) else { return }

        lock.withLock {
            let changed = (digest != latestDigest)
            latestImage = cgImg
            latestDigest = digest
            latestFrameTime = now
            if changed || lastChangeTime == 0 {
                lastChangeTime = now
            }
        }
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        stop()
    }

    /// Ultra-fast sub-millisecond perceptual digest by sampling 256 pixels across the BGRA buffer.
    private func computePixelBufferDigest(_ pb: CVPixelBuffer) -> Int {
        CVPixelBufferLockBaseAddress(pb, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(pb, .readOnly) }
        guard let base = CVPixelBufferGetBaseAddress(pb) else { return 0 }
        let bytesPerRow = CVPixelBufferGetBytesPerRow(pb)
        let height = CVPixelBufferGetHeight(pb)
        let width = CVPixelBufferGetWidth(pb)
        guard height > 0, width > 0 else { return 0 }

        let ptr = base.assumingMemoryBound(to: UInt8.self)
        var hasher = Hasher()
        let stepY = max(1, height / 16)
        let stepX = max(1, width / 16)
        var y = 0
        while y < height {
            let row = y * bytesPerRow
            var x = 0
            while x < width {
                let off = row + x * 4
                // Quantize top 5 bits to ignore tiny subpixel/compression jitter
                hasher.combine(ptr[off] & 0xF8)
                hasher.combine(ptr[off + 1] & 0xF8)
                hasher.combine(ptr[off + 2] & 0xF8)
                x += stepX
            }
            y += stepY
        }
        return hasher.finalize()
    }
}
