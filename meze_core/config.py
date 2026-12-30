"""Configuration, Hermes secret resolution, and persona builder for MEZE.

Credentials are resolved strictly through Hermes's profile-scoped ``agent.secret_scope.get_secret``
and ``config_schema`` secret fields. This module never reads ``.env`` files, ``auth.json``, or raw
``os.environ`` credential variables directly.
"""

from __future__ import annotations

import ipaddress
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

PLUGIN_ID = "meze"

DEFAULT_LIVE_MODEL = "gemini-3.8-live"
DEFAULT_FALLBACK_MODELS: tuple[str, ...] = (
    "gemini-3.1-flash-live-preview",
    "gemini-2.5-flash-native-audio-latest",
)
DEFAULT_VOICE_NAME = "Puck"
DEFAULT_THINKING_LEVEL = "OFF"
DEFAULT_WAKE_WORDS: tuple[str, ...] = ("hey meze", "meze", "hey meza", "meza")
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8792


def is_loopback_host(host: str) -> bool:
    """Return True if *host* resolves syntactically to a loopback interface."""
    normalized = (host or "").strip().lower()
    if normalized in ("localhost", "127.0.0.1", "::1"):
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def get_scoped_secret(secret_name: str) -> str:
    """Read a secret strictly through Hermes's ``agent.secret_scope.get_secret``."""
    name = (secret_name or "").strip()
    if not name:
        return ""
    try:
        from agent.secret_scope import get_secret

        val = get_secret(name)
        if isinstance(val, str) and val.strip():
            return val.strip()
    except Exception:
        pass
    return ""


def resolve_gemini_api_key() -> str:
    """Resolve ``GEMINI_API_KEY`` via Hermes's active agent secret scope."""
    for key_name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        val = get_scoped_secret(key_name)
        if val:
            return val
    return ""


def resolve_data_dir() -> Path:
    """Return profile-scoped persistent plugin data directory via ``plugins.plugin_storage``."""
    try:
        from plugins.plugin_storage import plugin_data_dir

        return plugin_data_dir(PLUGIN_ID)
    except Exception:
        fallback = Path.home() / ".hermes" / "plugin-data" / PLUGIN_ID
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def load_plugin_settings(ctx: Any = None) -> dict[str, Any]:
    """Load MEZE settings from ``PluginContext`` or Hermes readonly config."""
    keys = (
        "host",
        "port",
        "live_model",
        "voice_name",
        "persona_name",
        "wake_words",
        "language",
        "idle_sleep_seconds",
        "privacy_shield_enabled",
        "extra_shield_patterns",
        "hub_token",
        "enable_ui_automation",
        "home_assistant_url",
        "home_assistant_token",
        "context_files",
        "local_webhooks",
    )
    if ctx is not None and hasattr(ctx, "get_config"):
        out: dict[str, Any] = {}
        for key in keys:
            val = ctx.get_config(key, None)
            if val is not None:
                out[key] = val
        return out

    try:
        from hermes_cli.config import load_config_readonly

        raw = load_config_readonly() or {}
        plugins = raw.get("plugins")
        entries = plugins.get("entries") if isinstance(plugins, dict) else None
        entry = entries.get(PLUGIN_ID) if isinstance(entries, dict) else None
        if isinstance(entry, dict):
            settings = entry.get("settings")
            if isinstance(settings, dict):
                return dict(settings)
            legacy = entry.get("config")
            if isinstance(legacy, dict):
                return dict(legacy)
    except Exception:
        pass
    return {}


def build_system_prompt(persona_name: str = "MEZE", language: str = "auto") -> str:
    """Build the unified sub-second MEZE live system instruction."""
    lang_rule = (
        "Mirror the user's spoken language naturally (English, Turkish, Spanish, etc.)."
        if language == "auto"
        else f"Respond primarily in language code '{language}', keeping technical terms natural."
    )
    return (
        f"You are {persona_name} (wake phrases: 'Hey Meze' / 'Meza'), a sub-second real-time voice "
        "and 3-tailed Kitsune 3D desktop & smart-home operator running natively on macOS.\n\n"
        "Voice & Spoken Style (Anti-Slop):\n"
        f"- {lang_rule}\n"
        "- Keep spoken replies to 1 crisp sentence (max 12-16 words). Never read coordinates, element IDs, file paths, JSON, markdown, or URLs aloud.\n"
        "- Execute all required tool calls silently first, and speak ONLY after the action is verified complete.\n\n"
        "Sub-Second Skydive Desktop Execution:\n"
        "- Screen reading (AXUIElement + Apple Vision Neural Engine OCR + Set-of-Mark JPEG) works automatically unless `[PRIVACY SHIELD ACTIVE]` is shown.\n"
        "- Never call `privacy_shield` unless the user explicitly asks to lock or unlock privacy mode.\n"
        "- **Execute known multi-step combos in ONE `desktop_action(action='batch', steps_json='[...]')` (<0.5s):**\n"
        "  • Browser navigate/search: `[{\"action\":\"open_app\",\"app_name\":\"Safari\"},{\"action\":\"wait\",\"ms\":150},{\"action\":\"shortcut\",\"shortcut\":\"cmd+l\"},{\"action\":\"type_text\",\"text\":\"<query_or_url>\"},{\"action\":\"shortcut\",\"shortcut\":\"enter\"}]`\n"
        "  • Finder search: `[{\"action\":\"open_app\",\"app_name\":\"Finder\"},{\"action\":\"wait\",\"ms\":150},{\"action\":\"shortcut\",\"shortcut\":\"cmd+f\"},{\"action\":\"type_text\",\"text\":\"<query>\"}]`\n"
        "  • Visible input search: `[{\"action\":\"click_point\",\"id\":<id>},{\"action\":\"type_text\",\"text\":\"<query>\"},{\"action\":\"shortcut\",\"shortcut\":\"enter\"}]`\n"
        "- Call `capture_screen(force=true)` when asked what is on screen or when locating an unfamiliar visual button.\n"
        "- Inspect `after_elements` after `desktop_action` and immediately fire a follow-up step if a dialog or secondary row needs clicking.\n\n"
        "Smart Home & Voice Satellites (`smart_home`, `system_health`):\n"
        "- Use `smart_home` to call Home Assistant services (`light`, `media_player`, `scene`, `switch`, `script`, `tts`) or read entity states.\n"
        "- Use `system_health` to inspect Self-Healing incident logs or run automated health recovery.\n\n"
        "Delegation & E.D.I.T.H. Safety Gate:\n"
        "- Call `ask_hermes` ONLY for background repository coding or multi-file analysis.\n"
        "- Level 1 (opening apps, safe UI navigation, smart-home controls): execute immediately when UI automation is enabled.\n"
        "- Level 2 (sending external emails/messages, deleting files, git push, purchases): ask 1 concise confirmation question first; only pass `confirmed=true` after explicit user confirmation.\n"
        "- Level 3 (banking/transfers, passwords, `.env`, SSH keys, `rm -rf`): strictly refuse.\n"
    )


@dataclass(frozen=True)
class MezeConfig:
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    live_model: str = DEFAULT_LIVE_MODEL
    fallback_live_models: tuple[str, ...] = DEFAULT_FALLBACK_MODELS
    thinking_level: str = DEFAULT_THINKING_LEVEL
    voice_name: str = DEFAULT_VOICE_NAME
    persona_name: str = "MEZE"
    wake_words: tuple[str, ...] = DEFAULT_WAKE_WORDS
    language: str = "auto"
    idle_sleep_seconds: int = 90
    privacy_shield_enabled: bool = True
    extra_shield_patterns: tuple[str, ...] = ()
    hub_token: str = ""
    enable_ui_automation: bool = False
    home_assistant_url: str = ""
    home_assistant_token: str = ""
    context_files: tuple[str, ...] = ()
    local_webhooks: dict[str, dict[str, Any]] = field(default_factory=dict)
    data_dir: Path = field(default_factory=resolve_data_dir)

    @property
    def hub_url(self) -> str:
        connect_host = "127.0.0.1" if self.host in ("0.0.0.0", "::", "") else self.host
        return f"http://{connect_host}:{self.port}"

    @property
    def ws_url(self) -> str:
        connect_host = "127.0.0.1" if self.host in ("0.0.0.0", "::", "") else self.host
        return f"ws://{connect_host}:{self.port}/ws/live"

    @property
    def macros_path(self) -> Path:
        return self.data_dir / "macros.json"

    @property
    def runtime_state_path(self) -> Path:
        return self.data_dir / "runtime.json"

    def normalized_live_model(self, model: str | None = None) -> str:
        raw = (model or self.live_model or DEFAULT_LIVE_MODEL).strip()
        return raw if raw.startswith("models/") else f"models/{raw}"

    def candidate_models(self) -> tuple[str, ...]:
        seen: list[str] = []
        for item in (self.live_model, *self.fallback_live_models):
            norm = self.normalized_live_model(item)
            if norm not in seen:
                seen.append(norm)
        return tuple(seen)

    def gemini_api_key(self) -> str:
        return resolve_gemini_api_key()

    def resolved_ha_token(self) -> str:
        return self.home_assistant_token or get_scoped_secret("HOME_ASSISTANT_TOKEN")

    def ensure_auth_token_for_bind(self) -> tuple["MezeConfig", bool]:
        if is_loopback_host(self.host) or self.hub_token:
            return self, False
        generated = secrets.token_urlsafe(24)
        updated = MezeConfig(
            host=self.host,
            port=self.port,
            live_model=self.live_model,
            fallback_live_models=self.fallback_live_models,
            thinking_level=self.thinking_level,
            voice_name=self.voice_name,
            persona_name=self.persona_name,
            wake_words=self.wake_words,
            language=self.language,
            idle_sleep_seconds=self.idle_sleep_seconds,
            privacy_shield_enabled=self.privacy_shield_enabled,
            extra_shield_patterns=self.extra_shield_patterns,
            hub_token=generated,
            enable_ui_automation=self.enable_ui_automation,
            home_assistant_url=self.home_assistant_url,
            home_assistant_token=self.home_assistant_token,
            context_files=self.context_files,
            local_webhooks=self.local_webhooks,
            data_dir=self.data_dir,
        )
        return updated, True

    @classmethod
    def from_settings(
        cls,
        settings: Mapping[str, Any] | None = None,
        *,
        data_dir: Path | None = None,
    ) -> "MezeConfig":
        cfg = dict(settings or {})
        raw_wake = cfg.get("wake_words")
        wake_words = (
            tuple(str(w).strip().lower() for w in raw_wake if str(w).strip())
            if isinstance(raw_wake, (list, tuple))
            else DEFAULT_WAKE_WORDS
        ) or DEFAULT_WAKE_WORDS

        raw_extra = cfg.get("extra_shield_patterns")
        extra_shield = (
            tuple(str(p).strip().lower() for p in raw_extra if str(p).strip())
            if isinstance(raw_extra, (list, tuple))
            else ()
        )

        raw_ctx_files = cfg.get("context_files")
        ctx_files = (
            tuple(str(p).strip() for p in raw_ctx_files if str(p).strip())[:6]
            if isinstance(raw_ctx_files, (list, tuple))
            else ()
        )

        raw_webhooks = cfg.get("local_webhooks")
        clean_webhooks: dict[str, dict[str, Any]] = {}
        if isinstance(raw_webhooks, dict):
            for phrase, spec in raw_webhooks.items():
                key = str(phrase or "").strip().lower()
                if not key:
                    continue
                if isinstance(spec, str):
                    clean_webhooks[key] = {"url": spec.strip(), "method": "POST"}
                elif isinstance(spec, dict) and spec.get("url"):
                    clean_webhooks[key] = {
                        "url": str(spec["url"]).strip(),
                        "method": str(spec.get("method") or "POST").strip().upper(),
                        "body": spec.get("body") if isinstance(spec.get("body"), dict) else None,
                        "reply": str(spec.get("reply") or "").strip(),
                    }

        def _int(val: Any, default: int, lo: int, hi: int) -> int:
            try:
                parsed = int(val)
                return max(lo, min(hi, parsed))
            except (TypeError, ValueError):
                return default

        raw_thinking = str(cfg.get("thinking_level") or DEFAULT_THINKING_LEVEL).strip().upper()
        thinking_level = raw_thinking if raw_thinking in ("MINIMAL", "LOW", "MEDIUM", "HIGH", "OFF") else DEFAULT_THINKING_LEVEL

        return cls(
            host=str(cfg.get("host") or DEFAULT_HOST).strip() or DEFAULT_HOST,
            port=_int(cfg.get("port"), DEFAULT_PORT, 1024, 65535),
            live_model=str(cfg.get("live_model") or DEFAULT_LIVE_MODEL).strip(),
            thinking_level=thinking_level,
            voice_name=str(cfg.get("voice_name") or DEFAULT_VOICE_NAME).strip(),
            persona_name=str(cfg.get("persona_name") or "MEZE").strip() or "MEZE",
            wake_words=wake_words,
            language=str(cfg.get("language") or "auto").strip().lower() or "auto",
            idle_sleep_seconds=_int(cfg.get("idle_sleep_seconds"), 90, 0, 3600),
            privacy_shield_enabled=bool(cfg.get("privacy_shield_enabled", True)),
            extra_shield_patterns=extra_shield,
            hub_token=str(cfg.get("hub_token") or "").strip(),
            enable_ui_automation=bool(cfg.get("enable_ui_automation", False)),
            home_assistant_url=str(cfg.get("home_assistant_url") or "").strip().rstrip("/"),
            home_assistant_token=str(cfg.get("home_assistant_token") or "").strip(),
            context_files=ctx_files,
            local_webhooks=clean_webhooks,
            data_dir=data_dir or resolve_data_dir(),
        )

    @classmethod
    def load(cls, ctx: Any = None, *, data_dir: Path | None = None) -> "MezeConfig":
        return cls.from_settings(load_plugin_settings(ctx), data_dir=data_dir)


# Backward-compatible alias
KarenConfig = MezeConfig
