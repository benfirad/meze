"""E.D.I.T.H. 3-tier safety classifier for voice-initiated and UI actions.

Strictly respects Hermes Catalog Rule 12: MEZE never bypasses Hermes's approval system and never
auto-approves destructive, external, or credential-touching actions.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

LEVEL_AUTO = 1
LEVEL_CONFIRM = 2
LEVEL_FORBIDDEN = 3

LEVEL3_FORBIDDEN_KEYWORDS: tuple[str, ...] = (
    "bank",
    "iban",
    "credit card",
    "wire transfer",
    "money transfer",
    "crypto transfer",
    "send money",
    "para transfer",
    "kredi kart",
    ".env",
    "auth.json",
    "id_ed25519",
    "id_rsa",
    "private key",
    "seed phrase",
    "keychain",
    "1password",
    "root password",
    "administrator password",
    "format disk",
    "erase drive",
    "wipe disk",
    "rm -rf",
)

LEVEL2_UI_ACTIONS: frozenset[str] = frozenset(
    {
        "click_point",
        "double_click",
        "right_click",
        "drag",
        "scroll",
        "move",
        "act_element",
        "batch",
        "type_text",
        "shortcut",
    }
)

LEVEL2_CONFIRM_ACTIONS: frozenset[str] = frozenset(
    {
        "send_message",
        "send_email",
        "delete_file",
        "submit_form",
        "git_push",
    }
)

LEVEL2_CONFIRM_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\b(?:delete|remove|trash|publish|deploy|checkout|purchase)\b",
        r"\brm\s+\S",
        r"\bsend\s+(?:email|mail|message)\b",
        r"\b(?:git|force)\s+push\b",
        r"\bpay\s+(?:now|order|invoice|bill|\d)",
        r"\b(?:sil|silinsin|silelim|dosyay[ıi]\s+sil|klas[öo]r[üu]\s+sil)\b",
        r"\b(?:mail|e-?posta|mesaj|whatsapp)\s+g[öo]nder\w*\b",
        r"\b[öo]deme\s+(?:yap|onayla|tamamla)\b",
    )
)


@dataclass(frozen=True)
class SafetyDecision:
    level: int
    allowed: bool
    requires_confirmation: bool
    reason: str


def classify_action(
    action: str,
    detail: str = "",
    *,
    confirmed: bool = False,
    ui_automation_enabled: bool = False,
) -> SafetyDecision:
    """Classify an action into E.D.I.T.H. levels (1=auto, 2=confirm, 3=forbidden)."""
    act = (action or "").strip().lower()
    blob = f"{act} {detail or ''}".lower()

    if any(kw in blob for kw in LEVEL3_FORBIDDEN_KEYWORDS):
        return SafetyDecision(
            level=LEVEL_FORBIDDEN,
            allowed=False,
            requires_confirmation=False,
            reason="Blocked by E.D.I.T.H. Level 3 policy (financial, credential, or destructive system scope).",
        )

    if act in LEVEL2_UI_ACTIONS and not ui_automation_enabled:
        return SafetyDecision(
            level=LEVEL_CONFIRM,
            allowed=False,
            requires_confirmation=True,
            reason=(
                f"UI input action '{act}' is disabled by default. Enable "
                "'enable_ui_automation' in MEZE plugin settings or use 'highlight_hud' for visual guidance."
            ),
        )

    # When UI automation is explicitly enabled (Skydive voice control mode), benign UI actions
    # run fluidly at Level 1 unless they match destructive/external Level 2 patterns (delete, send mail, pay, push).
    is_destructive_or_external = act in LEVEL2_CONFIRM_ACTIONS or any(
        pat.search(blob) for pat in LEVEL2_CONFIRM_PATTERNS
    )
    if is_destructive_or_external:
        if confirmed:
            return SafetyDecision(
                level=LEVEL_CONFIRM,
                allowed=True,
                requires_confirmation=False,
                reason="Explicitly confirmed by user.",
            )
        return SafetyDecision(
            level=LEVEL_CONFIRM,
            allowed=False,
            requires_confirmation=True,
            reason=f"Action '{act}' requires explicit human confirmation (E.D.I.T.H. Level 2).",
        )

    if act in LEVEL2_UI_ACTIONS and ui_automation_enabled:
        return SafetyDecision(
            level=LEVEL_AUTO,
            allowed=True,
            requires_confirmation=False,
            reason="Skydive UI automation enabled for non-destructive desktop control.",
        )

    return SafetyDecision(
        level=LEVEL_AUTO,
        allowed=True,
        requires_confirmation=False,
        reason="Read-only or reversible Level 1 action.",
    )
