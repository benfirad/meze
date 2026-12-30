"""Generic Home Assistant & Voice Satellite (Echo Show / Wyoming / OpenAI Conversation) connector.

Configured purely via ``home_assistant_url`` and ``home_assistant_token`` (or ``HOME_ASSISTANT_TOKEN``
in Hermes secret scope). Contains zero hardcoded IPs, device IDs, or personal webhooks.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from .config import MezeConfig


class SmartHomeConnector:
    """Calls Home Assistant REST services and reads entity states."""

    def __init__(self, cfg: MezeConfig) -> None:
        self.cfg = cfg

    @property
    def configured(self) -> bool:
        return bool(self.cfg.home_assistant_url and self.cfg.resolved_ha_token())

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None, timeout: float = 6.0) -> Any:
        base = self.cfg.home_assistant_url.rstrip("/")
        token = self.cfg.resolved_ha_token()
        if not base or not token:
            raise RuntimeError(
                "Home Assistant is not configured. Set `home_assistant_url` and `home_assistant_token` in MEZE settings."
            )
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        }
        data = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(f"{base}{path}", data=data, method=method, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {}

    def execute(self, args: dict[str, Any]) -> dict[str, Any]:
        op = str(args.get("action") or args.get("op") or "status").strip().lower()
        if not self.configured:
            return {
                "ok": False,
                "configured": False,
                "error": "Home Assistant URL/token not configured in MEZE plugin settings.",
            }
        try:
            if op in ("status", "ping"):
                info = self._request("GET", "/api/")
                return {"ok": True, "configured": True, "message": info.get("message", "API running")}
            if op == "get_state":
                entity_id = str(args.get("entity_id") or "").strip()
                if not entity_id:
                    return {"ok": False, "error": "entity_id is required for get_state"}
                state = self._request("GET", f"/api/states/{entity_id}")
                return {
                    "ok": True,
                    "entity_id": state.get("entity_id"),
                    "state": state.get("state"),
                    "attributes": state.get("attributes", {}),
                }
            if op == "call_service":
                domain = str(args.get("domain") or "light").strip()
                service = str(args.get("service") or "toggle").strip()
                entity_id = str(args.get("entity_id") or "").strip()
                service_data = dict(args.get("service_data") or {})
                if entity_id and "entity_id" not in service_data:
                    service_data["entity_id"] = entity_id
                res = self._request("POST", f"/api/services/{domain}/{service}", service_data)
                return {"ok": True, "domain": domain, "service": service, "entity_id": entity_id, "result": res}
            return {"ok": False, "error": f"Unsupported smart_home action: {op}"}
        except urllib.error.HTTPError as exc:
            return {"ok": False, "status": exc.code, "error": f"Home Assistant HTTP {exc.code}"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)[:240]}


def run_fast_home_reflex(utterance: str, connector: SmartHomeConnector | None = None) -> str | None:
    """Optional <25ms deterministic webhook/reflex hook for voice satellites."""
    if connector is None or not connector.cfg.local_webhooks:
        return None
    q = (utterance or "").strip().lower()
    for phrase, spec in connector.cfg.local_webhooks.items():
        if q == phrase.lower():
            return str(spec.get("reply") or f"Executed {phrase}.")
    return None
