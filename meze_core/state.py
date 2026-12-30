"""Shared runtime state, metrics/cost savings ledger, and IPC bridge for MEZE."""

from __future__ import annotations

import json
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class UsageMetrics:
    started_at: float = field(default_factory=time.time)
    audio_chunks_in: int = 0
    audio_seconds_in: float = 0.0
    video_frames_sent: int = 0
    ax_updates_received: int = 0
    ax_updates_deduped: int = 0
    fastpath_hits: int = 0
    macro_runs: int = 0
    delegations_started: int = 0
    delegations_completed: int = 0
    shield_blocks: int = 0

    def to_dict(self) -> dict[str, Any]:
        # Estimated vision frames avoided vs naive 1 FPS full-screen streaming during uptime
        uptime_s = max(0.0, time.time() - self.started_at)
        naive_frames = int(uptime_s)
        frames_saved = max(0, naive_frames - self.video_frames_sent)
        return {
            "uptime_seconds": round(uptime_s, 1),
            "audio_chunks_in": self.audio_chunks_in,
            "audio_seconds_in": round(self.audio_seconds_in, 1),
            "video_frames_sent": self.video_frames_sent,
            "frames_saved_vs_1fps": frames_saved,
            "ax_updates_received": self.ax_updates_received,
            "ax_updates_deduped": self.ax_updates_deduped,
            "fastpath_hits": self.fastpath_hits,
            "macro_runs": self.macro_runs,
            "delegations_started": self.delegations_started,
            "delegations_completed": self.delegations_completed,
            "shield_blocks": self.shield_blocks,
        }


class HubState:
    """In-memory state of the MEZE hub, mirrored safely for status and tool reads."""

    def __init__(self, runtime_path: Path | None = None) -> None:
        self._lock = threading.RLock()
        self.runtime_path = runtime_path
        self.metrics = UsageMetrics()
        self.latest_screen: dict[str, Any] = {
            "app": "",
            "bundle_id": "",
            "title": "",
            "url": "",
            "selected_text": "",
            "summary": "",
            "sensitive": False,
            "shield_reason": "",
            "updated_at": 0.0,
        }
        self._last_ax_signature: str = ""
        self.active_tool: str = ""
        self.active_subagents: dict[str, dict[str, Any]] = {}
        self.pending_approvals: dict[str, dict[str, Any]] = {}
        self.recent_events: deque[dict[str, Any]] = deque(maxlen=40)
        self.connected_clients: int = 0
        self.live_model: str = ""
        self.manual_shield_lock: bool = False

    def record_event(self, kind: str, message: str, meta: dict[str, Any] | None = None) -> dict[str, Any]:
        evt = {
            "ts": round(time.time(), 3),
            "kind": kind,
            "message": str(message)[:400],
            "meta": dict(meta or {}),
        }
        with self._lock:
            self.recent_events.append(evt)
        return evt

    def update_screen(self, sanitized: dict[str, Any]) -> bool:
        """Update latest screen context; return True only when content actually changed."""
        sig = json.dumps(
            (
                sanitized.get("app", ""),
                sanitized.get("title", ""),
                sanitized.get("url", ""),
                sanitized.get("selected_text", ""),
                sanitized.get("sensitive", False),
                sanitized.get("summary", "")[:500],
            ),
            ensure_ascii=False,
        )
        with self._lock:
            if sig == self._last_ax_signature:
                self.metrics.ax_updates_deduped += 1
                return False
            self._last_ax_signature = sig
            self.metrics.ax_updates_received += 1
            if sanitized.get("sensitive"):
                self.metrics.shield_blocks += 1
            self.latest_screen = {**sanitized, "updated_at": time.time()}
            return True

    def set_tool_activity(self, tool_name: str) -> None:
        with self._lock:
            self.active_tool = tool_name

    def add_approval(self, prompt_id: str, kind: str, summary: str, session_id: str = "") -> dict[str, Any]:
        entry = {
            "prompt_id": prompt_id,
            "kind": kind,
            "summary": summary[:300],
            "session_id": session_id,
            "opened_at": time.time(),
        }
        with self._lock:
            self.pending_approvals[prompt_id] = entry
        return entry

    def settle_approval(self, prompt_id: str) -> dict[str, Any] | None:
        with self._lock:
            return self.pending_approvals.pop(prompt_id, None)

    def start_subagent(self, subagent_id: str, label: str) -> dict[str, Any]:
        entry = {"id": subagent_id, "label": label[:160], "started_at": time.time()}
        with self._lock:
            self.active_subagents[subagent_id] = entry
        return entry

    def stop_subagent(self, subagent_id: str) -> dict[str, Any] | None:
        with self._lock:
            return self.active_subagents.pop(subagent_id, None)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "connected_clients": self.connected_clients,
                "live_model": self.live_model,
                "manual_shield_lock": self.manual_shield_lock,
                "active_tool": self.active_tool,
                "active_subagents": list(self.active_subagents.values()),
                "pending_approvals": list(self.pending_approvals.values()),
                "screen": dict(self.latest_screen),
                "metrics": self.metrics.to_dict(),
                "recent_events": list(self.recent_events)[-12:],
            }

    def write_runtime_marker(self, host: str, port: int, pid: int) -> None:
        if self.runtime_path is None:
            return
        try:
            self.runtime_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "host": host,
                "port": port,
                "pid": pid,
                "started_at": self.metrics.started_at,
                "updated_at": time.time(),
            }
            tmp = self.runtime_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            tmp.replace(self.runtime_path)
        except OSError:
            pass

    def clear_runtime_marker(self) -> None:
        if self.runtime_path is None:
            return
        try:
            self.runtime_path.unlink(missing_ok=True)
        except OSError:
            pass
