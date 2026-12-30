import Foundation

/// Fail-closed local PrivacyShield that blocks screen capture, accessibility text extraction,
/// and UI automation whenever a sensitive app/window is active or manual lock is engaged.
final class PrivacyShield {
    private let lock = NSLock()
    private var manualLockStorage = false
    private let extraKeywords: [String]

    private static let blockedAppKeywords: [String] = [
        "1password", "bitwarden", "keepass", "keepassxc", "keychain", "lastpass",
        "dashlane", "proton pass", "passwords", "contraseñas", "llavero",
        "authy", "authenticator",
        "system settings", "system preferences", "com.apple.systempreferences",
        "com.apple.passwords", "ajustes del sistema", "sistem ayarları", "sistem tercihleri"
    ]

    private static let blockedTitleKeywords: [String] = [
        "1password", "bitwarden", "keychain", "anahtar zinciri", "llavero",
        "incognito", "private browsing", "inprivate", "gizli pencere", "navegación privada",
        ".env", "id_ed25519", "id_rsa", "auth.json", "secrets.yaml", "credentials",
        "api key", "api_key", "password", "passphrase", "seed phrase", "private key",
        "şifre", "parola", "contraseña", "bank", "banking", "banco", "garanti", "akbank", "işbank",
        "revolut", "paypal", "stripe dashboard", "coinbase", "binance", "metamask", "ledger live"
    ]

    init(extraKeywords: [String] = []) {
        let envExtra = (ProcessInfo.processInfo.environment["KAREN_SHIELD_PATTERNS"] ?? "")
            .split(separator: ",")
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() }
            .filter { !$0.isEmpty }
        self.extraKeywords = (extraKeywords.map { $0.lowercased() } + envExtra)
    }

    var manualLocked: Bool {
        get { lock.withLock { manualLockStorage } }
        set { lock.withLock { manualLockStorage = newValue } }
    }

    func toggleManualLock() -> Bool {
        lock.withLock {
            manualLockStorage.toggle()
            return manualLockStorage
        }
    }

    func evaluate(appName: String, bundleID: String, windowTitle: String, url: String = "") -> (blocked: Bool, reason: String) {
        if manualLocked {
            return (true, "Manual PrivacyShield lock")
        }
        let appL = appName.lowercased()
        let bundleL = bundleID.lowercased()
        let combined = "\(windowTitle.lowercased()) \(url.lowercased())"

        if let hit = Self.blockedAppKeywords.first(where: { bundleL.contains($0) || appL.contains($0) }) {
            return (true, "Sensitive app (\(hit))")
        }
        if let hit = Self.blockedTitleKeywords.first(where: { combined.contains($0) }) {
            return (true, "Sensitive window (\(hit))")
        }
        if let hit = extraKeywords.first(where: { appL.contains($0) || bundleL.contains($0) || combined.contains($0) }) {
            return (true, "Custom rule (\(hit))")
        }
        return (false, "")
    }
}
