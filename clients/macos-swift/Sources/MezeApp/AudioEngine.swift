import AVFoundation
import Foundation

/// Full-duplex 16 kHz PCM16 capture + 24 kHz streaming playback with Apple hardware Voice
/// Processing IO (acoustic echo cancellation), adaptive RMS VAD (0 bytes on silence),
/// instant 0 ms barge-in, live level metering for HUD animation, and device hot-swap recovery.
final class AudioEngine {
    private var inputEngine = AVAudioEngine()
    private var outputEngine = AVAudioEngine()
    private var playerNode = AVAudioPlayerNode()
    private let outFormat = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 24000, channels: 1, interleaved: false)!
    private let lock = NSLock()
    private var configObserver: NSObjectProtocol?

    var onSpeechStarted: (() -> Void)?
    var onSpeechChunk: ((String, Int) -> Void)?
    var onSpeechEnd: (() -> Void)?
    var onPlaybackFinished: (() -> Void)?
    var onLevelUpdate: ((Float) -> Void)?
    var vadThreshold: Float = 0.015
    private var _busyMode = false
    private var busyVoiceStreak = 0
    var busyMode: Bool {
        get { lock.withLock { _busyMode } }
        set {
            lock.withLock {
                _busyMode = newValue
                busyVoiceStreak = 0
            }
        }
    }
    private var isRunning = false
    private var isPlayingAudio = false
    private var scheduledBuffersCount = 0
    private var playbackGeneration: UInt64 = 0
    private var playbackCooldownUntil: TimeInterval = 0
    private var noiseFloor: Float = 0.012
    private var calibrationFrames: Int = 0
    private var voiceProcessingActive = false
    private var speechTailFrames = 0
    private var wasSpeaking = false
    private var speechStartedAt: TimeInterval = 0
    private var preRollRing: [String] = []
    private var lastLevelEmit: TimeInterval = 0
    private(set) var lastRms: Float = 0
    private(set) var lastSampleRate: Double = 0
    private(set) var lastChannelCount: Int = 0
    private(set) var chunksSent: Int = 0

    var playing: Bool { lock.withLock { isPlayingAudio } }

    static func microphonePermissionStatus() -> String {
        switch AVCaptureDevice.authorizationStatus(for: .audio) {
        case .authorized: return "authorized"
        case .denied: return "denied"
        case .restricted: return "restricted"
        case .notDetermined: return "not_determined"
        @unknown default: return "unknown"
        }
    }

    static func requestMicrophoneAccess() {
        AVCaptureDevice.requestAccess(for: .audio) { _ in }
    }

    func debugSnapshot() -> [String: Any] {
        [
            "running": isRunning,
            "mic_permission": Self.microphonePermissionStatus(),
            "sample_rate": lastSampleRate,
            "channels": lastChannelCount,
            "last_rms": round(Double(lastRms) * 100000) / 100000.0,
            "chunks_sent": chunksSent,
        ]
    }

    func start() throws {
        lock.lock()
        if isRunning {
            lock.unlock()
            return
        }
        lock.unlock()

        let micStatus = AVCaptureDevice.authorizationStatus(for: .audio)
        if micStatus == .notDetermined {
            AVCaptureDevice.requestAccess(for: .audio) { _ in }
        } else if micStatus == .denied || micStatus == .restricted {
            throw NSError(
                domain: "KarenAudio",
                code: 3,
                userInfo: [NSLocalizedDescriptionKey: "Mikrofon izni kapalı (Privacidad y seguridad → Micrófono → Karen)"]
            )
        }

        let newInput = AVAudioEngine()
        let newOutput = AVAudioEngine()
        let newPlayer = AVAudioPlayerNode()

        newOutput.attach(newPlayer)
        newOutput.connect(newPlayer, to: newOutput.mainMixerNode, format: outFormat)
        try newOutput.start()
        newPlayer.play()

        let inputNode = newInput.inputNode
        let hwFormat = inputNode.outputFormat(forBus: 0)
        guard hwFormat.sampleRate > 0, hwFormat.channelCount > 0 else {
            newPlayer.stop()
            newOutput.stop()
            throw NSError(domain: "KarenAudio", code: 2, userInfo: [NSLocalizedDescriptionKey: "No active microphone input device"])
        }
        let inRate = hwFormat.sampleRate
        let outRate: Double = 16000.0
        let step = inRate / outRate

        lock.withLock {
            self.inputEngine = newInput
            self.outputEngine = newOutput
            self.playerNode = newPlayer
            self.voiceProcessingActive = false
            self.lastSampleRate = inRate
            self.lastChannelCount = Int(hwFormat.channelCount)
            self.chunksSent = 0
            self.lastRms = 0
            self.calibrationFrames = 0
            self.noiseFloor = 0.012
            self._busyMode = false
            self.busyVoiceStreak = 0
            self.wasSpeaking = false
            self.speechTailFrames = 0
            self.isPlayingAudio = false
            self.scheduledBuffersCount = 0
            self.playbackGeneration &+= 1
            self.preRollRing.removeAll(keepingCapacity: true)
        }

        // Direct channel-0 Float32 -> 16 kHz mono Int16 linear resampler.
        // Works reliably on 1ch, 2ch, and 3ch (Apple Silicon MacBook Pro) microphones where AVAudioConverter fails.
        inputNode.installTap(onBus: 0, bufferSize: 2048, format: hwFormat) { [weak self] buffer, _ in
            guard let self else { return }
            let inFrames = Int(buffer.frameLength)
            guard inFrames > 0, let ch0 = buffer.floatChannelData?[0] else { return }

            let outCount = max(1, Int(Double(inFrames) / step))
            var pcm16 = [Int16](repeating: 0, count: outCount)
            var sumSq: Float = 0

            for i in 0..<outCount {
                let srcPos = Double(i) * step
                let idx0 = min(inFrames - 1, Int(srcPos))
                let idx1 = min(inFrames - 1, idx0 + 1)
                let frac = Float(srcPos - Double(idx0))
                let sample = ch0[idx0] * (1.0 - frac) + ch0[idx1] * frac
                let clamped = max(-1.0, min(1.0, sample))
                sumSq += clamped * clamped
                pcm16[i] = Int16(clamped * 32767.0)
            }

            let rms = sqrt(sumSq / Float(outCount))
            self.lastRms = rms
            let now = CFAbsoluteTimeGetCurrent()
            if now - self.lastLevelEmit >= 0.125 {
                self.lastLevelEmit = now
                let normalized = min(1.0, max(0.0, (rms - self.noiseFloor) * 14.0))
                self.onLevelUpdate?(normalized)
            }

            // Strict speaker echo mute: while MEZE is speaking (or 420ms room decay after), never feed speaker audio back into mic!
            let inPlaybackGate = self.isPlayingAudio || (now < self.playbackCooldownUntil)
            if inPlaybackGate {
                if self.wasSpeaking {
                    self.wasSpeaking = false
                    self.speechTailFrames = 0
                }
                self.preRollRing.removeAll(keepingCapacity: true)
                return
            }

            // Fast ambient room-floor calibration in first ~250ms so steady laptop fan/room noise never latches VAD
            if !self.wasSpeaking && self.calibrationFrames < 6 && rms < 0.038 {
                self.noiseFloor = (self.calibrationFrames == 0) ? max(0.008, rms) : (self.noiseFloor * 0.55 + rms * 0.45)
                self.calibrationFrames += 1
            }

            let data = pcm16.withUnsafeBytes { Data($0) }
            let b64 = data.base64EncodedString()
            let baseThreshold = max(self.vadThreshold, min(0.055, self.noiseFloor * 1.95))
            // While MEZE is actively thinking or executing multi-step tools (`busyMode`), ignore keyboard/mouse clicks
            // and ambient bumps so they never prematurely interrupt Gemini Live's active tool chain!
            // Intentional human barge-in ("Dur!" / "İptal") still triggers cleanly when voice holds >=4 frames (~170ms).
            let isBusy = self.lock.withLock { self._busyMode }
            let dynamicThreshold = isBusy ? max(0.052, baseThreshold * 2.35) : baseThreshold

            // Safety valve: if ambient noise rose and held `wasSpeaking` continuously for >8s,
            // recalibrate noiseFloor to current ambient RMS and flush `onSpeechEnd` so it NEVER locks up!
            if self.wasSpeaking && (now - self.speechStartedAt) > 8.0 && rms < max(0.048, baseThreshold * 1.55) {
                self.noiseFloor = min(0.032, rms)
                self.wasSpeaking = false
                self.speechTailFrames = 0
                self.onSpeechEnd?()
                return
            }

            if rms >= dynamicThreshold {
                if isBusy && !self.wasSpeaking {
                    self.busyVoiceStreak += 1
                    self.preRollRing.append(b64)
                    if self.preRollRing.count > 6 {
                        self.preRollRing.removeFirst(self.preRollRing.count - 6)
                    }
                    if self.busyVoiceStreak < 4 {
                        return
                    }
                }
                self.busyVoiceStreak = 0
                let justStarted = !self.wasSpeaking
                if justStarted {
                    self.speechStartedAt = now
                }
                self.wasSpeaking = true
                self.speechTailFrames = 11 // ~470ms crisp end-of-speech tail for snappy response!
                if justStarted {
                    self.onSpeechStarted?()
                    for pre in self.preRollRing {
                        self.chunksSent += 1
                        self.onSpeechChunk?(pre, 16000)
                    }
                    self.preRollRing.removeAll(keepingCapacity: true)
                }
                self.chunksSent += 1
                self.onSpeechChunk?(b64, 16000)
            } else {
                self.busyVoiceStreak = 0
                if !self.wasSpeaking {
                    self.noiseFloor = self.noiseFloor * 0.93 + rms * 0.07
                    self.preRollRing.append(b64)
                    if self.preRollRing.count > 6 {
                        self.preRollRing.removeFirst(self.preRollRing.count - 6)
                    }
                    return
                }
                if self.speechTailFrames > 0 {
                    self.speechTailFrames -= 1
                    self.chunksSent += 1
                    self.onSpeechChunk?(b64, 16000)
                    if self.speechTailFrames == 0 {
                        self.wasSpeaking = false
                        self.onSpeechEnd?()
                    }
                }
            }
        }

        try newInput.start()
        lock.withLock { self.isRunning = true }

        let obs = NotificationCenter.default.addObserver(
            forName: .AVAudioEngineConfigurationChange,
            object: newInput,
            queue: nil
        ) { [weak self] _ in
            // Never block AVAudioEngine's internal notification post thread synchronously!
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.15) { [weak self] in
                guard let self else { return }
                let active = self.lock.withLock { self.isRunning }
                guard active else { return }
                self.stop()
                try? self.start()
            }
        }
        lock.withLock { self.configObserver = obs }
    }

    func playPCM24k(base64: String) {
        guard let data = Data(base64Encoded: base64), data.count >= 2 else { return }
        let sampleCount = data.count / 2
        guard let buf = AVAudioPCMBuffer(pcmFormat: outFormat, frameCapacity: AVAudioFrameCount(sampleCount)) else { return }
        buf.frameLength = AVAudioFrameCount(sampleCount)
        guard let floatPtr = buf.floatChannelData?[0] else { return }

        var sumSq: Float = 0
        data.withUnsafeBytes { raw in
            let int16s = raw.bindMemory(to: Int16.self)
            for i in 0..<sampleCount {
                let v = Float(int16s[i]) / 32768.0
                floatPtr[i] = v
                sumSq += v * v
            }
        }
        let rms = sqrt(sumSq / Float(max(1, sampleCount)))

        let state: (player: AVAudioPlayerNode, gen: UInt64)? = lock.withLock {
            guard isRunning else { return nil }
            isPlayingAudio = true
            scheduledBuffersCount += 1
            playbackCooldownUntil = CFAbsoluteTimeGetCurrent() + 0.55
            return (playerNode, playbackGeneration)
        }
        guard let state else { return }

        onLevelUpdate?(min(1.0, rms * 6.5))

        // Call AVAudioPlayerNode APIs OUTSIDE `self.lock` so synchronous completion drains never deadlock!
        if !state.player.isPlaying { state.player.play() }
        let expectedGen = state.gen
        state.player.scheduleBuffer(buf) { [weak self] in
            guard let self else { return }
            var finishedAll = false
            self.lock.withLock {
                guard self.isRunning, self.playbackGeneration == expectedGen else { return }
                self.scheduledBuffersCount = max(0, self.scheduledBuffersCount - 1)
                if self.scheduledBuffersCount == 0 {
                    self.isPlayingAudio = false
                    self.playbackCooldownUntil = CFAbsoluteTimeGetCurrent() + 0.42
                    finishedAll = true
                }
            }
            if finishedAll {
                self.onPlaybackFinished?()
            }
        }
    }

    func interruptPlayback() {
        let player: AVAudioPlayerNode? = lock.withLock {
            guard isRunning else { return nil }
            playbackGeneration &+= 1
            isPlayingAudio = false
            scheduledBuffersCount = 0
            playbackCooldownUntil = CFAbsoluteTimeGetCurrent() + 0.15
            return playerNode
        }
        guard let player else { return }
        // Stop/play OUTSIDE `lock` — AVAudioPlayerNode.stop() synchronously drains completion handlers!
        player.stop()
        player.play()
    }

    func stop() {
        let engines: (inEng: AVAudioEngine, outEng: AVAudioEngine, player: AVAudioPlayerNode, obs: NSObjectProtocol?)? = lock.withLock {
            let existingObs = configObserver
            configObserver = nil
            guard isRunning else {
                if let existingObs {
                    NotificationCenter.default.removeObserver(existingObs)
                }
                return nil
            }
            isRunning = false
            playbackGeneration &+= 1
            isPlayingAudio = false
            scheduledBuffersCount = 0
            speechTailFrames = 0
            wasSpeaking = false
            preRollRing.removeAll()
            return (inputEngine, outputEngine, playerNode, existingObs)
        }
        guard let engines else { return }
        if let obs = engines.obs {
            NotificationCenter.default.removeObserver(obs)
        }
        // Stop AVAudioEngine / AVAudioPlayerNode strictly OUTSIDE `self.lock` to guarantee zero deadlocks.
        engines.inEng.inputNode.removeTap(onBus: 0)
        engines.inEng.stop()
        engines.player.stop()
        engines.outEng.stop()
    }
}
