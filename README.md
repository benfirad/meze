<p align="center">
  <img src="docs/assets/meze-banner.png" alt="MEZE — Sub-Second 3-Tailed Kitsune 3D Voice & Multi-AI Operator for macOS, Hermes Agent & Smart Homes" width="100%" />
</p>

<h1 align="center">MEZE</h1>

<p align="center">
  <strong>Sub-second 3-Tailed Kitsune 3D desktop operator, Universal Multi-AI voice hub, and Echo Show / Home Assistant brain for macOS &amp; Hermes Agent.</strong>
</p>

<p align="center">
  <a href="https://github.com/benfirad/meze/actions"><img src="https://img.shields.io/github/actions/workflow/status/benfirad/meze/ci.yml?branch=main&style=flat-square&label=CI" alt="CI" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-e46828?style=flat-square" alt="MIT License" /></a>
  <img src="https://img.shields.io/badge/macOS-14%2B%20(Apple%20Silicon%20%26%20Intel)-181512?style=flat-square" alt="macOS 14+" />
  <img src="https://img.shields.io/badge/First%20Action-505--766ms-30a46c?style=flat-square" alt="505-766ms First Action" />
  <img src="https://img.shields.io/badge/Multi--AI-Gemini%20%7C%20Claude%20%7C%20OpenAI%20%7C%20Mistral%20%7C%20Ollama-2c2723?style=flat-square" alt="Multi-AI" />
</p>

---

## Why MEZE?

Most desktop "computer-use" agents take `2.5–4.5 seconds` per click because they shell out to `screencapture`, upload full-screen PNGs on every turn, and lock you into a single model vendor.

**MEZE** pairs a native Swift macOS **Skydive** engine (`AXUIElement` + Apple Neural Engine `.fast` OCR + warm `ScreenCaptureKit` Metal ring-buffer) with a transparent, click-through **Three.js 3-Tailed Kitsune** companion and a hot-swappable **Multi-AI Control Panel**:

- **505–766 ms First Desktop Action (`1.28 s` Spoken Duplex Reply):** Executes multi-step UI combos (`open_app` -> shortcut -> type -> enter) in a single fluid `batch` with an animated on-screen operator cursor (`#meze-cursor`) and click ripples so you see every move in real time.
- **3-Tailed Kitsune 3D Companion (`Three.js` + `WKWebView`):** Drops smoothly from the top of your display on **`⌥Space`** or hands-free **`"Hey Meze"` / `"Meza"`** (100% on-device `SFSpeechRecognizer`, **0 cloud tokens while idle**). Reacts to every state: attentive ear/tail sway while listening, 360° spin while thinking, agile sprint while operating your Mac, and expressive 3-tail crown waves while speaking.
- **Use Any AI Model — Live Hot-Swap Control Panel (`http://127.0.0.1:8792`):**
  - **Native Sub-Second Duplex Voice:** `gemini-3.8-live` / `gemini-3.1-flash-live-preview` (`BidiGenerateContent` WebSocket).
  - **Universal Hybrid Voice & Brain Router:** Route speech, operator reasoning, and smart-home satellites through **Anthropic Claude (`claude-sonnet-4-5`, `claude-opus-4-5`)**, **OpenAI (`gpt-4.1`, `gpt-4o`)**, **Google Gemini (`gemini-2.5-flash`, `gemini-2.5-pro`)**, **Mistral**, **OpenRouter / Groq / DeepSeek**, or **100% Offline Local Ollama (`qwen2.5`, `llama3.2`, `gemma3`)** — with automatic multi-provider failover.
- **Echo Show & Home Assistant Sub-Second Brain (`/api/echo/complete`):** Drop-in OpenAI-compatible `/v1/chat/completions` endpoint for Home Assistant (`extended_openai_conversation` / Wyoming voice satellites / Echo Show) featuring `<25 ms` zero-token home reflexes and `after_speech` single-turn tool caching (`~0.9–1.39 s` vs `20+ s` CLI wrappers).
- **Double-Locked `PrivacyShield` + `E.D.I.T.H.` Safety + Self-Healing:** Automatically blocks screen capture on `1Password`, `Bitwarden`, `Keychain`, incognito/banking windows, and `.env`/API keys; enforces human confirmation on external/destructive actions; logs & auto-heals unanswered turns or device timeouts in redacted JSONL.

<p align="center">
  <img src="docs/assets/meze-control-panel.png" alt="MEZE Multi-AI Control Panel & Self-Healing Console" width="100%" />
</p>

---

## Real Measured Latency Benchmarks

Full methodology and reproducible `curl` harnesses are documented in **[`docs/BENCHMARKS.md`](docs/BENCHMARKS.md)**.

| Benchmark Scenario (Apple M1 Pro + Local Hub) | Before Tuning | MEZE v1.0 | Notes |
| :--- | ---: | ---: | :--- |
| **Screen Frame Acquisition** | `340 ms` | **`0.4 ms`** | Warm `SCStream` Metal `CVPixelBuffer` ring-buffer |
| **Active Window UI Tree (`AXUIElement`)** | `420 ms` | **`8.2 ms`** | Event-driven on focus/selection change (`0` vision tokens) |
| **Apple Vision Neural Engine `.fast` OCR** | `730 ms` | **`88.0 ms`** | Full-window clickable text line coordinates |
| **Voice End -> First Mac `batch` Action** | `2,420 ms` | **`766 ms`** | `gemini-3.8-live` `BLOCKING` tools + 1-shot `batch` |
| **Voice End -> Spoken Confirmation Start** | `3,900 ms` | **`1,279 ms`** | Lock-free 24 kHz `AVAudioPlayerNode` PCM stream |
| **Echo Show / Home Assistant Tool Call** | `21,500 ms` | **`914 ms`** | `/api/echo/complete` + `after_speech` 0-LLM second turn |

---

## Architecture

```mermaid
flowchart LR
  subgraph macOS["macOS Native App (Meze.app · Swift 5.10)"]
    Wake["On-Device Wake Word\n'Hey Meze' / 'Meza' (0 Tokens)"]
    HUD["3-Tailed Kitsune 3D HUD\nThree.js + Synthetic Cursor"]
    Sense["Skydive Engine (:8795)\nAXUIElement + Vision OCR + SCStream"]
    Shield1["On-Device PrivacyShield"]
  end

  subgraph Hub["MEZE Hub (:8792 · Python aiohttp)"]
    Shield2["Server PrivacyShield\n+ E.D.I.T.H. Safety Gate"]
    Router["Universal Multi-AI Router\nLive Hot-Swap + Auto-Failover"]
    Heal["Self-Healing Engine\nRedacted JSONL Incidents"]
    Panel["Anti-Slop Control Panel\n1-Click Latency Benchmark"]
  end

  subgraph Models["Pluggable AI Providers"]
    GLive["Gemini 3.8 Live\nNative Duplex Audio"]
    Claude["Anthropic Claude 4.5"]
    GPT["OpenAI GPT-4.1 / 4o"]
    Ollama["Local Ollama / OpenRouter / Mistral"]
  end

  subgraph Home["Smart Home & Satellites"]
    Echo["Echo Show / Home Assistant\nPOST /api/echo/complete"]
    Hermes["Hermes Agent\nTools · Hooks · Desktop SDK"]
  end

  Wake --> HUD
  Sense --> Shield1 -->|"WS /ws/live"| Shield2 --> Router
  Router <--> GLive
  Router <--> Claude
  Router <--> GPT
  Router <--> Ollama
  Echo <-->|"<25ms Reflex / ~0.9s AI"| Router
  Hermes <-->|"meze_* tools & hooks"| Hub
  Heal --> Panel
```

---

## Quickstart (60 Seconds)

### Option A — Install as a Hermes Agent Plugin (Recommended)

```bash
hermes plugins install meze
# Or directly from GitHub:
hermes plugins install https://github.com/benfirad/meze

# Build & install the native macOS 3-Tailed Kitsune app (/Applications/Meze.app):
hermes meze build --install

# Start the MEZE Control Panel & Duplex Hub on http://127.0.0.1:8792:
hermes meze start
```

### Option B — Standalone Python + macOS Setup

```bash
git clone https://github.com/benfirad/meze.git
cd meze
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# Compile & install /Applications/Meze.app (macOS 14+):
./scripts/build-macos-app.sh --install
open /Applications/Meze.app

# Launch the Control Panel on http://127.0.0.1:8792:
python -m meze_core.server
```

Press **`⌥Space`** (or enable **"Hey Meze / Meza"** in the menu-bar fox icon) to drop the 3-tailed Kitsune onto your desktop, or press **`Esc×2`** at any moment for an instant emergency stop.

---

## Optimal Tuning & Setup Guide

1. **Keep macOS Permissions Permanent Across Rebuilds:**
   If you have a free or paid **Apple Development** certificate in Xcode (`Xcode -> Settings -> Accounts -> Manage Certificates -> + Apple Development`), `./scripts/build-macos-app.sh` automatically signs `Meze.app` with your stable `TeamIdentifier` so macOS Screen Recording, Accessibility, and Microphone permissions never reset when updating.
2. **Fastest Possible Desktop Control (`505–766 ms`):**
   In **`http://127.0.0.1:8792`**, set **Live Voice Engine** to `Gemini Live Native Duplex`, **Live Model** to `gemini-3.8-live`, **Thinking Budget** to `OFF`, and enable `enable_ui_automation: true` in your Hermes `meze` plugin config.
3. **Using Claude, GPT-4.1, Mistral, or 100% Local Ollama for Voice & Reasoning:**
   Switch **Voice Architecture** to `Universal Hybrid Voice` and select `Anthropic Claude`, `OpenAI`, `Mistral`, `Custom OpenAI-Compatible (OpenRouter/Groq)`, or `Ollama (http://127.0.0.1:11434/v1)` under **2 · Multi-AI Engine**, then click **Run Latency Test** to verify your exact millisecond round-trip.
4. **Connecting Echo Show / Home Assistant Voice Satellites:**
   Point Home Assistant's `extended_openai_conversation` (or any OpenAI-compatible voice pipeline) Base URL to `http://<your-hub-ip>:8792/api/echo` (endpoint `/api/echo/complete`). Every AI model switch you make in the MEZE Control Panel immediately upgrades your Echo Show / smart-home voice assistant live with zero restarts.

---

## Security & Disclosure

- **Network Calls:** Connects only to the AI provider(s) you explicitly select (`generativelanguage.googleapis.com` for Gemini Live/Flash, or `api.anthropic.com`, `api.openai.com`, `api.mistral.ai`, `127.0.0.1:11434` for Ollama, or your configured `home_assistant_url`). No telemetry, analytics, or self-updating code.
- **Scoped Credentials:** API keys (`GEMINI_API_KEY`, optional `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `MISTRAL_API_KEY`, `OPENROUTER_API_KEY`, `HOME_ASSISTANT_TOKEN`) are resolved strictly through Hermes's `agent.secret_scope.get_secret`. Raw keys are never written to `ai_config.json` or logs.
- **Screen & Input Scope:** Screen context is filtered through double-locked `PrivacyShield`. UI click/keyboard automation is **off by default** (`enable_ui_automation: false`) and always subject to `E.D.I.T.H.` Level 2/3 safety checks and the global `Esc×2` hardware kill-switch.

---

## License

MIT © [Firat (`benfirad`)](https://github.com/benfirad). 3D base mesh derived from Khronos Group glTF Sample `Fox.glb` (CC0 / CC-BY 4.0) with runtime 3-tailed Kitsune skeletal skinning.
