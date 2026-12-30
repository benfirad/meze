# Security & Privacy Policy

## Architectural Security Guarantees

1. **Loopback-First Binding (`127.0.0.1:8792` & `127.0.0.1:8795`):**
   Both the MEZE Python Hub and the native macOS Swift Skydive server bind exclusively to `127.0.0.1` by default. Enabling `--lan` automatically generates and enforces a cryptographic Bearer token via constant-time `hmac.compare_digest`.
2. **Double-Locked `PrivacyShield`:**
   Active window titles, bundle IDs, URLs, and Accessibility summaries are filtered both on-device in Swift and server-side in Python. Password managers (`1Password`, `Bitwarden`, `Keychain`, `Apple Passwords`), private/incognito browser windows, banking tabs, `.env` files, and PEM/API token patterns (`sk-*`, `AIza*`, `ghp_*`, `AKIA*`) are automatically withheld and redacted before any frame or text leaves the machine.
3. **Hermes Scoped Secrets Only:**
   MEZE resolves API keys strictly through Hermes's profile-scoped `agent.secret_scope.get_secret` and never reads `.env` files, `auth.json`, or raw keychain files from disk. Zero API keys are ever persisted in `ai_config.json` or `incidents.jsonl`.
4. **`E.D.I.T.H.` 3-Tier Human-in-the-Loop Gate:**
   - **Level 1:** Read-only vision, HUD target highlights, and (when `enable_ui_automation: true` is explicitly opted into) safe local app navigation.
   - **Level 2 (Explicit Human Confirmation):** Sending external emails/messages, deleting files, `git push`, or checkout/payment buttons always halt and require explicit confirmation.
   - **Level 3 (Hard Block):** Financial transfers, `.env`/SSH private keys, password vaults, and destructive disk commands (`rm -rf`) are unconditionally refused.

## Reporting a Vulnerability

Please report security issues privately via GitHub Security Advisories on `https://github.com/benfirad/meze/security/advisories/new`.
