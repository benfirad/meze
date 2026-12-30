"""Zero-token deterministic fast-path router (<15 ms, 0 LLM tokens).

Handles instant local intents in English and Turkish (PrivacyShield lock/unlock, status,
screen snapshot trigger, stop/mute, and user-learned macros) before touching any cloud API.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .macros import MacroStore


@dataclass(frozen=True)
class FastPathMatch:
    action: str
    args: dict[str, Any]
    reply: str
    kind: str = "builtin"


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def match_fastpath(
    text: str,
    macros: MacroStore | None = None,
    local_webhooks: dict[str, dict[str, Any]] | None = None,
) -> FastPathMatch | None:
    """Return a deterministic zero-token match or None to forward to Gemini Live / Hermes."""
    q = _norm(text)
    if not q or len(q) > 140:
        return None

    # 1. PrivacyShield lock / unlock
    if re.fullmatch(
        r"(?:enable |turn on |activate |lock )?(?:privacy )?shield(?: on| lock)?|"
        r"gizlilik kalkan[ıi]n[ıi]? a[çc]|ekran[ıi] gizle|kalkan[ıi] a[çc]",
        q,
    ):
        return FastPathMatch(
            action="privacy_shield",
            args={"locked": True},
            reply="PrivacyShield locked. Screen vision and accessibility reading are paused.",
        )

    if re.fullmatch(
        r"(?:disable |turn off |unlock )?(?:privacy )?shield(?: off| unlock)?|"
        r"gizlilik kalkan[ıi]n[ıi]? kapat|kalkan[ıi] kapat|ekran iznini a[çc]",
        q,
    ):
        return FastPathMatch(
            action="privacy_shield",
            args={"locked": False},
            reply="PrivacyShield unlocked. Automatic sensitive-window protection remains active.",
        )

    # 2. On-demand single-frame ROI screen capture
    if re.fullmatch(
        r"(?:capture|snap|scan|look at) (?:the |my )?screen|"
        r"ekran[ıi] tarat|ekrana bak|ekran g[öo]r[üu]nt[üu]s[üu] al",
        q,
    ):
        return FastPathMatch(
            action="capture_screen",
            args={"force": True},
            reply="Capturing the active window now.",
        )

    # 3. Quick status
    if re.fullmatch(
        r"(?:meze |meza |karen |puck )?status|system status|cost report|durum ne|sistem durumu",
        q,
    ):
        return FastPathMatch(
            action="status",
            args={},
            reply="MEZE hub durumu kontrol ediliyor.",
        )

    # 4. Macro list
    if re.fullmatch(r"(?:list |show )?macros|makrolar[ıi]? listele|makrolar", q):
        return FastPathMatch(
            action="macro_list",
            args={},
            reply="Listing saved zero-token macros.",
        )

    # 5. Emergency stop / pause voice
    if re.fullmatch(
        r"(?:emergency )?stop|abort|cancel all|pause (?:meze|meza|karen)|sleep (?:meze|meza|karen)|"
        r"(?:meze |meza )?(?:acil durdur|dur|durdur|uyku modu|uyu)",
        q,
    ):
        return FastPathMatch(
            action="emergency_stop",
            args={},
            reply="Aktif MEZE görevleri durduruldu.",
        )

    # 6. User-configured loopback-only local webhooks (e.g., Home Assistant / local smart-home bridges)
    if local_webhooks:
        for phrase, spec in local_webhooks.items():
            p_norm = _norm(phrase)
            if p_norm and (q == p_norm or (len(p_norm) >= 5 and p_norm in q)):
                return FastPathMatch(
                    action="local_webhook",
                    args={"phrase": p_norm, **spec},
                    reply=str(spec.get("reply") or f"Triggered '{p_norm}'."),
                    kind="webhook",
                )

    # 7. User-saved zero-token macros
    if macros is not None:
        hit = macros.match(q)
        if hit is not None:
            return FastPathMatch(
                action="macro_run",
                args={"query": hit["name"]},
                reply=f"Running macro '{hit['name']}'.",
                kind="macro",
            )

    return None
