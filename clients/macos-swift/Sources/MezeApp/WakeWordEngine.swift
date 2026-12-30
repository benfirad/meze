import AVFoundation
import Foundation
import Speech

/// 100% on-device local wake-word engine powered by Apple Speech on-device recognition.
/// Zero audio leaves the Mac while waiting in standby (0 cloud tokens).
/// Inspired by Quinn Slack's (@sqs) "Hey Puck" personal wake-word workflow.
final class WakeWordEngine {
    private var recognizer: SFSpeechRecognizer?
    private var audioEngine = AVAudioEngine()
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var task: SFSpeechRecognitionTask?
    private var restartTimer: Timer?
    private var retryWork: DispatchWorkItem?
    private var wantsListening = false
    private var isListening = false
    private var lastTriggerAt: TimeInterval = 0

    let wakePhrases: [String]
    var onWakeDetected: ((String) -> Void)?
    var onStatusChange: ((String) -> Void)?

    init(wakePhrases: [String]? = nil) {
        if let custom = wakePhrases, !custom.isEmpty {
            self.wakePhrases = custom.map { $0.lowercased() }
        } else if let env = ProcessInfo.processInfo.environment["KAREN_WAKE_WORDS"], !env.isEmpty {
            self.wakePhrases = env
                .split(separator: ",")
                .map { $0.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() }
                .filter { !$0.isEmpty }
        } else {
            self.wakePhrases = ["hey meze", "hey meza", "meze", "meza", "ok meze", "ok meza", "hey mesa", "hey maze"]
        }
    }

    var active: Bool { isListening }

    func start() {
        wantsListening = true
        guard !isListening else { return }
        SFSpeechRecognizer.requestAuthorization { [weak self] status in
            DispatchQueue.main.async {
                guard let self, self.wantsListening else { return }
                guard status == .authorized else {
                    self.wantsListening = false
                    self.onStatusChange?("Wake word unavailable (Speech permission denied)")
                    return
                }
                self.beginSession()
            }
        }
    }

    func stop() {
        DispatchQueue.main.async { [weak self] in
            guard let self else { return }
            self.wantsListening = false
            self.isListening = false
            self.retryWork?.cancel()
            self.retryWork = nil
            self.restartTimer?.invalidate()
            self.restartTimer = nil
            self.tearDownPipeline()
        }
    }

    private func scheduleRetry(after seconds: TimeInterval = 0.75) {
        retryWork?.cancel()
        let work = DispatchWorkItem { [weak self] in
            guard let self, self.wantsListening else { return }
            self.beginSession()
        }
        retryWork = work
        DispatchQueue.main.asyncAfter(deadline: .now() + seconds, execute: work)
    }

    private func beginSession() {
        tearDownPipeline()
        // Prefer Turkish on-device recognizer for crisp "meze / meza" detection; fall back cleanly to en-US / default.
        let candidates = [
            SFSpeechRecognizer(locale: Locale(identifier: "tr-TR")),
            SFSpeechRecognizer(locale: Locale(identifier: "en-US")),
            SFSpeechRecognizer()
        ].compactMap { $0 }
        guard let rec = candidates.first(where: { $0.isAvailable && $0.supportsOnDeviceRecognition }) else {
            onStatusChange?("On-device speech model unavailable")
            return
        }
        recognizer = rec
        audioEngine = AVAudioEngine()

        let req = SFSpeechAudioBufferRecognitionRequest()
        req.shouldReportPartialResults = true
        req.requiresOnDeviceRecognition = true
        request = req

        let inputNode = audioEngine.inputNode
        let format = inputNode.outputFormat(forBus: 0)
        guard format.sampleRate > 0 else {
            tearDownPipeline()
            if wantsListening { scheduleRetry(after: 0.8) }
            return
        }

        inputNode.installTap(onBus: 0, bufferSize: 1024, format: format) { [weak req] buffer, _ in
            req?.append(buffer)
        }

        do {
            audioEngine.prepare()
            try audioEngine.start()
            isListening = true
            onStatusChange?("Wake word standby (\(wakePhrases.first ?? "hey meze"))")
        } catch {
            isListening = false
            tearDownPipeline()
            if wantsListening { scheduleRetry(after: 0.8) }
            return
        }

        task = rec.recognitionTask(with: req) { [weak self] result, error in
            guard let self, self.isListening else { return }
            if let result {
                let transcript = result.bestTranscription.formattedString.lowercased()
                if let trailing = self.extractWakeTrailing(from: transcript) {
                    let now = Date().timeIntervalSince1970
                    if now - self.lastTriggerAt > 2.5 {
                        self.lastTriggerAt = now
                        self.stop()
                        DispatchQueue.main.async {
                            self.onWakeDetected?(trailing)
                        }
                        return
                    }
                }
            }
            if error != nil {
                self.isListening = false
                if self.wantsListening {
                    self.scheduleRetry(after: 0.8)
                }
            }
        }

        // Apple Speech recognition tasks cap near 60s — silently recycle at 48s
        restartTimer?.invalidate()
        restartTimer = Timer.scheduledTimer(withTimeInterval: 48.0, repeats: false) { [weak self] _ in
            if self?.wantsListening == true {
                self?.beginSession()
            }
        }
    }

    private func extractWakeTrailing(from lowerTranscript: String) -> String? {
        for phrase in wakePhrases {
            if let range = lowerTranscript.range(of: phrase) {
                let trailing = String(lowerTranscript[range.upperBound...])
                    .trimmingCharacters(in: CharacterSet.whitespacesAndNewlines.union(.punctuationCharacters))
                return trailing
            }
        }
        return nil
    }

    private func tearDownPipeline() {
        task?.cancel()
        task = nil
        request?.endAudio()
        request = nil
        if audioEngine.isRunning {
            audioEngine.inputNode.removeTap(onBus: 0)
            audioEngine.stop()
        }
    }
}
