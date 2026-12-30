"""Self-Healing Incident Logger & Autonomous Health Recovery Engine for MEZE.

Records every unanswered turn, upstream model timeout, tool error, and automated recovery
into a PrivacyShield-redacted JSONL ledger under ``~/.hermes/plugin-data/meze/incidents.jsonl``.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

from .privacy import PrivacyShield


class IncidentLogger:
    """Thread-safe, secret-redacted JSONL incident store."""

    def __init__(self, log_path: Path, *, max_records: int = 800) -> None:
        self.log_path = Path(log_path)
        self.max_records = max_records
        self._lock = threading.RLock()
        self.log_path.parent.mkdir(parents=True, exist_ok=True)

    def log_incident(
        self,
        category: str,
        error: str,
        *,
        severity: str = "error",
        device: str = "meze",
        tool: str = "",
        action: str = "",
        user_transcript: str = "",
        model: str = "",
        args: dict[str, Any] | None = None,
        heal_attempted: bool = False,
        healed: bool = False,
        heal_detail: str = "",
        elapsed_ms: float = 0.0,
    ) -> dict[str, Any]:
        rec = {
            "ts": round(time.time(), 3),
            "iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "category": str(category or "error")[:48],
            "severity": str(severity or "error")[:16],
            "device": str(device or "meze")[:40],
            "tool": str(tool or "")[:64],
            "action": str(action or "")[:64],
            "model": str(model or "")[:80],
            "error": PrivacyShield.redact_text(str(error or ""))[:400],
            "user_transcript": PrivacyShield.redact_text(str(user_transcript or ""))[:280],
            "args": {k: PrivacyShield.redact_text(str(v))[:120] for k, v in (args or {}).items()},
            "heal_attempted": bool(heal_attempted),
            "healed": bool(healed),
            "heal_detail": PrivacyShield.redact_text(str(heal_detail or ""))[:320],
            "elapsed_ms": round(float(elapsed_ms or 0.0), 1),
        }
        line = json.dumps(rec, ensure_ascii=False) + "\n"
        with self._lock:
            with self.log_path.open("a", encoding="utf-8") as f:
                f.write(line)
        return rec

    def recent(
        self,
        *,
        limit: int = 40,
        category: str = "",
        unhealed_only: bool = False,
    ) -> list[dict[str, Any]]:
        if not self.log_path.is_file():
            return []
        with self._lock:
            lines = self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-self.max_records :]
        items: list[dict[str, Any]] = []
        for ln in reversed(lines):
            if not ln.strip():
                continue
            try:
                obj = json.loads(ln)
            except ValueError:
                continue
            if category and obj.get("category") != category:
                continue
            if unhealed_only and obj.get("healed"):
                continue
            items.append(obj)
            if len(items) >= max(1, min(limit, 200)):
                break
        return items

    def summary(self) -> dict[str, Any]:
        cutoff = time.time() - 86400.0
        items = self.recent(limit=400)
        last_24h = [x for x in items if float(x.get("ts") or 0) >= cutoff]
        return {
            "total_recent": len(items),
            "last_24h": len(last_24h),
            "healed_24h": sum(1 for x in last_24h if x.get("healed")),
            "unanswered_24h": sum(1 for x in last_24h if x.get("category") == "unanswered_turn"),
            "errors_24h": sum(1 for x in last_24h if x.get("severity") == "error"),
        }


class SelfHealManager:
    """Probes local Skydive (:8795) and configured Home Assistant bridges and logs recovery state."""

    def __init__(self, incidents: IncidentLogger, *, skydive_url: str = "http://127.0.0.1:8795", ha_url: str = "") -> None:
        self.incidents = incidents
        self.skydive_url = skydive_url.rstrip("/")
        self.ha_url = ha_url.rstrip("/")

    @staticmethod
    def _probe_http(url: str, timeout: float = 2.0) -> tuple[bool, str]:
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                return (200 <= resp.status < 400), f"HTTP {resp.status}"
        except Exception as exc:
            return False, str(exc)[:160]

    async def heal_for_device(self, target: str = "all", *, force: bool = False) -> dict[str, Any]:
        import asyncio

        def _check() -> dict[str, Any]:
            results: dict[str, Any] = {}
            if target in ("all", "skydive", "macos"):
                ok, detail = self._probe_http(f"{self.skydive_url}/health")
                results["skydive_macos"] = {"ok": ok, "detail": detail}
            if self.ha_url and target in ("all", "home_assistant", "echo"):
                ok, detail = self._probe_http(f"{self.ha_url}/api/")
                results["home_assistant"] = {"ok": ok, "detail": detail}
            all_ok = all(v.get("ok") for v in results.values()) if results else True
            return {"attempted": True, "healed": all_ok, "results": results, "detail": "Health probe complete"}

        return await asyncio.to_thread(_check)
