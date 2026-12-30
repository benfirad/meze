"""MEZE backend routes for Hermes Desktop & Dashboard, mounted at ``/api/plugins/karen/``.

Self-contained FastAPI APIRouter using only public Hermes config helpers and stdlib HTTP IPC
to the local MEZE hub. No streaming endpoints, no private core imports, and no direct
credential-file reads.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from fastapi import APIRouter, Body

router = APIRouter()


def _hub_settings() -> tuple[str, str]:
    host = "127.0.0.1"
    port = 8792
    token = ""
    try:
        from hermes_cli.config import load_config_readonly

        raw = load_config_readonly() or {}
        plugins = raw.get("plugins")
        entries = plugins.get("entries") if isinstance(plugins, dict) else None
        entry = entries.get("meze") if isinstance(entries, dict) else None
        settings = (entry.get("settings") or entry.get("config") or {}) if isinstance(entry, dict) else {}
        if isinstance(settings, dict):
            raw_host = str(settings.get("host") or host).strip()
            host = "127.0.0.1" if raw_host in ("0.0.0.0", "::", "") else raw_host
            try:
                port = max(1024, min(65535, int(settings.get("port") or port)))
            except (TypeError, ValueError):
                port = 8792
            token = str(settings.get("hub_token") or "").strip()
    except Exception:
        pass
    return f"http://{host}:{port}", token


def _ipc_request(method: str, path: str, body: dict[str, Any] | None = None, timeout: float = 2.5) -> dict[str, Any]:
    base_url, token = _hub_settings()
    headers = {"Accept": "application/json"}
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(f"{base_url}{path}", data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        return {"ok": False, "status": exc.code, "error": detail or f"HTTP {exc.code}"}
    except Exception as exc:
        return {
            "ok": False,
            "offline": True,
            "hub_url": base_url,
            "error": f"MEZE hub is offline ({exc}). Run `hermes meze start`.",
        }


@router.get("/status")
async def meze_status() -> dict[str, Any]:
    return _ipc_request("GET", "/api/status")


@router.get("/screen")
async def meze_screen() -> dict[str, Any]:
    return _ipc_request("GET", "/api/screen")


@router.get("/macros")
async def meze_macros() -> dict[str, Any]:
    return _ipc_request("GET", "/api/macros")


@router.post("/shield")
async def meze_shield(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return _ipc_request("POST", "/api/shield", {"locked": bool(payload.get("locked", True))})


@router.post("/speak")
async def meze_speak(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return _ipc_request(
        "POST",
        "/api/speak",
        {"text": str(payload.get("text") or ""), "urgent": bool(payload.get("urgent", False))},
    )


@router.post("/notify")
async def meze_notify(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return _ipc_request("POST", "/api/notify", dict(payload))


@router.post("/highlight")
async def meze_highlight(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return _ipc_request("POST", "/api/highlight", dict(payload))


@router.post("/command")
async def meze_command(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return _ipc_request("POST", "/api/command", {"text": str(payload.get("text") or "")})
