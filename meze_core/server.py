"""MEZE aiohttp HTTP + WebSocket Hub.

Provides:
- ``GET /``: Anti-AI-slop Multi-AI Control Panel & Live Operator Console
- ``WS /ws/live``: Full-duplex Gemini 3.8 Live OR Universal Hybrid Voice (Claude / GPT / Ollama / Mistral)
- ``GET/POST /api/ai/config``, ``POST /api/ai/test``, ``POST /api/ai/chat``
- ``POST /api/echo/complete``: OpenAI-compatible ``/v1/chat/completions`` endpoint for Home Assistant & Echo Show voice satellites
- ``GET /api/incidents``, ``POST /api/self-heal``, ``POST /api/home``
- ``GET /api/status``, ``GET/POST /api/screen``, ``POST /api/shield``, ``POST /api/speak``, ``POST /api/notify``, ``POST /api/highlight``, ``GET/POST /api/macros``, ``POST /api/hermes-event``
"""

from __future__ import annotations

import asyncio
import base64
import hmac
import json
import logging
import os
import time
import urllib.request
import uuid
from dataclasses import dataclass, field, replace
from typing import Any

from aiohttp import WSMsgType, web

from .ai_providers import AIRouter
from .config import MezeConfig, is_loopback_host
from .delegation import DelegationController, RunnerFn
from .fastpath import match_fastpath
from .gemini_live import GeminiLiveBridge
from .macros import MacroStore
from .privacy import PrivacyShield
from .safety import classify_action
from .self_heal import IncidentLogger, SelfHealManager
from .smart_home import SmartHomeConnector
from .state import HubState
from .voice_engine import pcm16_to_wav, synthesize_pcm24k_gemini, transcribe_wav_gemini
from .web_hud import render_web_hud

logger = logging.getLogger("meze.server")

APP_CFG = web.AppKey("cfg", MezeConfig)
APP_SHIELD = web.AppKey("shield", PrivacyShield)
APP_MACROS = web.AppKey("macros", MacroStore)
APP_STATE = web.AppKey("state", HubState)
APP_CLIENTS = web.AppKey("clients", dict)
APP_INCIDENTS = web.AppKey("incidents", IncidentLogger)
APP_HEALER = web.AppKey("healer", SelfHealManager)
APP_AI_ROUTER = web.AppKey("ai_router", AIRouter)
APP_SMART_HOME = web.AppKey("smart_home", SmartHomeConnector)
APP_RUNNER = web.AppKey("runner", object)
APP_WS_FACTORY = web.AppKey("ws_factory", object)

_NO_CACHE = {"Cache-Control": "no-store"}


@dataclass
class ConnectedClient:
    client_id: str
    ws: web.WebSocketResponse
    live: GeminiLiveBridge | None = None
    delegation: DelegationController | None = None
    hybrid_pcm_buf: bytearray = field(default_factory=bytearray)
    pending_Sync: dict[str, asyncio.Future[dict[str, Any]]] = field(default_factory=dict)


def _check_auth(req: web.Request, expected_token: str) -> bool:
    if not expected_token:
        return is_loopback_host(req.remote or "")
    auth_hdr = req.headers.get("Authorization", "")
    candidate = ""
    if auth_hdr.lower().startswith("bearer "):
        candidate = auth_hdr[7:].strip()
    elif "token" in req.query:
        candidate = req.query.get("token", "").strip()
    return bool(candidate) and hmac.compare_digest(candidate, expected_token)


async def _send_ws(ws: web.WebSocketResponse, payload: dict[str, Any]) -> bool:
    if ws.closed:
        return False
    try:
        await ws.send_str(json.dumps(payload, ensure_ascii=False))
        return True
    except Exception:
        return False


async def _broadcast(clients: dict[str, ConnectedClient], payload: dict[str, Any]) -> int:
    sent = 0
    for c in list(clients.values()):
        if await _send_ws(c.ws, payload):
            sent += 1
    return sent


def _execute_local_webhook(spec: dict[str, Any]) -> dict[str, Any]:
    url = str(spec.get("url") or "").strip()
    if not (url.startswith("http://127.0.0.1") or url.startswith("http://localhost")):
        return {"ok": False, "error": "Local webhooks are restricted to 127.0.0.1 / localhost."}
    method = str(spec.get("method") or "POST").upper()
    body = spec.get("body")
    data = json.dumps(body).encode("utf-8") if isinstance(body, dict) else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=4.0) as resp:
            return {"ok": 200 <= resp.status < 300, "status": resp.status}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:200]}


def create_app(
    cfg: MezeConfig | None = None,
    *,
    delegation_runner: RunnerFn | None = None,
    live_bridge_factory: Any = None,
) -> web.Application:
    cfg = cfg or MezeConfig.load()
    cfg, _ = cfg.ensure_auth_token_for_bind()
    shield = PrivacyShield(enabled=cfg.privacy_shield_enabled, extra_patterns=cfg.extra_shield_patterns)
    macros = MacroStore(cfg.macros_path)
    state = HubState(runtime_path=cfg.runtime_state_path)
    incidents = IncidentLogger(cfg.data_dir / "incidents.jsonl")
    healer = SelfHealManager(incidents, ha_url=cfg.home_assistant_url)
    smart_home = SmartHomeConnector(cfg)
    ai_router = AIRouter(
        cfg.data_dir / "ai_config.json",
        default_live_model=cfg.live_model,
        default_voice=cfg.voice_name,
        default_thinking=cfg.thinking_level,
    )
    clients: dict[str, ConnectedClient] = {}

    @web.middleware
    async def auth_middleware(req: web.Request, handler: Any) -> web.StreamResponse:
        if req.path in ("/", "/health", "/favicon.ico"):
            return await handler(req)
        if not _check_auth(req, cfg.hub_token):
            return web.json_response({"ok": False, "error": "Unauthorized"}, status=401)
        return await handler(req)

    app = web.Application(middlewares=[auth_middleware], client_max_size=16 * 1024 * 1024)
    app[APP_CFG] = cfg
    app[APP_SHIELD] = shield
    app[APP_MACROS] = macros
    app[APP_STATE] = state
    app[APP_CLIENTS] = clients
    app[APP_INCIDENTS] = incidents
    app[APP_HEALER] = healer
    app[APP_AI_ROUTER] = ai_router
    app[APP_SMART_HOME] = smart_home
    app[APP_RUNNER] = delegation_runner
    app[APP_WS_FACTORY] = live_bridge_factory

    async def execute_action(
        name: str,
        args: dict[str, Any],
        *,
        client: ConnectedClient | None = None,
        delegation: DelegationController | None = None,
    ) -> dict[str, Any]:
        if name == "privacy_shield":
            locked = bool(args.get("locked", True))
            shield.set_manual_lock(locked)
            state.manual_shield_lock = locked
            state.record_event("shield", "PrivacyShield locked" if locked else "PrivacyShield unlocked")
            await _broadcast(clients, {"type": "shield_state", "locked": locked})
            return {"ok": True, "locked": locked}

        if name == "status":
            return {"ok": True, **state.snapshot()}

        if name == "macro_list":
            return {"ok": True, "macros": macros.list_macros()}

        if name == "macro_save":
            raw_steps = args.get("steps")
            if raw_steps is None and "steps_json" in args:
                raw_steps = json.loads(str(args["steps_json"]))
            entry = macros.save_macro(
                str(args.get("name") or ""),
                list(args.get("triggers") or []),
                list(raw_steps or []),
                description=str(args.get("description") or ""),
            )
            return {"ok": True, "macro": entry}

        if name == "macro_run":
            hit = macros.match(str(args.get("query") or ""))
            if hit is None:
                return {"ok": False, "error": "No matching macro found."}
            results = [
                await execute_action(str(s.get("tool") or ""), dict(s.get("args") or {}), client=client, delegation=delegation)
                for s in hit.get("steps", [])
            ]
            macros.record_run(hit["name"])
            state.metrics.macro_runs += 1
            return {"ok": True, "macro": hit["name"], "results": results}

        if name in ("hud_notify", "notify"):
            payload = {
                "type": "hud_notify",
                "title": str(args.get("title") or cfg.persona_name)[:80],
                "message": str(args.get("message") or "")[:400],
                "level": str(args.get("level") or "info"),
                "duration": float(args.get("duration") or 5.0),
            }
            delivered = await _broadcast(clients, payload)
            return {"ok": True, "delivered": delivered}

        if name in ("highlight_hud", "hud_highlight"):
            payload = {
                "type": "hud_highlight",
                "x": float(args.get("x") or 0),
                "y": float(args.get("y") or 0),
                "width": float(args.get("width") or 180),
                "height": float(args.get("height") or 48),
                "label": str(args.get("label") or "Target")[:80],
                "duration": float(args.get("duration") or 3.5),
            }
            delivered = await _broadcast(clients, payload)
            return {"ok": True, "delivered": delivered}

        if name == "smart_home":
            return await asyncio.to_thread(smart_home.execute, args)

        if name == "system_health":
            act = str(args.get("action") or "status").lower()
            if act == "incidents":
                return {"ok": True, "summary": incidents.summary(), "incidents": incidents.recent(limit=20)}
            if act == "heal":
                return await healer.heal_for_device(str(args.get("device") or "all"), force=True)
            return {"ok": True, "summary": incidents.summary()}

        if name == "local_webhook":
            return await asyncio.to_thread(_execute_local_webhook, args)

        if name == "emergency_stop":
            if delegation is not None:
                await delegation.cancel()
            await _broadcast(clients, {"type": "emergency_stop"})
            return {"ok": True, "stopped": True}

        if name == "capture_screen":
            if shield.manual_lock or state.latest_screen.get("sensitive"):
                return {"ok": False, "blocked": True, "reason": "PrivacyShield is active on this window."}
            target_client = client or next(iter(clients.values()), None)
            if target_client is None:
                return {"ok": True, "screen": state.latest_screen}
            req_id = uuid.uuid4().hex[:10]
            fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
            target_client.pending_Sync[req_id] = fut
            await _send_ws(target_client.ws, {"type": "request_frame", "req_id": req_id, "force": True})
            try:
                res = await asyncio.wait_for(fut, timeout=4.0)
                return {"ok": True, **res}
            except asyncio.TimeoutError:
                return {"ok": True, "screen": state.latest_screen}
            finally:
                target_client.pending_Sync.pop(req_id, None)

        if name == "desktop_action":
            act = str(args.get("action") or "").strip().lower()
            detail = json.dumps(args, ensure_ascii=False)
            decision = classify_action(
                act,
                detail,
                confirmed=bool(args.get("confirmed", False)),
                ui_automation_enabled=cfg.enable_ui_automation,
            )
            if not decision.allowed:
                return {
                    "ok": False,
                    "blocked": True,
                    "requires_confirmation": decision.requires_confirmation,
                    "reason": decision.reason,
                }
            target_client = client or next(iter(clients.values()), None)
            if target_client is None:
                return {"ok": False, "error": "No macOS Skydive client connected."}
            req_id = uuid.uuid4().hex[:10]
            fut_act: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
            target_client.pending_Sync[req_id] = fut_act
            await _send_ws(target_client.ws, {"type": "desktop_action", "req_id": req_id, **args})
            try:
                return await asyncio.wait_for(fut_act, timeout=8.0)
            except asyncio.TimeoutError:
                return {"ok": False, "error": "Timed out waiting for macOS Skydive execution."}
            finally:
                target_client.pending_Sync.pop(req_id, None)

        if name == "ask_hermes" and delegation is not None:
            state.metrics.delegations_started += 1
            return await delegation.ask(str(args.get("request") or ""))
        if name == "steer_hermes" and delegation is not None:
            return await delegation.steer(str(args.get("message") or ""))
        if name == "cancel_hermes" and delegation is not None:
            return await delegation.cancel()

        return {"ok": False, "error": f"Unknown action: {name}"}

    # --- HTTP Handlers ------------------------------------------------------------------------

    async def handle_index(_req: web.Request) -> web.Response:
        return web.Response(text=render_web_hud(cfg), content_type="text/html", headers=_NO_CACHE)

    async def handle_health(_req: web.Request) -> web.Response:
        return web.json_response(
            {
                "ok": True,
                "service": "meze",
                "version": "1.0.0",
                "loopback_only": is_loopback_host(cfg.host),
                "connected_clients": len(clients),
                "gemini_key_present": bool(cfg.gemini_api_key()),
            },
            headers=_NO_CACHE,
        )

    async def handle_status(_req: web.Request) -> web.Response:
        snap = state.snapshot()
        return web.json_response(
            {
                "ok": True,
                "persona": cfg.persona_name,
                "voice": ai_router.snapshot().get("voice_name", cfg.voice_name),
                "ai": ai_router.snapshot(),
                "incidents_summary": incidents.summary(),
                "webhook_triggers": sorted(cfg.local_webhooks.keys()),
                **snap,
            },
            headers=_NO_CACHE,
        )

    async def handle_ai_config(req: web.Request) -> web.Response:
        if req.method == "POST":
            body = await req.json()
            updated = ai_router.update(body if isinstance(body, dict) else {})
            state.record_event("ai_config", f"AI switched to {updated['brain_provider']}/{updated['brain_model']}")
            return web.json_response({"ok": True, **updated}, headers=_NO_CACHE)
        return web.json_response({"ok": True, **ai_router.snapshot()}, headers=_NO_CACHE)

    async def handle_ai_test(req: web.Request) -> web.Response:
        body = await req.json() if req.can_read_body else {}
        prov = str(body.get("provider") or "").strip()
        mdl = str(body.get("model") or "").strip()
        prompt = str(body.get("prompt") or "Confirm in one crisp sentence that MEZE is online.").strip()
        try:
            res = await asyncio.to_thread(
                ai_router.generate_sync,
                prompt,
                system_prompt="You are MEZE, a 3-tailed Kitsune desktop & voice operator. Answer in 1 concise sentence, no markdown.",
                provider_override=prov,
                model_override=mdl,
                timeout=14.0,
                allow_failover=False,
            )
            return web.json_response(res, headers=_NO_CACHE)
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)[:300]}, headers=_NO_CACHE)

    async def handle_ai_chat(req: web.Request) -> web.Response:
        body = await req.json()
        txt = str(body.get("text") or "").strip()
        if not txt:
            return web.json_response({"ok": False, "error": "Missing text"}, status=400)
        fp = match_fastpath(txt, macros, cfg.local_webhooks)
        if fp is not None:
            state.metrics.fastpath_hits += 1
            res = await execute_action(fp.action, fp.args)
            return web.json_response({"ok": True, "fastpath": True, "reply": fp.reply, "result": res}, headers=_NO_CACHE)
        try:
            gen = await asyncio.to_thread(
                ai_router.generate_sync,
                txt,
                system_prompt="You are MEZE, a concise, anti-slop 3-tailed Kitsune desktop & smart-home voice operator.",
                timeout=16.0,
            )
            return web.json_response({"ok": True, "provider": gen["provider"], "model": gen["model"], "reply": gen["text"]}, headers=_NO_CACHE)
        except Exception as exc:
            incidents.log_incident("upstream_error", str(exc), device="ai_router", tool="api_ai_chat", user_transcript=txt)
            return web.json_response({"ok": False, "error": str(exc)[:300]}, status=502, headers=_NO_CACHE)

    async def handle_echo_complete(req: web.Request) -> web.Response:
        body = await req.json()
        t0 = time.perf_counter()
        try:
            resp_obj = await asyncio.to_thread(ai_router.complete_echo_openai_sync, body, sonos=smart_home)
            return web.json_response(resp_obj, headers=_NO_CACHE)
        except Exception as exc:
            msgs = body.get("messages") or []
            u_txt = ai_router._msg_text(msgs[-1].get("content")) if msgs else ""
            incidents.log_incident(
                "upstream_error",
                f"Echo satellite completion error: {exc}",
                device="echo_satellite",
                tool="echo_complete",
                user_transcript=u_txt,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
            return web.json_response({"error": {"message": str(exc)[:300]}}, status=502, headers=_NO_CACHE)

    async def handle_incidents_get(req: web.Request) -> web.Response:
        lim = int(req.query.get("limit", "40") or "40")
        cat = req.query.get("category", "")
        unhealed = req.query.get("unhealed", "0") == "1"
        return web.json_response(
            {"ok": True, "summary": incidents.summary(), "incidents": incidents.recent(limit=lim, category=cat, unhealed_only=unhealed)},
            headers=_NO_CACHE,
        )

    async def handle_self_heal_post(req: web.Request) -> web.Response:
        body = await req.json() if req.can_read_body else {}
        dev = str(body.get("device") or "all").strip().lower()
        res = await healer.heal_for_device(dev, force=True)
        incidents.log_incident(
            "self_heal",
            f"Self-heal probe executed for {dev}",
            severity="info" if res.get("healed") else "warn",
            device=dev,
            tool="api_self_heal",
            heal_attempted=True,
            healed=bool(res.get("healed")),
            heal_detail=str(res.get("detail") or "")[:240],
        )
        return web.json_response({"ok": True, "device": dev, **res}, headers=_NO_CACHE)

    async def handle_home_post(req: web.Request) -> web.Response:
        body = await req.json()
        return web.json_response(await execute_action("smart_home", body), headers=_NO_CACHE)

    async def handle_command(req: web.Request) -> web.Response:
        body = await req.json()
        text = str(body.get("text") or "").strip()
        if not text:
            return web.json_response({"ok": False, "error": "Missing text"}, status=400)
        fp = match_fastpath(text, macros, cfg.local_webhooks)
        if fp is not None:
            state.metrics.fastpath_hits += 1
            res = await execute_action(fp.action, fp.args)
            return web.json_response({"ok": bool(res.get("ok", True)), "fastpath": True, "kind": fp.kind, "reply": fp.reply, "result": res})
        for c in list(clients.values()):
            if c.live is not None:
                await c.live.send_text_turn(text, end_of_turn=True)
                return web.json_response({"ok": True, "fastpath": False, "reply": "Sent to active live MEZE session."})
        return await handle_ai_chat(req)

    async def handle_speak(req: web.Request) -> web.Response:
        body = await req.json()
        text = str(body.get("text") or "").strip()
        urgent = bool(body.get("urgent", False))
        if not text:
            return web.json_response({"ok": False, "error": "Missing text"}, status=400)
        delivered_live = 0
        for c in list(clients.values()):
            if c.live is not None:
                await c.live.speak_result(text)
                delivered_live += 1
        delivered_hud = await _broadcast(
            clients,
            {"type": "hud_notify", "title": cfg.persona_name, "message": text[:400], "level": "urgent" if urgent else "speak", "speak": True},
        )
        state.record_event("speak", text)
        return web.json_response({"ok": True, "delivered_live": delivered_live, "delivered_hud": delivered_hud})

    async def handle_notify(req: web.Request) -> web.Response:
        return web.json_response(await execute_action("hud_notify", await req.json()))

    async def handle_highlight(req: web.Request) -> web.Response:
        return web.json_response(await execute_action("highlight_hud", await req.json()))

    async def handle_shield(req: web.Request) -> web.Response:
        return web.json_response(await execute_action("privacy_shield", await req.json()))

    async def handle_screen(req: web.Request) -> web.Response:
        if req.method == "POST":
            body = await req.json()
            sanitized = shield.sanitize_screen_context(
                app_name=str(body.get("app") or ""),
                bundle_id=str(body.get("bundle_id") or ""),
                window_title=str(body.get("title") or ""),
                url=str(body.get("url") or ""),
                selected_text=str(body.get("selected_text") or ""),
                ax_summary=str(body.get("summary") or ""),
            )
            changed = state.update_screen(sanitized)
            return web.json_response({"ok": True, "changed": changed, "screen": sanitized})
        return web.json_response({"ok": True, "screen": state.latest_screen})

    async def handle_macros(req: web.Request) -> web.Response:
        if req.method == "GET":
            return web.json_response({"ok": True, "macros": macros.list_macros()})
        body = await req.json()
        op = str(body.get("op") or "list").lower()
        if op == "save":
            try:
                return web.json_response(await execute_action("macro_save", body))
            except Exception as exc:
                return web.json_response({"ok": False, "error": str(exc)}, status=400)
        if op == "delete":
            removed = macros.delete_macro(str(body.get("name") or ""))
            return web.json_response({"ok": removed, "deleted": removed})
        if op == "run":
            return web.json_response(await execute_action("macro_run", {"query": str(body.get("query") or "")}))
        return web.json_response({"ok": True, "macros": macros.list_macros()})

    async def handle_hermes_event(req: web.Request) -> web.Response:
        body = await req.json()
        event_kind = str(body.get("event") or "")
        if event_kind == "tool_start":
            tool_name = str(body.get("tool") or "")
            state.set_tool_activity(tool_name)
            await _broadcast(clients, {"type": "hermes_tool", "tool": tool_name})
        elif event_kind == "session_prompt":
            prompt_id = str(body.get("prompt_id") or uuid.uuid4().hex[:8])
            kind = str(body.get("kind") or "approval")
            summary = PrivacyShield.redact_text(str(body.get("summary") or "Action needs confirmation"))
            entry = state.add_approval(prompt_id, kind, summary, str(body.get("session_id") or ""))
            await _broadcast(clients, {"type": "approval_alert", "prompt_id": prompt_id, "kind": kind, "summary": summary})
            return web.json_response({"ok": True, "approval": entry})
        elif event_kind == "session_prompt_settled":
            prompt_id = str(body.get("prompt_id") or "")
            state.settle_approval(prompt_id)
            await _broadcast(clients, {"type": "approval_settled", "prompt_id": prompt_id})
        elif event_kind == "subagent_start":
            sid = str(body.get("subagent_id") or uuid.uuid4().hex[:8])
            label = str(body.get("label") or "subagent")
            state.start_subagent(sid, label)
            await _broadcast(clients, {"type": "subagent_start", "id": sid, "label": label})
        elif event_kind == "subagent_stop":
            sid = str(body.get("subagent_id") or "")
            stopped = state.stop_subagent(sid)
            label = (stopped or {}).get("label") or str(body.get("label") or "subagent")
            await _broadcast(clients, {"type": "subagent_stop", "id": sid, "label": label})
        return web.json_response({"ok": True})

    # --- Full-Duplex WebSocket (`/ws/live`) ---------------------------------------------------

    async def handle_ws_live(req: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(max_msg_size=16 * 1024 * 1024, heartbeat=25.0)
        await ws.prepare(req)
        cid = uuid.uuid4().hex[:10]
        client = ConnectedClient(client_id=cid, ws=ws)
        clients[cid] = client
        state.connected_clients = len(clients)

        async def _notify_delegation(evt: dict[str, Any]) -> None:
            await _send_ws(ws, evt)
            if evt.get("type") == "delegation_done":
                state.metrics.delegations_completed += 1
                if client.live is not None:
                    await client.live.speak_result(str(evt.get("summary") or "Task finished."))

        delegation = DelegationController(runner=app[APP_RUNNER], on_update=_notify_delegation)
        client.delegation = delegation

        async def _start_live() -> None:
            ai_snap = ai_router.snapshot()
            if ai_snap.get("live_mode") == "hybrid_universal":
                await _send_ws(
                    ws,
                    {
                        "type": "ready",
                        "model": f"hybrid:{ai_snap['brain_provider']}/{ai_snap['brain_model']}",
                        "voice": ai_snap["voice_name"],
                        "persona": cfg.persona_name,
                    },
                )
                return
            eff_cfg = replace(
                cfg,
                live_model=str(ai_snap.get("live_model") or cfg.live_model),
                voice_name=str(ai_snap.get("voice_name") or cfg.voice_name),
                thinking_level=str(ai_snap.get("thinking_level") or cfg.thinking_level),
            )
            factory = app[APP_WS_FACTORY] or GeminiLiveBridge
            bridge = factory(
                eff_cfg,
                send_to_client=lambda p: _send_ws(ws, p),
                execute_tool=lambda tname, targs: execute_action(tname, targs, client=client, delegation=delegation),
                is_delegation_active=lambda: delegation.active_job is not None,
                on_incident=lambda inc: incidents.log_incident(
                    inc.get("category", "live_error"),
                    inc.get("error", ""),
                    severity=inc.get("severity", "warn"),
                    device="gemini_live",
                    model=inc.get("model", ""),
                    user_transcript=inc.get("user_transcript", ""),
                    heal_attempted=bool(inc.get("heal_attempted")),
                    healed=bool(inc.get("healed")),
                    heal_detail=inc.get("heal_detail", ""),
                    elapsed_ms=float(inc.get("elapsed_ms") or 0.0),
                ),
            )
            client.live = bridge
            model_used = await bridge.start()
            state.live_model = model_used

        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                data = json.loads(msg.data)
                mtype = str(data.get("type") or "")

                if mtype == "start_live":
                    try:
                        await _start_live()
                    except Exception as exc:
                        await _send_ws(ws, {"type": "error", "error": str(exc)})
                elif mtype == "audio" and data.get("data"):
                    state.metrics.audio_chunks_in += 1
                    if client.live is not None:
                        await client.live.send_audio_pcm16(str(data["data"]), int(data.get("sample_rate") or 16000))
                    else:
                        client.hybrid_pcm_buf.extend(base64.b64decode(str(data["data"])))
                elif mtype == "audio_end":
                    if client.live is not None:
                        await client.live.send_audio_stream_end()
                    elif client.hybrid_pcm_buf:
                        raw_pcm = bytes(client.hybrid_pcm_buf)
                        client.hybrid_pcm_buf.clear()
                        wav_bytes = pcm16_to_wav(raw_pcm, 16000)
                        transcript = await asyncio.to_thread(transcribe_wav_gemini, wav_bytes)
                        if transcript:
                            await _send_ws(ws, {"type": "input_transcript", "text": transcript})
                            gen = await asyncio.to_thread(
                                ai_router.generate_sync,
                                transcript,
                                system_prompt="You are MEZE. Reply in 1 short spoken sentence without markdown.",
                            )
                            reply_txt = gen["text"]
                            await _send_ws(ws, {"type": "output_transcript", "text": reply_txt})
                            pcm24 = await asyncio.to_thread(
                                synthesize_pcm24k_gemini,
                                reply_txt,
                                str(ai_router.snapshot().get("voice_name") or "Puck"),
                            )
                            if pcm24:
                                step = 19200
                                for off in range(0, len(pcm24), step):
                                    await _send_ws(
                                        ws,
                                        {
                                            "type": "audio",
                                            "data": base64.b64encode(pcm24[off : off + step]).decode("ascii"),
                                            "sample_rate": 24000,
                                        },
                                    )
                            await _send_ws(ws, {"type": "turn_complete"})
                elif mtype == "text" and data.get("text"):
                    txt = str(data["text"]).strip()
                    fp = match_fastpath(txt, macros, cfg.local_webhooks)
                    if fp is not None:
                        state.metrics.fastpath_hits += 1
                        res = await execute_action(fp.action, fp.args, client=client, delegation=delegation)
                        await _send_ws(ws, {"type": "fastpath_result", "reply": fp.reply, "result": res})
                    elif client.live is not None:
                        await client.live.send_text_turn(txt, end_of_turn=True)
                elif mtype == "screen_context":
                    sanitized = shield.sanitize_screen_context(
                        app_name=str(data.get("app") or ""),
                        bundle_id=str(data.get("bundle_id") or ""),
                        window_title=str(data.get("title") or ""),
                        url=str(data.get("url") or ""),
                        selected_text=str(data.get("selected_text") or ""),
                        ax_summary=str(data.get("summary") or ""),
                    )
                    changed = state.update_screen(sanitized)
                    if changed and client.live is not None and not sanitized.get("sensitive"):
                        await client.live.send_silent_note(
                            f"[Active Window] {sanitized['app']} — {sanitized['title']}\n{sanitized['summary'][:1600]}"
                        )
                elif mtype in ("frame_result", "desktop_action_result"):
                    req_id = str(data.get("req_id") or "")
                    fut_pending = client.pending_Sync.get(req_id)
                    if fut_pending and not fut_pending.done():
                        fut_pending.set_result(data)
                    if mtype == "frame_result" and data.get("jpeg") and client.live is not None and not state.latest_screen.get("sensitive"):
                        state.metrics.video_frames_sent += 1
                        await client.live.send_video_jpeg(str(data["jpeg"]))
        finally:
            if client.live is not None:
                await client.live.close()
            if client.delegation is not None:
                await client.delegation.close()
            clients.pop(cid, None)
            state.connected_clients = len(clients)
        return ws

    app.router.add_get("/", handle_index)
    app.router.add_get("/health", handle_health)
    app.router.add_get("/api/status", handle_status)
    app.router.add_get("/api/ai/config", handle_ai_config)
    app.router.add_post("/api/ai/config", handle_ai_config)
    app.router.add_post("/api/ai/test", handle_ai_test)
    app.router.add_post("/api/ai/chat", handle_ai_chat)
    app.router.add_post("/api/echo/complete", handle_echo_complete)
    app.router.add_get("/api/incidents", handle_incidents_get)
    app.router.add_post("/api/self-heal", handle_self_heal_post)
    app.router.add_post("/api/home", handle_home_post)
    app.router.add_post("/api/command", handle_command)
    app.router.add_post("/api/speak", handle_speak)
    app.router.add_post("/api/notify", handle_notify)
    app.router.add_post("/api/highlight", handle_highlight)
    app.router.add_post("/api/shield", handle_shield)
    app.router.add_get("/api/screen", handle_screen)
    app.router.add_post("/api/screen", handle_screen)
    app.router.add_get("/api/macros", handle_macros)
    app.router.add_post("/api/macros", handle_macros)
    app.router.add_post("/api/hermes-event", handle_hermes_event)
    app.router.add_get("/ws/live", handle_ws_live)

    async def _on_startup(a: web.Application) -> None:
        a[APP_STATE].write_runtime_marker(cfg.host, cfg.port, os.getpid())

    async def _on_cleanup(a: web.Application) -> None:
        a[APP_STATE].clear_runtime_marker()

    app.on_startup.append(_on_startup)
    app.on_cleanup.append(_on_cleanup)
    return app


def run_server(cfg: MezeConfig | None = None) -> None:
    cfg = cfg or MezeConfig.load()
    cfg, generated = cfg.ensure_auth_token_for_bind()
    if generated:
        print(f"[meze] Non-loopback bind enabled. Generated bearer token: {cfg.hub_token}")
    print(f"[meze] Control Panel & Duplex Hub listening on http://{cfg.host}:{cfg.port}")
    web.run_app(create_app(cfg), host=cfg.host, port=cfg.port, print=None)


if __name__ == "__main__":
    run_server()
