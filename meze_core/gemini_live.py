"""Resilient Gemini Live BidiGenerateContent bridge for MEZE.

Features:
- ``contextWindowCompression`` (sliding window) to prevent context blowup on long sessions.
- ``sessionResumption`` handle tracking for transparent reconnect across server lifetime limits.
- Idle sleep watchdog to return to 0-token standby when the user stops speaking.
- Event-driven accessibility context notes (``turnComplete: False``) and on-demand ROI JPEG frames.
- Unified delegation tools (``ask_hermes``, ``steer_hermes``, ``cancel_hermes``) plus MEZE HUD
  visual tools (``capture_screen``, ``highlight_hud``, ``privacy_shield``, macros, desktop_action).
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from pathlib import Path
from typing import Any, Awaitable, Callable

import websockets

from .config import MezeConfig as KarenConfig, build_system_prompt

logger = logging.getLogger("meze.gemini_live")

GEMINI_LIVE_WS_BASE = (
    "wss://generativelanguage.googleapis.com/ws/"
    "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
)

ClientSendFn = Callable[[dict[str, Any]], Awaitable[None]]
ToolExecuteFn = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]

_VOICE_CUES_DIR = Path(__file__).resolve().parent / "static" / "voice_cues"
_VOICE_CUE_CACHE: dict[str, list[str]] = {}


def load_progress_cue_chunks(slug: str, chunk_bytes: int = 19200) -> list[str]:
    """Load a pre-synthesized 24kHz PCM16 Puck voice cue split into ~0.4s interruptible chunks."""
    if slug in _VOICE_CUE_CACHE:
        return _VOICE_CUE_CACHE[slug]
    p = _VOICE_CUES_DIR / f"{slug}.pcm"
    if not p.is_file():
        return []
    raw = p.read_bytes()
    # Align chunk boundary to 2-byte Int16 sample frame
    step = max(2, chunk_bytes - (chunk_bytes % 2))
    chunks = [base64.b64encode(raw[i : i + step]).decode("ascii") for i in range(0, len(raw), step)]
    _VOICE_CUE_CACHE[slug] = chunks
    return chunks


def gemini_tool_declarations() -> list[dict[str, Any]]:
    """Function declarations exposed to Gemini Live for MEZE + Hermes delegation."""
    return [
        {
            "functionDeclarations": [
                {
                    "name": "ask_hermes",
                    "description": (
                        "Delegate ONLY heavy background coding, multi-file source code edits, or headless server "
                        "scripts to Hermes. NEVER call ask_hermes for browser searches, clicking/typing on screen, "
                        "opening apps, or multi-step Mac UI operation — execute all UI and browser tasks directly "
                        "yourself using desktop_action and capture_screen!"
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "request": {
                                "type": "STRING",
                                "description": "Complete restated request with all constraints and details.",
                            }
                        },
                        "required": ["request"],
                    },
                },
                {
                    "name": "steer_hermes",
                    "description": "Redirect or refine the Hermes background task currently running.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "message": {
                                "type": "STRING",
                                "description": "Restated modification for the active task.",
                            }
                        },
                        "required": ["message"],
                    },
                },
                {
                    "name": "cancel_hermes",
                    "description": "Cancel the currently running Hermes background task.",
                    "parameters": {"type": "OBJECT", "properties": {}},
                },
                {
                    "name": "capture_screen",
                    "description": (
                        "Read and inspect the user's active screen/window right now! Returns live Apple Vision "
                        "Neural Engine OCR of every visible text line on screen plus clickable [id] UI elements "
                        "and sends a fresh Set-of-Mark JPEG frame. ALWAYS call this immediately whenever the user "
                        "asks what is on the screen, asks to read screen text, or before visual UI inspection."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "force": {
                                "type": "BOOLEAN",
                                "description": "Capture fresh OCR + frame even if unchanged (default true).",
                            }
                        },
                    },
                },
                {
                    "name": "highlight_hud",
                    "description": (
                        "Draw an E.D.I.T.H. targeting reticle and label on the user's screen over "
                        "exact coordinates from the active accessibility tree."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "x": {"type": "NUMBER"},
                            "y": {"type": "NUMBER"},
                            "width": {"type": "NUMBER"},
                            "height": {"type": "NUMBER"},
                            "label": {"type": "STRING"},
                            "duration": {"type": "NUMBER"},
                        },
                        "required": ["x", "y", "label"],
                    },
                },
                {
                    "name": "privacy_shield",
                    "description": (
                        "ONLY call when the user explicitly commands to lock or unlock PrivacyShield "
                        "(e.g. 'gizlilik kilidini aç/kapat'). Screen reading is ALREADY ON by default — "
                        "never call privacy_shield to read the screen; call capture_screen instead."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {"locked": {"type": "BOOLEAN"}},
                        "required": ["locked"],
                    },
                },
                {
                    "name": "desktop_action",
                    "description": (
                        "Control the connected Mac at Skydive speed (<0.5s). Use `batch` with `steps_json` for "
                        "fast known sequences (e.g. open_app + shortcut + type_text + enter), or single actions "
                        "(`open_app`, `act_element`, `click_point`, `double_click`, `right_click`, `scroll`, "
                        "`type_text`, `shortcut`, `ocr`, `ax_tree`) when adapting to `after_elements`. "
                        "`act_element`, `click_point`, `double_click`, `right_click`, and `move` accept either "
                        "`id` (from `[id]`) OR explicit `x`, `y` coordinates."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "action": {
                                "type": "STRING",
                                "enum": [
                                    "open_app",
                                    "ax_tree",
                                    "ocr",
                                    "act_element",
                                    "click_point",
                                    "double_click",
                                    "right_click",
                                    "move",
                                    "drag",
                                    "scroll",
                                    "type_text",
                                    "shortcut",
                                    "wait_settled",
                                    "batch",
                                ],
                            },
                            "app_name": {"type": "STRING"},
                            "id": {"type": "INTEGER"},
                            "op": {"type": "STRING"},
                            "value": {"type": "STRING"},
                            "text": {"type": "STRING"},
                            "shortcut": {"type": "STRING"},
                            "steps_json": {
                                "type": "STRING",
                                "description": "JSON array of step objects for `batch`, e.g. [{\"action\":\"open_app\",\"app_name\":\"Finder\"},{\"action\":\"shortcut\",\"shortcut\":\"cmd+f\"},{\"action\":\"type_text\",\"text\":\"pasaport\"}]",
                            },
                            "x": {"type": "NUMBER"},
                            "y": {"type": "NUMBER"},
                            "x1": {"type": "NUMBER"},
                            "y1": {"type": "NUMBER"},
                            "x2": {"type": "NUMBER"},
                            "y2": {"type": "NUMBER"},
                            "dy": {"type": "INTEGER"},
                            "dx": {"type": "INTEGER"},
                            "confirmed": {"type": "BOOLEAN"},
                        },
                        "required": ["action"],
                    },
                },
                {
                    "name": "smart_home",
                    "description": (
                        "Control or query Home Assistant devices and scenes (`action`: `status`, `get_state`, "
                        "`call_service` with `domain`, `service`, `entity_id`, and optional `service_data`)."
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "action": {"type": "STRING", "enum": ["status", "get_state", "call_service"]},
                            "domain": {"type": "STRING"},
                            "service": {"type": "STRING"},
                            "entity_id": {"type": "STRING"},
                        },
                        "required": ["action"],
                    },
                },
                {
                    "name": "system_health",
                    "description": "Inspect MEZE Self-Healing status, incident logs, or trigger active recovery (`action='heal'`).",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "action": {"type": "STRING", "enum": ["status", "incidents", "heal"]},
                            "device": {"type": "STRING"},
                        },
                        "required": ["action"],
                    },
                },
                {
                    "name": "macro_run",
                    "description": "Execute a saved zero-token deterministic macro by name or trigger.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {"query": {"type": "STRING"}},
                        "required": ["query"],
                    },
                },
                {
                    "name": "macro_list",
                    "description": "List saved zero-token MEZE macros.",
                    "parameters": {"type": "OBJECT", "properties": {}},
                },
                {
                    "name": "macro_save",
                    "description": "Save a repeatable deterministic macro for zero-token execution.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "name": {"type": "STRING"},
                            "triggers": {"type": "ARRAY", "items": {"type": "STRING"}},
                            "steps_json": {"type": "STRING"},
                            "description": {"type": "STRING"},
                        },
                        "required": ["name", "triggers", "steps_json"],
                    },
                },
            ]
        }
    ]


def _thinking_config_for_model(model: str, thinking_level: str) -> dict[str, Any] | None:
    """Return the model-appropriate fast thinkingConfig for Gemini Live BidiGenerateContent."""
    lvl = (thinking_level or "").strip().upper()
    if lvl in ("", "OFF", "NONE"):
        return None
    norm = model.strip().lower()
    if norm.startswith("models/"):
        norm = norm[len("models/") :]
    # gemini-3.8-live has built-in interleaved reasoning and rejects explicit thinkingConfig
    if norm == "gemini-3.8-live":
        return None
    # Gemini 2.5 native-audio models use integer thinkingBudget
    if norm.startswith("gemini-2.5"):
        budget_map = {"MINIMAL": 0, "LOW": 384, "MEDIUM": 1024, "HIGH": 2048}
        budget = budget_map.get(lvl, 384)
        return {"thinkingBudget": budget, "includeThoughts": budget > 0}
    # Gemini 3.1 Flash Live & Gemini 3.8 Live Extended Thinking use thinkingLevel
    return {"thinkingLevel": lvl, "includeThoughts": True}


def build_setup_payload(
    cfg: KarenConfig,
    *,
    model: str,
    context_brief: str = "",
    resume_handle: str = "",
    include_thinking: bool = True,
) -> dict[str, Any]:
    """Construct the ``setup`` message for Gemini Live BidiGenerateContent."""
    sys_text = build_system_prompt(cfg.persona_name, cfg.language)
    if context_brief.strip():
        sys_text = f"{sys_text}\n\n[Initial environment context]\n{context_brief.strip()[:2200]}"

    norm_model = cfg.normalized_live_model(model)
    gen_cfg: dict[str, Any] = {
        "responseModalities": ["AUDIO"],
        "speechConfig": {
            "voiceConfig": {
                "prebuiltVoiceConfig": {"voiceName": cfg.voice_name}
            }
        },
    }
    if include_thinking:
        tcfg = _thinking_config_for_model(norm_model, cfg.thinking_level)
        if tcfg is not None:
            gen_cfg["thinkingConfig"] = tcfg

    tools = gemini_tool_declarations()
    # Gemini 3.8 Live defaults to NON_BLOCKING async tool calls unless `behavior: "BLOCKING"` is declared;
    # setting BLOCKING ensures 3.8-live waits for our <150ms Skydive/RM-OS result before speaking!
    if "gemini-3.8-live" in norm_model.lower() and "extended-thinking" not in norm_model.lower():
        tools = [
            {
                "functionDeclarations": [
                    {**fn, "behavior": "BLOCKING"} for fn in grp.get("functionDeclarations", [])
                ]
            }
            for grp in tools
        ]

    setup: dict[str, Any] = {
        "model": norm_model,
        "generationConfig": gen_cfg,
        "systemInstruction": {"parts": [{"text": sys_text}]},
        "tools": tools,
        "inputAudioTranscription": {},
        "outputAudioTranscription": {},
        "contextWindowCompression": {"slidingWindow": {}},
        "sessionResumption": {"handle": resume_handle} if resume_handle else {},
    }
    return {"setup": setup}


class GeminiLiveBridge:
    """Manages one full-duplex Gemini Live WebSocket session for a connected MEZE client."""

    def __init__(
        self,
        cfg: KarenConfig,
        *,
        send_to_client: ClientSendFn,
        execute_tool: ToolExecuteFn,
        initial_context: str = "",
        ws_connect: Any = None,
        is_delegation_active: Callable[[], bool] | None = None,
        on_incident: Callable[[dict[str, Any]], None] | None = None,
        progress_first_delay_s: float = 8.0,
    ) -> None:
        self.cfg = cfg
        self.send_to_client = send_to_client
        self.execute_tool = execute_tool
        self.initial_context = initial_context
        self._ws_connect = ws_connect or websockets.connect
        self._is_delegation_active = is_delegation_active or (lambda: False)
        self._on_incident = on_incident
        self._progress_first_delay_s = progress_first_delay_s
        self._ws: Any = None
        self._recv_task: asyncio.Task[None] | None = None
        self._idle_task: asyncio.Task[None] | None = None
        self._progress_task: asyncio.Task[None] | None = None
        self._tool_tasks: set[asyncio.Task[None]] = set()
        self.active_model: str = cfg.normalized_live_model()
        self.resume_handle: str = ""
        self._last_activity: float = time.monotonic()
        self._last_tool_at: float = 0.0
        self._pending_turn_since: float = 0.0
        self._last_step_progress_at: float = 0.0
        self._progress_stage: int = 0
        self._stall_nudged: bool = False
        self._turn_user_chunks: list[str] = []
        self.last_user_transcript: str = ""
        self._turn_had_response: bool = False
        self._turn_tools_called: list[str] = []
        self._empty_turn_retried: bool = False
        self._closed = False
        self._reconnecting = False

    @property
    def is_running_tools(self) -> bool:
        return bool(self._tool_tasks) or (time.monotonic() - self._last_tool_at) < 2.4

    def touch_activity(self) -> None:
        self._last_activity = time.monotonic()

    def _emit_incident(
        self,
        category: str,
        error: str,
        *,
        severity: str = "error",
        heal_attempted: bool = False,
        healed: bool = False,
        heal_detail: str = "",
        elapsed_ms: float = 0.0,
    ) -> None:
        if self._on_incident is None:
            return
        user_txt = "".join(self._turn_user_chunks).strip() or self.last_user_transcript
        try:
            self._on_incident(
                {
                    "category": category,
                    "error": error,
                    "severity": severity,
                    "user_transcript": user_txt,
                    "model": self.active_model,
                    "args": {"tools_called": list(self._turn_tools_called[-8:])} if self._turn_tools_called else {},
                    "heal_attempted": heal_attempted,
                    "healed": healed,
                    "heal_detail": heal_detail,
                    "elapsed_ms": elapsed_ms,
                }
            )
        except Exception as exc:
            logger.debug("Incident callback failed: %s", exc)

    def _begin_pending_turn(self, *, reset_transcript: bool = False) -> None:
        now = time.monotonic()
        if self._pending_turn_since <= 0.0:
            self._pending_turn_since = now
            self._progress_stage = 0
            self._stall_nudged = False
            self._turn_had_response = False
            self._turn_tools_called.clear()
            self._empty_turn_retried = False
            if reset_transcript:
                self._turn_user_chunks.clear()
        self._last_step_progress_at = now

    def _clear_pending_turn(self) -> None:
        self._pending_turn_since = 0.0
        self._last_step_progress_at = 0.0
        self._progress_stage = 0
        self._stall_nudged = False

    async def start(self, *, resume_handle: str = "") -> str:
        api_key = self.cfg.gemini_api_key()
        if not api_key:
            raise RuntimeError(
                "GEMINI_API_KEY is not configured in Hermes. Add it via `hermes setup` or "
                "Settings -> Providers -> API keys."
            )

        url = f"{GEMINI_LIVE_WS_BASE}?key={api_key}"
        last_err: Exception | None = None
        handle = resume_handle or self.resume_handle

        for model in self.cfg.candidate_models():
            for try_thinking in (True, False):
                if not try_thinking and _thinking_config_for_model(model, self.cfg.thinking_level) is None:
                    break
                try:
                    ws = await self._ws_connect(
                        url,
                        open_timeout=10,
                        ping_interval=20,
                        ping_timeout=20,
                        max_size=16 * 1024 * 1024,
                    )
                    payload = build_setup_payload(
                        self.cfg,
                        model=model,
                        context_brief=self.initial_context,
                        resume_handle=handle,
                        include_thinking=try_thinking,
                    )
                    await ws.send(json.dumps(payload))
                    raw = await asyncio.wait_for(ws.recv(), timeout=10)
                    if isinstance(raw, bytes):
                        raw = raw.decode("utf-8", errors="ignore")
                    parsed = json.loads(raw)
                    if "setupComplete" in parsed:
                        self._ws = ws
                        self.active_model = model
                        self._closed = False
                        self.touch_activity()
                        self._recv_task = asyncio.create_task(self._receive_loop(), name="meze-gemini-recv")
                        if self._progress_task is None:
                            self._progress_task = asyncio.create_task(self._progress_watchdog(), name="meze-progress-watch")
                        if self.cfg.idle_sleep_seconds > 0 and self._idle_task is None:
                            self._idle_task = asyncio.create_task(self._idle_watchdog(), name="meze-idle-watch")
                        await self.send_to_client(
                            {
                                "type": "ready",
                                "model": model,
                                "thinking_level": self.cfg.thinking_level if try_thinking else "DEFAULT",
                                "voice": self.cfg.voice_name,
                                "persona": self.cfg.persona_name,
                                "resumed": bool(handle),
                            }
                        )
                        return model
                    await ws.close()
                    last_err = RuntimeError(f"Unexpected Gemini Live setup response: {raw[:200]}")
                except Exception as exc:
                    last_err = exc
                    logger.warning("Gemini Live model %s (thinking=%s) unavailable: %s", model, try_thinking, exc)
                    continue

        raise RuntimeError(f"Could not open Gemini Live session: {last_err}")

    async def send_audio_pcm16(self, base64_pcm: str, sample_rate: int = 16000) -> None:
        if not self._ws or self._closed or not base64_pcm:
            return
        self.touch_activity()
        await self._ws.send(
            json.dumps(
                {
                    "realtimeInput": {
                        "audio": {
                            "mimeType": f"audio/pcm;rate={sample_rate}",
                            "data": base64_pcm,
                        }
                    }
                }
            )
        )

    async def send_audio_stream_end(self) -> None:
        """Signal end-of-utterance to Gemini Live so it replies immediately instead of hanging."""
        if not self._ws or self._closed:
            return
        self.touch_activity()
        self._begin_pending_turn()
        await self._ws.send(json.dumps({"realtimeInput": {"audioStreamEnd": True}}))

    async def send_video_jpeg(self, base64_jpeg: str) -> None:
        if not self._ws or self._closed or not base64_jpeg:
            return
        self.touch_activity()
        await self._ws.send(
            json.dumps(
                {
                    "realtimeInput": {
                        "video": {
                            "mimeType": "image/jpeg",
                            "data": base64_jpeg,
                        }
                    }
                }
            )
        )

    async def send_text_turn(self, text: str, *, end_of_turn: bool = True, mark_pending: bool = True) -> None:
        if not self._ws or self._closed or not text:
            return
        self.touch_activity()
        if end_of_turn and mark_pending:
            self._turn_user_chunks = [text]
            self.last_user_transcript = text[:400]
            self._begin_pending_turn()
        await self._ws.send(
            json.dumps(
                {
                    "clientContent": {
                        "turns": [{"role": "user", "parts": [{"text": text}]}],
                        "turnComplete": end_of_turn,
                    }
                }
            )
        )

    async def send_silent_note(self, text: str) -> None:
        """Inject silent context or task-status note without triggering a spoken turn."""
        if not self._ws or self._closed or not text:
            return
        await self._ws.send(
            json.dumps(
                {
                    "clientContent": {
                        "turns": [{"role": "user", "parts": [{"text": text[:2800]}]}],
                        "turnComplete": False,
                    }
                }
            )
        )

    async def speak_result(self, text: str) -> None:
        """Ask the live voice to speak a completed Hermes result or urgent alert."""
        if not self._ws or self._closed or not text:
            return
        self.touch_activity()
        await self.send_text_turn(f"[Task result] {text[:1200]}", end_of_turn=True)

    async def _progress_watchdog(self) -> None:
        """Speak natural Puck progress cues ('Düşünüyorum, çok az daha bekler misin?') on long operations
        without interrupting Gemini's active reasoning, and auto-recover if upstream ever stalls."""
        try:
            while not self._closed:
                await asyncio.sleep(0.45)
                if self._pending_turn_since <= 0.0:
                    continue
                now = time.monotonic()
                elapsed = now - self._pending_turn_since
                since_step = now - self._last_step_progress_at
                tools_busy = bool(self._tool_tasks) or self._is_delegation_active()

                # Stage 1 (~3.8s): "Düşünüyorum, çok az daha bekler misin?"
                if self._progress_first_delay_s > 0 and elapsed >= self._progress_first_delay_s and self._progress_stage < 1:
                    self._progress_stage = 1
                    await self._emit_progress_cue("thinking_wait", "Düşünüyorum, az bekler misin?")
                # Stage 2 (~12.0s): "Hâlâ üzerinde çalışıyorum, çok az kaldı."
                elif self._progress_first_delay_s > 0 and elapsed >= max(11.5, self._progress_first_delay_s * 3.0) and self._progress_stage < 2:
                    self._progress_stage = 2
                    await self._emit_progress_cue("still_working", "Hâlâ çalışıyorum, az kaldı")
                # Stage 3 (~22.0s): "İşlem biraz uzun sürdü ama devam ediyorum, az daha bekle."
                elif self._progress_first_delay_s > 0 and elapsed >= max(21.5, self._progress_first_delay_s * 5.5) and self._progress_stage < 3:
                    self._progress_stage = 3
                    await self._emit_progress_cue("long_task", "Devam ediyorum, az kaldı")

                # Auto-recovery if Gemini Live silently stalls >12.5s with no active local/Hermes tool running
                if not tools_busy and since_step >= 12.5:
                    if not self._stall_nudged and self._ws and not self._closed:
                        self._stall_nudged = True
                        self._last_step_progress_at = now
                        logger.warning("Gemini Live stalled %.1fs after turn/tool; sending continuation nudge.", since_step)
                        self._emit_incident(
                            "unanswered_turn",
                            f"Gemini Live stalled {since_step:.1f}s without spoken answer; sent auto-continuation nudge",
                            severity="warn",
                            heal_attempted=True,
                            healed=False,
                            heal_detail="sent_continuation_nudge_12.5s",
                            elapsed_ms=elapsed * 1000.0,
                        )
                        await self.send_text_turn(
                            "[System: İşlemi tamamla veya şu anki sonucu tek kısa Türkçe cümleyle kullanıcıya söyle.]",
                            end_of_turn=True,
                            mark_pending=False,
                        )
                    elif self._stall_nudged and since_step >= 11.0:
                        logger.warning("Gemini Live unresponsive after continuation nudge; releasing client cleanly.")
                        self._emit_incident(
                            "unanswered_turn",
                            f"Gemini Live remained silent {elapsed:.1f}s total even after continuation nudge; released turn",
                            severity="error",
                            heal_attempted=True,
                            healed=False,
                            heal_detail="forced_turn_release_after_nudge",
                            elapsed_ms=elapsed * 1000.0,
                        )
                        self._clear_pending_turn()
                        await self.send_to_client({"type": "turn_complete", "recovered": True})
        except asyncio.CancelledError:
            pass

    async def _emit_progress_cue(self, slug: str, label: str) -> None:
        chunks = load_progress_cue_chunks(slug)
        await self.send_to_client(
            {
                "type": "progress_audio",
                "cue": slug,
                "label": label,
                "chunks": chunks,
            }
        )

    async def _idle_watchdog(self) -> None:
        try:
            while not self._closed:
                await asyncio.sleep(5.0)
                if self.cfg.idle_sleep_seconds <= 0:
                    continue
                idle_for = time.monotonic() - self._last_activity
                if idle_for >= self.cfg.idle_sleep_seconds:
                    await self.send_to_client(
                        {
                            "type": "idle_sleep",
                            "idle_seconds": int(idle_for),
                            "message": "Returning to 0-token standby after silence.",
                        }
                    )
                    await self.close()
                    return
        except asyncio.CancelledError:
            pass

    async def _receive_loop(self) -> None:
        try:
            async for raw in self._ws:
                if isinstance(raw, bytes):
                    raw = raw.decode("utf-8", errors="ignore")
                msg = json.loads(raw)

                # Capture session resumption handle for seamless reconnects
                resumption = msg.get("sessionResumptionUpdate")
                if isinstance(resumption, dict) and resumption.get("newHandle"):
                    self.resume_handle = str(resumption["newHandle"])

                # Graceful goAway notice before server disconnects
                if "goAway" in msg and self.resume_handle and not self._reconnecting:
                    asyncio.create_task(self._resume_connection(), name="meze-gemini-resume")

                sc = msg.get("serverContent")
                if sc:
                    self.touch_activity()
                    was_interrupted = bool(sc.get("interrupted"))
                    if was_interrupted:
                        self._turn_user_chunks.clear()
                        await self.send_to_client({"type": "barge_in"})
                    in_tr = sc.get("inputTranscription")
                    if in_tr and in_tr.get("text"):
                        chunk_txt = str(in_tr["text"])
                        if self._turn_had_response and self._pending_turn_since <= 0.0:
                            self._turn_user_chunks.clear()
                            self._turn_had_response = False
                        self._turn_user_chunks.append(chunk_txt)
                        joined = "".join(self._turn_user_chunks).strip()
                        if joined:
                            self.last_user_transcript = joined[:400]
                        await self.send_to_client(
                            {"type": "transcript", "role": "user", "text": chunk_txt}
                        )
                    out_tr = sc.get("outputTranscription")
                    if out_tr and out_tr.get("text"):
                        self._turn_had_response = True
                        await self.send_to_client(
                            {"type": "transcript", "role": "karen", "text": out_tr["text"]}
                        )
                    mt = sc.get("modelTurn") or {}
                    for part in mt.get("parts") or []:
                        inline = part.get("inlineData")
                        if inline and inline.get("data"):
                            if self._stall_nudged or self._empty_turn_retried:
                                self._emit_incident(
                                    "self_heal",
                                    "Recovered spoken answer after unanswered-turn self-heal prompt",
                                    severity="info",
                                    heal_attempted=True,
                                    healed=True,
                                    heal_detail="recovered_spoken_audio",
                                )
                            self._turn_had_response = True
                            # Real spoken answer started -> stop any further progress cues for this turn!
                            self._clear_pending_turn()
                            await self.send_to_client(
                                {
                                    "type": "audio",
                                    "mimeType": inline.get("mimeType", "audio/pcm;rate=24000"),
                                    "data": inline["data"],
                                }
                            )
                        elif part.get("thought"):
                            self._last_step_progress_at = time.monotonic()
                            await self.send_to_client(
                                {"type": "thinking", "text": str(part.get("text") or "")[:160]}
                            )
                        elif part.get("text"):
                            self._turn_had_response = True
                            await self.send_to_client({"type": "text", "text": part["text"]})
                    istatus = str(sc.get("interactionStatus") or sc.get("interaction_status") or "").upper()
                    if sc.get("turnComplete") and istatus != "IN_PROGRESS":
                        user_said = "".join(self._turn_user_chunks).strip()
                        if (
                            not was_interrupted
                            and not self._turn_had_response
                            and not self._tool_tasks
                            and not self._is_delegation_active()
                            and len(user_said) >= 2
                        ):
                            if not self._empty_turn_retried and self._ws and not self._closed:
                                self._begin_pending_turn()
                                self._empty_turn_retried = True
                                self._emit_incident(
                                    "unanswered_turn",
                                    "Gemini Live emitted empty turnComplete with 0 audio/text; auto-retrying response",
                                    severity="warn",
                                    heal_attempted=True,
                                    healed=False,
                                    heal_detail="auto_retry_empty_turn_complete",
                                )
                                await self.send_text_turn(
                                    f"[System: Kullanıcının az önceki komutu yanıtsız kaldı (\"{user_said[:160]}\"). Gerekiyorsa aracı çalıştır ve tek kısa Türkçe cümleyle yanıtla.]",
                                    end_of_turn=True,
                                    mark_pending=False,
                                )
                                continue
                            self._emit_incident(
                                "unanswered_turn",
                                "Gemini Live finished turn with 0 audio/text even after auto-retry",
                                severity="error",
                                heal_attempted=True,
                                healed=False,
                                heal_detail="empty_turn_retry_exhausted",
                            )
                        if not self._tool_tasks and not self._is_delegation_active():
                            self._clear_pending_turn()
                            self._turn_user_chunks.clear()
                        await self.send_to_client({"type": "turn_complete"})

                tc = msg.get("toolCall")
                if tc:
                    self.touch_activity()
                    self._begin_pending_turn()
                    for fn in tc.get("functionCalls") or []:
                        fn_name = str(fn.get("name") or "")
                        if fn_name:
                            self._turn_tools_called.append(fn_name)
                    task = asyncio.create_task(self._handle_tool_call(tc), name="meze-tool-call")
                    self._tool_tasks.add(task)
                    task.add_done_callback(self._tool_tasks.discard)
        except asyncio.CancelledError:
            pass
        except websockets.ConnectionClosed as exc:
            will_resume = bool(not self._closed and self.resume_handle and not self._reconnecting)
            if not self._closed:
                self._emit_incident(
                    "upstream_error",
                    f"Gemini Live WebSocket closed unexpectedly (code={getattr(exc, 'code', '?')})",
                    severity="warn" if will_resume else "error",
                    heal_attempted=will_resume,
                    healed=False,
                    heal_detail="session_resumption" if will_resume else "no_resume_handle",
                )
            if will_resume:
                await self._resume_connection()
            elif not self._closed:
                await self.send_to_client({"type": "disconnected", "reason": "upstream_closed"})
        except Exception as exc:
            logger.exception("Gemini Live receive loop error: %s", exc)
            if not self._closed:
                self._emit_incident(
                    "upstream_error",
                    f"Gemini Live receive loop exception: {exc}",
                    severity="error",
                    heal_attempted=False,
                    healed=False,
                )
                await self.send_to_client({"type": "error", "error": str(exc)})

    async def _resume_connection(self) -> None:
        if self._reconnecting or self._closed:
            return
        self._reconnecting = True
        try:
            old_ws = self._ws
            self._ws = None
            if old_ws is not None:
                try:
                    await old_ws.close()
                except Exception:
                    pass
            await self.start(resume_handle=self.resume_handle)
        except Exception as exc:
            logger.warning("Gemini Live session resumption failed: %s", exc)
            await self.send_to_client({"type": "disconnected", "reason": str(exc)})
        finally:
            self._reconnecting = False

    async def _handle_tool_call(self, tool_call: dict[str, Any]) -> None:
        self._last_tool_at = time.monotonic()
        responses: list[dict[str, Any]] = []
        for fn in tool_call.get("functionCalls") or []:
            call_id = str(fn.get("id") or "")
            name = str(fn.get("name") or "")
            args = fn.get("args") if isinstance(fn.get("args"), dict) else {}
            await self.send_to_client({"type": "tool_start", "name": name, "args": args})
            result = await self.execute_tool(name, args)
            self._last_tool_at = time.monotonic()
            await self.send_to_client({"type": "tool_done", "name": name, "result": result})
            responses.append({"id": call_id, "name": name, "response": {"result": result}})

        if self._ws and not self._closed and responses:
            now = time.monotonic()
            self._last_tool_at = now
            self._last_step_progress_at = now
            self._stall_nudged = False
            await self._ws.send(json.dumps({"toolResponse": {"functionResponses": responses}}))

    async def close(self) -> None:
        if not self._closed and self._pending_turn_since > 0.0 and not self._turn_had_response:
            elapsed = time.monotonic() - self._pending_turn_since
            if elapsed >= 1.5 and ("".join(self._turn_user_chunks).strip() or self._turn_tools_called):
                self._emit_incident(
                    "unanswered_turn",
                    f"Session closed while awaiting answer ({elapsed:.1f}s elapsed)",
                    severity="warn",
                    heal_attempted=False,
                    healed=False,
                    elapsed_ms=elapsed * 1000.0,
                )
        self._closed = True
        self._clear_pending_turn()
        for task in list(self._tool_tasks):
            task.cancel()
        if self._progress_task and self._progress_task is not asyncio.current_task():
            self._progress_task.cancel()
            try:
                await self._progress_task
            except BaseException:
                pass
        self._progress_task = None
        if self._idle_task and self._idle_task is not asyncio.current_task():
            self._idle_task.cancel()
            try:
                await self._idle_task
            except BaseException:
                pass
        self._idle_task = None
        if self._recv_task and self._recv_task is not asyncio.current_task():
            self._recv_task.cancel()
            try:
                await self._recv_task
            except BaseException:
                pass
        self._recv_task = None
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:
                pass
            self._ws = None
