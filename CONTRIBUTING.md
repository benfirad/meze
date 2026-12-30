# Contributing to MEZE

Contributions that improve desktop latency, expand Multi-AI provider compatibility, or harden `PrivacyShield` and `Self-Healing` playbooks are very welcome!

## Local Verification Checklist

```bash
# 1. Python unit & integration suite
pip install -e ".[dev]"
ruff check meze_core tests __init__.py
pytest -q

# 2. Native macOS Swift Skydive + 3D Kitsune app (macOS 14+)
./scripts/build-macos-app.sh
```

- Keep all HTTP/WebSocket hot paths free of heavy synchronous sleeps.
- Never persist raw API keys or unredacted transcripts to disk (`IncidentLogger` and `PrivacyShield.redact_text` must wrap any diagnostic log).
- Ensure `desktop/plugin.js` uses only public `@hermes/plugin-sdk` surfaces.
