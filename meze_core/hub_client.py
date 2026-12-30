"""Stdlib-only IPC client for talking to a running MEZE hub from Hermes tools, hooks, and CLI.

All calls have tight timeouts and fail cleanly when the hub is not running, so Hermes hooks
and sessions are never stalled.
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from typing import Any

from .config import MezeConfig as KarenConfig


def _headers(cfg: KarenConfig, *, json_body: bool = False) -> dict[str, str]:
    headers: dict[str, str] = {"Accept": "application/json"}
    if json_body:
        headers["Content-Type"] = "application/json"
    if cfg.hub_token:
        headers["Authorization"] = f"Bearer {cfg.hub_token}"
    return headers


def hub_get(cfg: KarenConfig, path: str, *, timeout: float = 2.0) -> dict[str, Any]:
    url = f"{cfg.hub_url}{path}"
    req = urllib.request.Request(url, method="GET", headers=_headers(cfg))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:300]
        return {"ok": False, "status": exc.code, "error": body or f"HTTP {exc.code}"}
    except Exception as exc:
        return {"ok": False, "offline": True, "error": f"MEZE hub unreachable ({exc})"}


def hub_post(
    cfg: KarenConfig,
    path: str,
    payload: dict[str, Any],
    *,
    timeout: float = 3.0,
) -> dict[str, Any]:
    url = f"{cfg.hub_url}{path}"
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST", headers=_headers(cfg, json_body=True))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:300]
        return {"ok": False, "status": exc.code, "error": body or f"HTTP {exc.code}"}
    except Exception as exc:
        return {"ok": False, "offline": True, "error": f"MEZE hub unreachable ({exc})"}


def hub_post_async_fire_and_forget(
    cfg: KarenConfig,
    path: str,
    payload: dict[str, Any],
    *,
    timeout: float = 0.6,
) -> None:
    """Best-effort off-thread notification for non-blocking Hermes observer hooks."""

    def _send() -> None:
        hub_post(cfg, path, payload, timeout=timeout)

    thread = threading.Thread(target=_send, name="meze-hook-ipc", daemon=True)
    thread.start()
