"""MEZE — Hermes Agent plugin entry point.

Registers 6 agent tools (`meze_speak`, `meze_hud_notify`, `meze_hud_highlight`, `meze_screen_context`,
`meze_macro`, `meze_ai_switch`), 5 lifecycle observer hooks, the ``hermes meze`` CLI subcommand,
the ``/meze`` slash command, and the bundled ``meze:meze`` skill using strictly public Hermes
plugin surfaces (zero core overrides, zero private core imports, zero direct .env reads).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

if __package__:
    from .meze_core.cli import handle_cli, setup_cli_parser
    from .meze_core.config import MezeConfig
    from .meze_core.hub_client import hub_get, hub_post, hub_post_async_fire_and_forget
    from .meze_core.macros import MacroStore
else:
    from meze_core.cli import handle_cli, setup_cli_parser
    from meze_core.config import MezeConfig
    from meze_core.hub_client import hub_get, hub_post, hub_post_async_fire_and_forget
    from meze_core.macros import MacroStore

logger = logging.getLogger("hermes.plugin.meze")

PLUGIN_DIR = Path(__file__).resolve().parent


def _json(obj: dict[str, Any]) -> str:
    return json.dumps(obj, ensure_ascii=False)


def _make_tools(ctx: Any) -> list[dict[str, Any]]:
    def _cfg() -> MezeConfig:
        return MezeConfig.load(ctx)

    def handle_meze_speak(args: dict[str, Any], **_kwargs: Any) -> str:
        text = str(args.get("text") or "").strip()
        if not text:
            return _json({"ok": False, "error": "text is required"})
        return _json(hub_post(_cfg(), "/api/speak", {"text": text, "urgent": bool(args.get("urgent", False))}))

    def handle_meze_hud_notify(args: dict[str, Any], **_kwargs: Any) -> str:
        message = str(args.get("message") or "").strip()
        if not message:
            return _json({"ok": False, "error": "message is required"})
        payload = {
            "title": str(args.get("title") or "MEZE"),
            "message": message,
            "level": str(args.get("level") or "info"),
            "duration": float(args.get("duration") or 5.0),
        }
        return _json(hub_post(_cfg(), "/api/notify", payload))

    def handle_meze_hud_highlight(args: dict[str, Any], **_kwargs: Any) -> str:
        payload = {
            "x": float(args.get("x") or 0),
            "y": float(args.get("y") or 0),
            "width": float(args.get("width") or 180),
            "height": float(args.get("height") or 48),
            "label": str(args.get("label") or "Target"),
            "duration": float(args.get("duration") or 3.5),
        }
        return _json(hub_post(_cfg(), "/api/highlight", payload))

    def handle_meze_screen_context(args: dict[str, Any], **_kwargs: Any) -> str:
        cfg = _cfg()
        if bool(args.get("request_frame", False)):
            hub_post(cfg, "/api/command", {"text": "capture screen"})
        return _json(hub_get(cfg, "/api/screen"))

    def handle_meze_macro(args: dict[str, Any], **_kwargs: Any) -> str:
        cfg = _cfg()
        action = str(args.get("action") or "list").strip().lower()
        store = MacroStore(cfg.macros_path)
        if action == "list":
            return _json({"ok": True, "macros": store.list_macros()})
        if action == "save":
            raw_steps = args.get("steps")
            if isinstance(raw_steps, str):
                raw_steps = json.loads(raw_steps)
            try:
                entry = store.save_macro(
                    str(args.get("name") or ""),
                    list(args.get("triggers") or []),
                    list(raw_steps or []),
                    description=str(args.get("description") or ""),
                )
                return _json({"ok": True, "macro": entry})
            except Exception as exc:
                return _json({"ok": False, "error": str(exc)})
        if action == "delete":
            removed = store.delete_macro(str(args.get("name") or ""))
            return _json({"ok": removed, "deleted": removed})
        if action == "run":
            query = str(args.get("query") or args.get("name") or "")
            return _json(hub_post(cfg, "/api/macros", {"op": "run", "query": query}))
        return _json({"ok": False, "error": f"Unknown macro action: {action}"})

    def handle_meze_ai_switch(args: dict[str, Any], **_kwargs: Any) -> str:
        cfg = _cfg()
        action = str(args.get("action") or "status").strip().lower()
        if action == "status":
            return _json(hub_get(cfg, "/api/ai/config"))
        patch: dict[str, Any] = {}
        for k in ("live_mode", "live_model", "voice_name", "thinking_level", "brain_provider", "brain_model"):
            if args.get(k):
                patch[k] = args[k]
        return _json(hub_post(cfg, "/api/ai/config", patch))

    return [
        {
            "name": "meze_speak",
            "description": "Speak a concise status update or completion alert aloud through the connected MEZE 3D Kitsune HUD.",
            "schema": {
                "name": "meze_speak",
                "description": "Speak a short update aloud through the user's connected MEZE voice/HUD bridge.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "description": "Short, speech-friendly sentence(s) to announce."},
                        "urgent": {"type": "boolean", "description": "Set true for high-priority alerts."},
                    },
                    "required": ["text"],
                },
            },
            "handler": handle_meze_speak,
        },
        {
            "name": "meze_hud_notify",
            "description": "Display a non-blocking visual HUD card on the MEZE desktop overlay without interrupting speech.",
            "schema": {
                "name": "meze_hud_notify",
                "description": "Push a compact status notification to the MEZE floating HUD.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "message": {"type": "string"},
                        "title": {"type": "string"},
                        "level": {"type": "string", "enum": ["info", "success", "warn", "urgent"]},
                        "duration": {"type": "number"},
                    },
                    "required": ["message"],
                },
            },
            "handler": handle_meze_hud_notify,
        },
        {
            "name": "meze_hud_highlight",
            "description": "Draw a click-through E.D.I.T.H. targeting reticle and label over screen coordinates.",
            "schema": {
                "name": "meze_hud_highlight",
                "description": "Draw a click-through target box and label on the user's screen (top-left origin).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "x": {"type": "number"},
                        "y": {"type": "number"},
                        "width": {"type": "number"},
                        "height": {"type": "number"},
                        "label": {"type": "string"},
                        "duration": {"type": "number"},
                    },
                    "required": ["x", "y", "label"],
                },
            },
            "handler": handle_meze_hud_highlight,
        },
        {
            "name": "meze_screen_context",
            "description": "Read the latest PrivacyShield-filtered active window and accessibility metadata from MEZE.",
            "schema": {
                "name": "meze_screen_context",
                "description": "Inspect the user's active window title, app name, selected text, and UI elements (PrivacyShield-filtered).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "request_frame": {
                            "type": "boolean",
                            "description": "If true, asks the connected HUD to push one ROI frame into the active live voice session.",
                        }
                    },
                },
            },
            "handler": handle_meze_screen_context,
        },
        {
            "name": "meze_macro",
            "description": "List, save, run, or delete zero-token deterministic MEZE macros.",
            "schema": {
                "name": "meze_macro",
                "description": "Manage zero-token deterministic macros persisted in profile-scoped plugin storage.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["list", "save", "run", "delete"]},
                        "name": {"type": "string"},
                        "query": {"type": "string"},
                        "description": {"type": "string"},
                        "triggers": {"type": "array", "items": {"type": "string"}},
                        "steps": {"type": "array", "items": {"type": "object"}},
                    },
                    "required": ["action"],
                },
            },
            "handler": handle_meze_macro,
        },
        {
            "name": "meze_ai_switch",
            "description": "Inspect or hot-swap MEZE's active AI provider and model (Gemini Live, Claude, OpenAI, Mistral, Ollama).",
            "schema": {
                "name": "meze_ai_switch",
                "description": "Read or switch MEZE's active voice/brain AI provider and model without restarting the hub.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["status", "switch"]},
                        "live_mode": {"type": "string", "enum": ["gemini_live", "hybrid_universal"]},
                        "live_model": {"type": "string"},
                        "voice_name": {"type": "string"},
                        "brain_provider": {"type": "string", "enum": ["gemini", "antigravity", "openai", "anthropic", "mistral", "ollama", "custom_openai"]},
                        "brain_model": {"type": "string"},
                    },
                    "required": ["action"],
                },
            },
            "handler": handle_meze_ai_switch,
        },
    ]


def register(ctx: Any) -> None:
    """Register MEZE tools, lifecycle hooks, slash command, CLI subcommand, and skill."""
    for spec in _make_tools(ctx):
        ctx.register_tool(
            name=spec["name"],
            toolset="meze",
            schema=spec["schema"],
            handler=spec["handler"],
            description=spec["description"],
        )

    def on_tool_start(**kwargs: Any) -> None:
        tool_name = str(kwargs.get("tool_name") or kwargs.get("name") or "")
        if not tool_name or tool_name.startswith("meze_"):
            return
        hub_post_async_fire_and_forget(MezeConfig.load(ctx), "/api/hermes-event", {"event": "tool_start", "tool": tool_name})

    def on_session_prompt(**kwargs: Any) -> None:
        prompt_id = str(kwargs.get("prompt_id") or "")
        kind = str(kwargs.get("kind") or "approval")
        params = kwargs.get("params") if isinstance(kwargs.get("params"), dict) else {}
        summary = str(params.get("command") or params.get("description") or params.get("question") or kind)
        hub_post_async_fire_and_forget(
            MezeConfig.load(ctx),
            "/api/hermes-event",
            {"event": "session_prompt", "prompt_id": prompt_id, "kind": kind, "session_id": str(kwargs.get("session_id") or ""), "summary": summary[:240]},
        )

    def on_session_prompt_settled(**kwargs: Any) -> None:
        hub_post_async_fire_and_forget(
            MezeConfig.load(ctx),
            "/api/hermes-event",
            {"event": "session_prompt_settled", "prompt_id": str(kwargs.get("prompt_id") or "")},
        )

    def on_subagent_start(**kwargs: Any) -> None:
        sid = str(kwargs.get("subagent_id") or kwargs.get("task_id") or kwargs.get("run_id") or "subagent")
        label = str(kwargs.get("goal") or kwargs.get("role") or kwargs.get("task") or sid)
        hub_post_async_fire_and_forget(
            MezeConfig.load(ctx),
            "/api/hermes-event",
            {"event": "subagent_start", "subagent_id": sid, "label": label[:160]},
        )

    def on_subagent_stop(**kwargs: Any) -> None:
        sid = str(kwargs.get("subagent_id") or kwargs.get("task_id") or kwargs.get("run_id") or "subagent")
        label = str(kwargs.get("goal") or kwargs.get("role") or sid)
        hub_post_async_fire_and_forget(
            MezeConfig.load(ctx),
            "/api/hermes-event",
            {"event": "subagent_stop", "subagent_id": sid, "label": label[:160]},
        )

    ctx.register_hook("on_tool_start", on_tool_start)
    ctx.register_hook("on_session_prompt", on_session_prompt)
    ctx.register_hook("on_session_prompt_settled", on_session_prompt_settled)
    ctx.register_hook("subagent_start", on_subagent_start)
    ctx.register_hook("subagent_stop", on_subagent_stop)

    ctx.register_cli_command(
        "meze",
        "MEZE sub-second 3D Kitsune voice operator, Multi-AI Control Panel, and PrivacyShield",
        setup_cli_parser,
        handle_cli,
    )

    def handle_slash_meze(raw_args: str, **_kwargs: Any) -> str:
        cfg = MezeConfig.load(ctx)
        tokens = (raw_args or "").strip().split(None, 1)
        sub = tokens[0].lower() if tokens else "status"
        rest = tokens[1].strip() if len(tokens) > 1 else ""
        if sub == "status":
            res = hub_get(cfg, "/api/status")
            if not res.get("ok"):
                return f"MEZE hub offline ({cfg.hub_url}). Start it with `hermes meze start`."
            ai = res.get("ai") or {}
            shield_str = "LOCKED" if res.get("manual_shield_lock") else "Auto"
            return (
                f"MEZE online ({cfg.hub_url}) · Live: {ai.get('live_model')} · "
                f"Brain: {ai.get('brain_provider')}/{ai.get('brain_model')} · PrivacyShield: {shield_str}"
            )
        if sub in ("say", "speak") and rest:
            res = hub_post(cfg, "/api/speak", {"text": rest})
            return "Announced on MEZE HUD." if res.get("ok") else f"MEZE error: {res.get('error')}"
        if sub == "shield" and rest.lower() in ("on", "off"):
            res = hub_post(cfg, "/api/shield", {"locked": rest.lower() == "on"})
            return "PrivacyShield updated." if res.get("ok") else f"MEZE error: {res.get('error')}"
        return "Usage: /meze [status | say <text> | shield on|off]"

    ctx.register_command(
        "meze",
        handle_slash_meze,
        description="Control MEZE 3D Kitsune voice/HUD hub (status, say, shield)",
        args_hint="[status|say <text>|shield on|off]",
        busy_policy="dispatch",
    )

    skill_md = PLUGIN_DIR / "skills" / "meze" / "SKILL.md"
    if skill_md.is_file():
        ctx.register_skill(
            "meze",
            skill_md,
            description="Operate the MEZE 3D Kitsune voice HUD, Multi-AI switcher, PrivacyShield, and E.D.I.T.H. visual highlights.",
        )
