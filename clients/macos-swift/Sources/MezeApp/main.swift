import AppKit
import Carbon
import Foundation
import Speech

final class KarenAppDelegate: NSObject, NSApplicationDelegate {
    private var statusItem: NSStatusItem!
    private var statusHeaderItem: NSMenuItem!
    private var wakeMenuItem: NSMenuItem!
    private var shieldMenuItem: NSMenuItem!
    private let hud = KarenHUD()
    private let shield = PrivacyShield()
    private let audio = AudioEngine()
    private lazy var screen = ScreenSense(shield: shield)
    private lazy var wakeWord = WakeWordEngine()
    private var client: KarenClient!
    private var skydive: SkydiveServer!
    private var wakeWordEnabled = false
    private var lastEscTime: TimeInterval = 0
    private var lastMousePoint: NSPoint?
    private var liveHotKeyRef: EventHotKeyRef?
    private var shieldHotKeyRef: EventHotKeyRef?
    private var latencyActivity: NSObjectProtocol?

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)
        // Prevent macOS App Nap from throttling SkydiveServer timers/usleep by ~70ms
        latencyActivity = ProcessInfo.processInfo.beginActivity(
            options: [.userInitiatedAllowingIdleSystemSleep, .latencyCritical],
            reason: "KAREN Skydive low-latency loopback control"
        )
        hud.setup()
        client = KarenClient(hud: hud, audio: audio, screen: screen, shield: shield)
        client.onStateChanged = { [weak self] active in
            DispatchQueue.main.async {
                guard let self else { return }
                self.updateMenuBarIcon()
                if !active && self.wakeWordEnabled {
                    // Wait 0.4s for AudioEngine to finish releasing CoreAudio input before re-arming wake-word tap
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { [weak self] in
                        guard let self, !self.client.active, self.wakeWordEnabled else { return }
                        self.wakeWord.start()
                    }
                }
            }
        }
        wakeWord.onWakeDetected = { [weak self] trailing in
            guard let self else { return }
            NSSound(named: "Tink")?.play()
            self.client.start(initialText: trailing.isEmpty ? nil : trailing)
        }
        setupMenuBar()
        // Restore or auto-enable "Hey Meze / Meza" wake word whenever Speech permission is authorized
        let savedPref = UserDefaults.standard.object(forKey: "meze.wakeWordEnabled") as? Bool
        let speechAuth = SFSpeechRecognizer.authorizationStatus()
        if savedPref == true || (savedPref == nil && speechAuth == .authorized) {
            wakeWordEnabled = true
            wakeMenuItem?.state = .on
            wakeWord.start()
            updateMenuBarIcon()
        }
        registerGlobalHotKeys()
        installSafetyKillSwitches()

        let skydivePort = UInt16(ProcessInfo.processInfo.environment["KAREN_SKYDIVE_PORT"] ?? "8795") ?? 8795
        skydive = SkydiveServer(port: skydivePort, screen: screen, hud: hud, shield: shield, audio: audio)
        skydive.start()
    }

    private func setupMenuBar() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        let menu = NSMenu()

        statusHeaderItem = NSMenuItem(title: "MEZE · Beklemede (0 Token)", action: nil, keyEquivalent: "")
        statusHeaderItem.isEnabled = false
        menu.addItem(statusHeaderItem)
        menu.addItem(NSMenuItem.separator())

        menu.addItem(NSMenuItem(title: "Sesli Başlat / Durdur (⌥Space)", action: #selector(toggleLive), keyEquivalent: ""))
        menu.addItem(NSMenuItem(title: "Aktif Pencereyi Gönder", action: #selector(sendScreen), keyEquivalent: ""))
        menu.addItem(NSMenuItem.separator())
        menu.addItem(NSMenuItem(title: "MEZE Panel Aç", action: #selector(openWebHud), keyEquivalent: ""))
        menu.addItem(NSMenuItem(title: "Ev & Manga (iPad)", action: #selector(openHomePanel), keyEquivalent: ""))
        menu.addItem(NSMenuItem(title: "Home Assistant Aç", action: #selector(openHomeAssistant), keyEquivalent: ""))
        menu.addItem(NSMenuItem.separator())

        wakeMenuItem = NSMenuItem(title: "Hey Meze / Meza Dinle (0 Token)", action: #selector(toggleWakeWord), keyEquivalent: "")
        menu.addItem(wakeMenuItem)

        shieldMenuItem = NSMenuItem(title: "Gizlilik Kilidi (⌥⇧P)", action: #selector(toggleShield), keyEquivalent: "")
        menu.addItem(shieldMenuItem)

        menu.addItem(NSMenuItem(title: "İzinleri İste (Erişilebilirlik & Ekran)", action: #selector(requestPerms), keyEquivalent: ""))

        menu.addItem(NSMenuItem.separator())
        menu.addItem(NSMenuItem(title: "Acil Durdur (Esc×2)", action: #selector(emergencyStop), keyEquivalent: ""))
        menu.addItem(NSMenuItem(title: "Çıkış", action: #selector(quitApp), keyEquivalent: "q"))
        statusItem.menu = menu
        updateMenuBarIcon()
    }

    private func updateMenuBarIcon() {
        guard let button = statusItem?.button else { return }
        button.imagePosition = .imageLeading
        if shield.manualLocked {
            button.image = KarenBrandMark.menuBarImage(state: .shielded)
            button.title = " MEZE"
            statusHeaderItem?.title = "MEZE · Gizlilik Kilidi Açık"
        } else if client?.active == true {
            button.image = KarenBrandMark.menuBarImage(state: .live)
            button.title = " MEZE"
            statusHeaderItem?.title = "MEZE · Canlı Ses Aktif"
        } else if wakeWordEnabled {
            button.image = KarenBrandMark.menuBarImage(state: .wakeWord)
            button.title = " MEZE"
            statusHeaderItem?.title = "MEZE · 'Meze / Meza' Dinliyor"
        } else {
            button.image = KarenBrandMark.menuBarImage(state: .standby)
            button.title = ""
            statusHeaderItem?.title = "MEZE · Beklemede (0 Token)"
        }
    }

    private func registerGlobalHotKeys() {
        let sig = OSType(0x4B524E31) // 'KRN1'
        var eventType = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
        let selfPtr = Unmanaged.passUnretained(self).toOpaque()
        InstallEventHandler(GetApplicationEventTarget(), { _, eventRef, userData in
            guard let userData, let eventRef else { return noErr }
            var hkID = EventHotKeyID()
            GetEventParameter(
                eventRef,
                EventParamName(kEventParamDirectObject),
                EventParamType(typeEventHotKeyID),
                nil,
                MemoryLayout<EventHotKeyID>.size,
                nil,
                &hkID
            )
            let delegate = Unmanaged<KarenAppDelegate>.fromOpaque(userData).takeUnretainedValue()
            DispatchQueue.main.async {
                if hkID.id == 1 {
                    delegate.toggleLive()
                } else if hkID.id == 2 {
                    delegate.toggleShield()
                }
            }
            return noErr
        }, 1, &eventType, selfPtr, nil)

        // ⌥Space -> toggle live voice
        RegisterEventHotKey(49, UInt32(optionKey), EventHotKeyID(signature: sig, id: 1), GetApplicationEventTarget(), 0, &liveHotKeyRef)
        // ⌥⇧P -> toggle PrivacyShield lock
        RegisterEventHotKey(35, UInt32(optionKey | shiftKey), EventHotKeyID(signature: sig, id: 2), GetApplicationEventTarget(), 0, &shieldHotKeyRef)
    }

    private func installSafetyKillSwitches() {
        // Explicit human emergency stop: Esc x 2 immediately aborts active voice session AND Skydive automation.
        // (No `.mouseMoved` auto-kill: synthetic CGEvent cursor warps and resting trackpad touches previously
        // false-triggered `User took mouse control` right as MEZE moved onto the target button!)
        NSEvent.addGlobalMonitorForEvents(matching: .keyDown) { [weak self] ev in
            guard let self, ev.keyCode == 53 else { return }
            let now = Date().timeIntervalSince1970
            if now - self.lastEscTime < 0.5 {
                if self.skydive?.automationBusy == true {
                    self.skydive.triggerAbort()
                    self.hud.show(status: "KAREN · Skydive Stopped (Esc×2)", color: .systemOrange)
                }
                if self.client.active {
                    self.client.stop(reason: "Emergency stopped (Esc×2)")
                }
            }
            self.lastEscTime = now
        }
    }

    @objc private func toggleLive() {
        if !client.active {
            wakeWord.stop()
        }
        client.toggle()
        updateMenuBarIcon()
    }

    @objc private func toggleWakeWord() {
        wakeWordEnabled.toggle()
        UserDefaults.standard.set(wakeWordEnabled, forKey: "meze.wakeWordEnabled")
        wakeMenuItem.state = wakeWordEnabled ? .on : .off
        if wakeWordEnabled && !client.active {
            wakeWord.start()
        } else {
            wakeWord.stop()
        }
        updateMenuBarIcon()
    }

    @objc private func toggleShield() {
        let locked = shield.toggleManualLock()
        if locked {
            screen.warmStream.stop()
            skydive?.triggerAbort()
            hud.setFoxState("shield", label: "Gizlilik Kilidi")
        } else {
            hud.setFoxState("idle")
        }
        shieldMenuItem.state = locked ? .on : .off
        shieldMenuItem.title = locked ? "Unlock PrivacyShield (⌥⇧P)" : "Lock PrivacyShield (⌥⇧P)"
        client.syncShieldLock(locked)
        updateMenuBarIcon()
    }

    @objc private func sendScreen() {
        client.sendScreenSnapshot()
    }

    @objc private func openWebHud() {
        let base = ProcessInfo.processInfo.environment["MEZE_HUB_URL"] ?? "http://127.0.0.1:8792"
        if let url = URL(string: base) {
            NSWorkspace.shared.open(url)
        }
    }

    @objc private func openHomePanel() {
        let base = ProcessInfo.processInfo.environment["MEZE_HUB_URL"] ?? "http://127.0.0.1:8792"
        if let url = URL(string: base) {
            NSWorkspace.shared.open(url)
        }
    }

    @objc private func openHomeAssistant() {
        let ha = ProcessInfo.processInfo.environment["HOME_ASSISTANT_URL"] ?? "http://127.0.0.1:8123"
        if let url = URL(string: ha) {
            NSWorkspace.shared.open(url)
        }
    }

    @objc private func requestPerms() {
        _ = screen.requestPermissions()
    }

    @objc private func emergencyStop() {
        skydive?.triggerAbort()
        client.stop(reason: "Emergency stopped")
        updateMenuBarIcon()
    }

    @objc private func quitApp() {
        if let act = latencyActivity {
            ProcessInfo.processInfo.endActivity(act)
            latencyActivity = nil
        }
        screen.warmStream.stop()
        skydive?.stop()
        wakeWord.stop()
        client.stop(reason: "Quit")
        NSApp.terminate(nil)
    }
}

let app = NSApplication.shared
let delegate = KarenAppDelegate()
app.delegate = delegate
app.run()
