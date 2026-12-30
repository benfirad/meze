"""Non-blocking async Hermes delegation controller (`ask_hermes`, `steer_hermes`, `cancel_hermes`).

Strictly respects Hermes Catalog Rule 12:
- Never passes ``--yolo`` or approval-bypass flags to Hermes.
- Runs delegated turns as standard Hermes sessions so all approvals, guards, and secrets stay
  under Hermes's control.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

logger = logging.getLogger("meze.delegation")

RunnerFn = Callable[[str], Awaitable[dict[str, Any]]]
NotifyFn = Callable[[dict[str, Any]], Awaitable[None]]


@dataclass
class DelegatedJob:
    job_id: str
    requests: list[str]
    started_at: float = field(default_factory=time.time)
    status: str = "running"
    summary: str = ""
    cancelled: bool = False
    task: asyncio.Task[None] | None = None


def _default_hermes_binary() -> str:
    return shutil.which("hermes") or "hermes"


async def default_hermes_runner(request_text: str, *, timeout_s: float = 240.0) -> dict[str, Any]:
    """Run one standard, non-YOLO Hermes query turn asynchronously.

    Note: deliberately uses ``hermes -q`` WITHOUT any approval-bypass flag. If a tool requires
    interactive approval in an unattended subprocess, Hermes fails closed as designed.
    """
    binary = _default_hermes_binary()
    spoken_hint = (
        "[MEZE voice delegation: answer concisely in plain sentences suitable for speech; "
        "do not read raw code or long URLs aloud.]\n"
    )
    proc = await asyncio.create_subprocess_exec(
        binary,
        "-q",
        f"{spoken_hint}{request_text}",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return {"ok": False, "summary": "Hermes task timed out before finishing."}
    except asyncio.CancelledError:
        proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), timeout=3.0)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
        raise

    out = stdout.decode("utf-8", errors="replace").strip()
    err = stderr.decode("utf-8", errors="replace").strip()
    ok = proc.returncode == 0
    summary = (out or err or ("Done." if ok else f"Exited with code {proc.returncode}"))[-1200:]
    return {"ok": ok, "summary": summary, "returncode": proc.returncode}


class DelegationController:
    """Manages one active foreground-delegated Hermes job per MEZE live session."""

    def __init__(
        self,
        *,
        runner: RunnerFn | None = None,
        on_update: NotifyFn | None = None,
    ) -> None:
        self._runner = runner or default_hermes_runner
        self._on_update = on_update
        self._active: DelegatedJob | None = None
        self.history: list[dict[str, Any]] = []

    @property
    def active_job(self) -> DelegatedJob | None:
        if self._active and self._active.status == "running" and not self._active.cancelled:
            return self._active
        return None

    async def ask(self, request: str) -> dict[str, Any]:
        cleaned = (request or "").strip()
        if not cleaned:
            return {"ok": False, "error": "No request provided."}
        if self.active_job is not None:
            return {
                "ok": False,
                "status": "busy",
                "job_id": self.active_job.job_id,
                "note": (
                    "A Hermes task is already running. Use steer_hermes to modify it or "
                    "wait for it to finish."
                ),
            }
        job_id = f"meze-{uuid.uuid4().hex[:8]}"
        job = DelegatedJob(job_id=job_id, requests=[cleaned])
        self._active = job
        job.task = asyncio.create_task(self._run_job(job, cleaned), name=f"meze-delegate:{job_id}")
        return {"ok": True, "status": "working", "job_id": job_id}

    async def steer(self, message: str) -> dict[str, Any]:
        cleaned = (message or "").strip()
        if not cleaned:
            return {"ok": False, "error": "No steering update provided."}
        job = self.active_job
        if job is None:
            return {"ok": False, "error": "No active task to steer; call ask_hermes instead."}
        job.requests.append(cleaned)
        old_task = job.task
        if old_task is not None and not old_task.done():
            old_task.cancel()
            try:
                await old_task
            except BaseException:
                pass
        combined = "\n".join(
            [f"Original request: {job.requests[0]}"]
            + [f"Update {idx}: {item}" for idx, item in enumerate(job.requests[1:], start=1)]
        )
        job.task = asyncio.create_task(self._run_job(job, combined), name=f"meze-steer:{job.job_id}")
        return {"ok": True, "status": "steered", "job_id": job.job_id}

    async def cancel(self) -> dict[str, Any]:
        job = self.active_job
        if job is None:
            return {"ok": True, "status": "idle"}
        job.cancelled = True
        job.status = "cancelled"
        if job.task is not None and not job.task.done():
            job.task.cancel()
            try:
                await job.task
            except BaseException:
                pass
        self._active = None
        if self._on_update:
            await self._on_update({"type": "delegation_cancelled", "job_id": job.job_id})
        return {"ok": True, "status": "cancelled", "job_id": job.job_id}

    async def close(self) -> None:
        if self._active and self._active.task and not self._active.task.done():
            self._active.cancelled = True
            self._active.task.cancel()
            try:
                await self._active.task
            except BaseException:
                pass
        self._active = None

    async def _run_job(self, job: DelegatedJob, prompt: str) -> None:
        try:
            result = await self._runner(prompt)
            if job.cancelled:
                return
            job.status = "done" if result.get("ok") else "error"
            job.summary = str(result.get("summary") or "Done.")[:1200]
            self.history.append(
                {
                    "job_id": job.job_id,
                    "status": job.status,
                    "summary": job.summary,
                    "finished_at": time.time(),
                }
            )
            if self._active is job:
                self._active = None
            if self._on_update:
                await self._on_update(
                    {
                        "type": "delegation_done",
                        "job_id": job.job_id,
                        "ok": bool(result.get("ok")),
                        "summary": job.summary,
                    }
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Delegated job %s failed: %s", job.job_id, exc)
            if job.cancelled:
                return
            job.status = "error"
            job.summary = f"Delegated task failed: {exc}"
            if self._active is job:
                self._active = None
            if self._on_update:
                await self._on_update(
                    {
                        "type": "delegation_done",
                        "job_id": job.job_id,
                        "ok": False,
                        "summary": job.summary,
                    }
                )
