"""Comprehensive test suite for MEZE Multi-AI Router, Control Panel, PrivacyShield, Safety, Self-Healing, and Echo Satellite Brain."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from aiohttp.test_utils import TestClient, TestServer

from meze_core.ai_providers import AIRouter
from meze_core.config import MezeConfig
from meze_core.fastpath import match_fastpath
from meze_core.macros import MacroStore
from meze_core.privacy import PrivacyShield
from meze_core.safety import LEVEL_AUTO, LEVEL_CONFIRM, LEVEL_FORBIDDEN, classify_action
from meze_core.self_heal import IncidentLogger
from meze_core.server import APP_AI_ROUTER, create_app


def test_privacy_shield_blocks_password_managers_and_redacts_tokens() -> None:
    shield = PrivacyShield(enabled=True)
    blocked = shield.sanitize_screen_context(
        app_name="1Password",
        window_title="Vault",
        ax_summary="secret vault entry",
    )
    assert blocked["sensitive"] is True
    assert blocked["summary"].startswith("PrivacyShield active:")

    clean = shield.sanitize_screen_context(
        app_name="Terminal",
        window_title="zsh",
        ax_summary="token is sk-abcdefghijklmnopqrstuvwxyz123456",
    )
    assert clean["sensitive"] is False
    assert "[REDACTED]" in str(clean["summary"])


def test_edith_safety_gate_tiers() -> None:
    l3 = classify_action("type_text", "cat .env && rm -rf /", ui_automation_enabled=True)
    assert l3.level == LEVEL_FORBIDDEN and not l3.allowed

    l2_unconfirmed = classify_action("send_email", "send email to team", confirmed=False, ui_automation_enabled=True)
    assert l2_unconfirmed.level == LEVEL_CONFIRM and l2_unconfirmed.requires_confirmation

    l2_confirmed = classify_action("send_email", "send email to team", confirmed=True, ui_automation_enabled=True)
    assert l2_confirmed.allowed is True

    l1_ui = classify_action("batch", '[{"action":"open_app","app_name":"Finder"}]', ui_automation_enabled=True)
    assert l1_ui.level == LEVEL_AUTO and l1_ui.allowed


def test_zero_token_fastpath_and_macros(tmp_path: Path) -> None:
    store = MacroStore(tmp_path / "macros.json")
    store.save_macro("focus_desk", ["focus workspace"], [{"tool": "hud_notify", "args": {"message": "Focus"}}])
    hit = match_fastpath("focus workspace", store)
    assert hit is not None and hit.kind == "macro"

    shield_hit = match_fastpath("lock privacy shield", store)
    assert shield_hit is not None and shield_hit.action == "privacy_shield"


def test_self_healing_incident_redaction(tmp_path: Path) -> None:
    inc = IncidentLogger(tmp_path / "incidents.jsonl")
    inc.log_incident(
        "unanswered_turn",
        "Upstream stalled with bearer sk-abcdefghijklmnopqrstuvwxyz123456",
        device="gemini_live",
        heal_attempted=True,
        healed=True,
        heal_detail="Recovered via auto-continuation nudge",
        elapsed_ms=612.4,
    )
    recent = inc.recent(limit=5)
    assert len(recent) == 1
    assert "[REDACTED]" in recent[0]["error"]
    assert inc.summary()["healed_24h"] == 1


def test_ai_router_hot_swap_and_echo_after_speech_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    router = AIRouter(tmp_path / "ai_config.json")
    snap = router.update(
        {
            "live_mode": "hybrid_universal",
            "brain_provider": "anthropic",
            "brain_model": "claude-sonnet-4-5",
            "api_key": "sk-NEVER-PERSISTED",
        }
    )
    assert snap["brain_provider"] == "anthropic"
    assert "sk-NEVER-PERSISTED" not in (tmp_path / "ai_config.json").read_text(encoding="utf-8")

    llm_calls = 0

    def fake_gen(prompt: str, **kw: Any) -> dict[str, Any]:
        nonlocal llm_calls
        llm_calls += 1
        return {
            "ok": True,
            "provider": "anthropic",
            "model": "claude-sonnet-4-5",
            "text": json.dumps(
                {
                    "speech": "",
                    "tool_calls": [{"name": "turn_on_lights", "arguments": {"room": "living_room"}}],
                    "after_speech": "Living room lights are on.",
                }
            ),
            "elapsed_ms": 18.0,
            "total_ms": 18.0,
            "failover_used": False,
        }

    monkeypatch.setattr(router, "generate_sync", fake_gen)
    req = {
        "messages": [{"role": "user", "content": "turn on living room lights"}],
        "tools": [{"type": "function", "function": {"name": "turn_on_lights", "parameters": {}}}],
    }
    r1 = router.complete_echo_openai_sync(req)
    tc = r1["choices"][0]["message"]["tool_calls"][0]
    assert tc["function"]["name"] == "turn_on_lights"
    assert llm_calls == 1

    req2 = {
        **req,
        "messages": req["messages"] + [r1["choices"][0]["message"], {"role": "tool", "tool_call_id": tc["id"], "content": '{"ok":true}'}],
    }
    r2 = router.complete_echo_openai_sync(req2)
    assert r2["choices"][0]["message"]["content"] == "Living room lights are on."
    assert llm_calls == 1


@pytest.mark.asyncio
async def test_http_control_panel_and_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = MezeConfig(host="127.0.0.1", port=0, hub_token="tok", data_dir=tmp_path / "data")
    app = create_app(cfg)
    router: AIRouter = app[APP_AI_ROUTER]
    monkeypatch.setattr(
        router,
        "generate_sync",
        lambda prompt, **kw: {
            "ok": True,
            "provider": kw.get("provider_override") or "gemini",
            "model": kw.get("model_override") or "gemini-2.5-flash",
            "text": "MEZE online and ready.",
            "elapsed_ms": 505.0,
            "total_ms": 505.0,
            "failover_used": False,
        },
    )
    headers = {"Authorization": "Bearer tok"}
    async with TestClient(TestServer(app)) as client:
        r_idx = await client.get("/")
        assert r_idx.status == 200
        html = await r_idx.text()
        assert "MEZE Control Panel" in html
        assert "Multi-AI Engine" in html

        r_test = await client.post("/api/ai/test", json={"provider": "openai", "model": "gpt-4.1"}, headers=headers)
        assert r_test.status == 200
        assert (await r_test.json())["ok"] is True

        r_heal = await client.post("/api/self-heal", json={"device": "all"}, headers=headers)
        assert r_heal.status == 200
        assert (await r_heal.json())["ok"] is True


def test_ai_router_quota_error_skips_remaining_same_provider_models(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A 429/RESOURCE_EXHAUSTED from the Antigravity bridge must skip AGY model rotation and land on the Mistral tier."""
    router = AIRouter(tmp_path / "ai_config.json")
    router.update({"brain_provider": "antigravity", "brain_model": "gemini-3.8-flash-high", "auto_failover": True})
    calls: list[str] = []

    def fake_invoke(provider: str, model: str, system_prompt: str, user_prompt: str, **kw: Any) -> str:
        calls.append(f"{provider}/{model}")
        if provider == "antigravity":
            raise RuntimeError("HTTP Error 429: Individual quota reached. RESOURCE_EXHAUSTED")
        if provider == "mistral":
            return "mistral yaniti"
        raise RuntimeError(f"unexpected provider {provider}")

    monkeypatch.setattr(router, "_invoke_single_provider", fake_invoke)
    res = router.generate_sync("selam")
    assert res["ok"] is True
    assert res["provider"] == "mistral"
    assert res["model"] == "mistral-large-latest"
    assert res["failover_used"] is True
    agy_calls = [c for c in calls if c.startswith("antigravity/")]
    assert len(agy_calls) == 1  # quota is subscription-wide: no pointless AGY model rotation


def test_openai_compat_strips_reasoning_content_blocks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Mistral reasoning models return content as blocks; only text blocks must survive."""
    import urllib.request

    router = AIRouter(tmp_path / "ai_config.json")

    class FakeResp:
        def __enter__(self) -> "FakeResp":
            return self

        def __exit__(self, *a: Any) -> bool:
            return False

        def read(self) -> bytes:
            return json.dumps(
                {
                    "choices": [
                        {
                            "message": {
                                "content": [
                                    {"type": "thinking", "text": "hidden reasoning"},
                                    {"type": "text", "text": "Merhaba"},
                                ]
                            }
                        }
                    ]
                }
            ).encode("utf-8")

    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=0: FakeResp())
    out = router._call_openai_compat("https://api.mistral.ai/v1", "k", "mistral-large-latest", "sys", "q")
    assert out == "Merhaba"
