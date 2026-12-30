"""PrivacyShield — double-locked screen, accessibility, and secret-redaction filter.

Runs server-side as a second line of defense behind the macOS client's local PrivacyShield.
Even if a client fails to filter a sensitive window or secret token, nothing sensitive reaches
Gemini Live or agent screen-context outputs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

DEFAULT_BLOCKED_APPS: tuple[str, ...] = (
    "1password",
    "bitwarden",
    "keepass",
    "keepassxc",
    "keychain",
    "lastpass",
    "dashlane",
    "proton pass",
    "apple passwords",
    "passwords",
    "authy",
    "authenticator",
    "system settings",
    "system preferences",
)

DEFAULT_BLOCKED_TITLE_KEYWORDS: tuple[str, ...] = (
    "1password",
    "bitwarden",
    "keychain",
    "anahtar zinciri",
    "incognito",
    "private browsing",
    "inprivate",
    "gizli pencere",
    ".env",
    "id_ed25519",
    "id_rsa",
    "secrets.yaml",
    "auth.json",
    "credentials",
    "api key",
    "api_key",
    "password",
    "passphrase",
    "seed phrase",
    "recovery phrase",
    "private key",
    "şifre",
    "parola",
    "bank",
    "banking",
    "garanti",
    "akbank",
    "işbank",
    "revolut",
    "wise.com",
    "paypal",
    "stripe dashboard",
    "coinbase",
    "binance",
    "kraken",
    "metamask",
    "ledger live",
)

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    # OpenAI / Anthropic / Google / GitHub / AWS / Bearer-like secret tokens
    re.compile(r"\b(?:sk-[A-Za-z0-9_\-]{16,}|AIza[0-9A-Za-z_\-]{20,}|AQ\.[0-9A-Za-z_\-.]{16,})\b"),
    re.compile(r"\b(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|glpat-[A-Za-z0-9_\-]{16,})\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"(?i)(?:bearer\s+)[A-Za-z0-9\-._~+/=]{20,}"),
    re.compile(r"(?i)\b(?:api[_-]?key|secret|token|password)\s*[:=]\s*['\"]?[^\s'\"]{8,}['\"]?"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
)


@dataclass(frozen=True)
class ShieldVerdict:
    blocked: bool
    reason: str = ""
    matched_rule: str = ""


class PrivacyShield:
    """Evaluates window metadata and redacts secret-like strings before cloud transmission."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        extra_patterns: Iterable[str] = (),
    ) -> None:
        self.enabled = enabled
        self.manual_lock = False
        self.extra_patterns: tuple[str, ...] = tuple(
            p.strip().lower() for p in extra_patterns if str(p).strip()
        )

    def set_manual_lock(self, locked: bool) -> bool:
        self.manual_lock = bool(locked)
        return self.manual_lock

    def evaluate(
        self,
        app_name: str = "",
        bundle_id: str = "",
        window_title: str = "",
        url: str = "",
    ) -> ShieldVerdict:
        if self.manual_lock:
            return ShieldVerdict(True, "Manual PrivacyShield lock is active", "manual_lock")
        if not self.enabled:
            return ShieldVerdict(False)

        app_l = (app_name or "").lower()
        bundle_l = (bundle_id or "").lower()
        title_l = (window_title or "").lower()
        url_l = (url or "").lower()

        for kw in DEFAULT_BLOCKED_APPS:
            if kw in app_l or kw in bundle_l:
                return ShieldVerdict(True, f"Sensitive application blocked ({kw})", f"app:{kw}")

        combined = f"{title_l} {url_l}"
        for kw in DEFAULT_BLOCKED_TITLE_KEYWORDS:
            if kw in combined:
                return ShieldVerdict(True, f"Sensitive window/URL blocked ({kw})", f"title:{kw}")

        for kw in self.extra_patterns:
            if kw in app_l or kw in bundle_l or kw in combined:
                return ShieldVerdict(True, f"Custom PrivacyShield rule matched ({kw})", f"custom:{kw}")

        return ShieldVerdict(False)

    @staticmethod
    def redact_text(text: str) -> str:
        """Scrub credential-shaped strings from accessibility text or captions."""
        if not text:
            return ""
        cleaned = text
        for pattern in _SECRET_PATTERNS:
            cleaned = pattern.sub("[REDACTED]", cleaned)
        return cleaned

    def sanitize_screen_context(
        self,
        *,
        app_name: str = "",
        bundle_id: str = "",
        window_title: str = "",
        url: str = "",
        selected_text: str = "",
        ax_summary: str = "",
    ) -> dict[str, object]:
        verdict = self.evaluate(app_name, bundle_id, window_title, url)
        if verdict.blocked:
            return {
                "app": app_name or "Protected",
                "bundle_id": bundle_id,
                "title": "[PRIVACY SHIELD ACTIVE]",
                "url": "",
                "selected_text": "",
                "summary": f"PrivacyShield active: {verdict.reason}. Screen content withheld.",
                "sensitive": True,
                "shield_reason": verdict.reason,
            }
        return {
            "app": app_name or "Unknown",
            "bundle_id": bundle_id,
            "title": self.redact_text(window_title)[:200],
            "url": self.redact_text(url)[:300],
            "selected_text": self.redact_text(selected_text)[:800],
            "summary": self.redact_text(ax_summary)[:2400],
            "sensitive": False,
            "shield_reason": "",
        }
