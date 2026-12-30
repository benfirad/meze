"""MEZE Universal Multi-AI Provider Router & Sub-Second Echo / Hybrid Voice Brain.

Allows switching MEZE's active AI provider and model live from the Control Panel
(persisted in ``ai_config.json`` without storing any raw API keys on disk):
- ``gemini_live``: Native sub-second BidiGenerateContent duplex voice (`gemini-3.8-live`, `gemini-3.1-flash-live-preview`, `gemini-2.5-flash-native-audio-latest`)
- ``hybrid_universal``: Universal STT -> ANY Chat LLM (Claude, OpenAI, Gemini, Mistral, DeepSeek, OpenRouter, Local Ollama) -> 24kHz TTS
- Reasoning & Echo Show 5 Brain providers:
  * ``gemini``: Direct Google Gemini REST API (`gemini-2.5-flash`, `gemini-2.5-pro`)
  * ``antigravity``: Local OpenAI-compatible bridge (`127.0.0.1:8765/v1` — `claude-sonnet-5-5-high`, `claude-opus-5-5`, `gemini-3.8-flash-high`, `gemini-4-argon-high`)
  * ``openai``: Official OpenAI API (`gpt-4.1`, `gpt-4o`, `gpt-4o-mini`)
  * ``anthropic``: Official Anthropic Messages API (`claude-sonnet-4-5`, `claude-opus-4-5`)
  * ``mistral``: Official Mistral API (`mistral-large-latest`, `mistral-small-latest`)
  * ``ollama``: Local Ollama OpenAI API (`http://127.0.0.1:11434/v1` — zero cloud tokens)
  * ``custom_openai``: Any OpenAI-compatible endpoint (OpenRouter, Groq, DeepSeek, vLLM, LM Studio)

The ``auto_failover`` chain is quota-aware: when a provider fails with a subscription-wide
quota error (HTTP 429 / ``RESOURCE_EXHAUSTED``), its remaining models are skipped and the
router jumps straight to the next provider tier (e.g. Antigravity local bridge ->
Mistral direct API via ``MISTRAL_API_KEY``).

Secrets are resolved strictly via Hermes ``agent.secret_scope.get_secret`` (or process env in standalone mode),
never reading ``.env`` files directly.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from .config import get_scoped_secret, resolve_gemini_api_key

logger = logging.getLogger("karen.ai_providers")

PROVIDER_CATALOG: list[dict[str, Any]] = [
    {
        "id": "gemini",
        "label": "Google Gemini (Direct API)",
        "key_env": "GEMINI_API_KEY",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "models": ["gemini-2.5-flash", "gemini-2.5-pro"],
    },
    {
        "id": "antigravity",
        "label": "Antigravity Local Bridge (Claude & Gemini)",
        "key_env": "",
        "base_url": "http://127.0.0.1:8765/v1",
        "models": [
            "gemini-3.8-flash-high",
            "claude-sonnet-5-5-high",
            "claude-opus-5-5",
            "claude-opus-5-5-high",
            "gemini-4-argon-high",
        ],
    },
    {
        "id": "openai",
        "label": "OpenAI",
        "key_env": "OPENAI_API_KEY",
        "base_url": "https://api.openai.com/v1",
        "models": ["gpt-4.1", "gpt-4o", "gpt-4o-mini"],
    },
    {
        "id": "anthropic",
        "label": "Anthropic Claude (Direct API)",
        "key_env": "ANTHROPIC_API_KEY",
        "base_url": "https://api.anthropic.com/v1",
        "models": ["claude-sonnet-4-5", "claude-opus-4-5", "claude-3-5-haiku-latest"],
    },
    {
        "id": "mistral",
        "label": "Mistral AI",
        "key_env": "MISTRAL_API_KEY",
        "base_url": "https://api.mistral.ai/v1",
        "models": ["mistral-large-latest", "mistral-small-latest"],
    },
    {
        "id": "ollama",
        "label": "Ollama (Local / Offline)",
        "key_env": "",
        "base_url": "http://127.0.0.1:11434/v1",
        "models": ["qwen2.5:7b", "llama3.2", "gemma3:12b", "deepseek-r1:8b"],
    },
    {
        "id": "custom_openai",
        "label": "Custom OpenAI-Compatible (OpenRouter / Groq / DeepSeek / LM Studio)",
        "key_env": "OPENROUTER_API_KEY",
        "base_url": "https://openrouter.ai/api/v1",
        "models": ["anthropic/claude-sonnet-4.5", "openai/gpt-4.1", "deepseek/deepseek-chat"],
    },
]

LIVE_VOICE_CATALOG: list[dict[str, Any]] = [
    {
        "id": "gemini_live",
        "label": "Gemini Live Native Duplex (<0.8s Ultra-Low Latency)",
        "models": [
            "gemini-3.8-live",
            "gemini-3.1-flash-live-preview",
            "gemini-2.5-flash-native-audio-latest",
        ],
        "voices": ["Puck", "Aoede", "Charon", "Fenrir", "Kore"],
    },
    {
        "id": "hybrid_universal",
        "label": "Universal Hybrid Voice (Use Selected Brain AI: Claude / GPT / Ollama / Mistral)",
        "models": ["follow-brain-model"],
        "voices": ["Puck", "Aoede", "Charon", "Fenrir", "Kore"],
    },
]


def resolve_secret_by_name(env_name: str) -> str:
    """Resolve an API key strictly through Hermes ``agent.secret_scope.get_secret``."""
    name = (env_name or "").strip()
    if not name:
        return ""
    if name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        return resolve_gemini_api_key()
    return get_scoped_secret(name)


_QUOTA_RE = re.compile(r"quota|429|RESOURCE_EXHAUSTED|rate.?limit", re.IGNORECASE)


def _is_quota_error(exc: BaseException) -> bool:
    """True for subscription-wide quota/rate-limit failures where retrying another model of the same provider is pointless."""
    if isinstance(exc, urllib.error.HTTPError) and exc.code == 429:
        return True
    return bool(_QUOTA_RE.search(str(exc)))


class AIRouter:
    """Thread-safe persistent Multi-AI configuration and execution router."""

    def __init__(
        self,
        config_path: Path,
        *,
        default_live_model: str = "gemini-3.8-live",
        default_voice: str = "Puck",
        default_thinking: str = "OFF",
    ) -> None:
        self._lock = threading.RLock()
        self.config_path = Path(config_path)
        self._echo_after_cache: dict[str, tuple[float, str]] = {}
        self._state: dict[str, Any] = {
            "live_mode": "gemini_live",
            "live_model": default_live_model,
            "voice_name": default_voice,
            "thinking_level": default_thinking,
            "brain_provider": "gemini",
            "brain_model": "gemini-2.5-flash",
            "custom_base_url": "https://openrouter.ai/api/v1",
            "custom_api_key_env": "OPENROUTER_API_KEY",
            "echo_fast_reflex": True,
            "auto_failover": True,
        }
        self._load()

    def _load(self) -> None:
        if not self.config_path.is_file():
            return
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for k in self._state:
                    if k in raw and raw[k] is not None:
                        self._state[k] = raw[k]
        except Exception as exc:
            logger.warning("Could not load AI config %s: %s", self.config_path, exc)

    def _save(self) -> None:
        try:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.config_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self._state, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.config_path)
        except OSError as exc:
            logger.warning("Could not save AI config %s: %s", self.config_path, exc)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            cur = dict(self._state)
        avail: dict[str, bool] = {}
        for p in PROVIDER_CATALOG:
            pid = p["id"]
            kenv = p["key_env"]
            if pid == "custom_openai":
                kenv = str(cur.get("custom_api_key_env") or "")
            avail[pid] = True if not kenv else bool(resolve_secret_by_name(kenv))
        return {
            **cur,
            "provider_availability": avail,
            "providers": PROVIDER_CATALOG,
            "live_engines": LIVE_VOICE_CATALOG,
        }

    def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        allowed_providers = {p["id"] for p in PROVIDER_CATALOG}
        allowed_live_modes = {e["id"] for e in LIVE_VOICE_CATALOG}
        with self._lock:
            if "live_mode" in patch and str(patch["live_mode"]) in allowed_live_modes:
                self._state["live_mode"] = str(patch["live_mode"])
            if "live_model" in patch and str(patch["live_model"]).strip():
                self._state["live_model"] = str(patch["live_model"]).strip()[:120]
            if "voice_name" in patch and str(patch["voice_name"]).strip():
                self._state["voice_name"] = str(patch["voice_name"]).strip()[:40]
            if "thinking_level" in patch and str(patch["thinking_level"]).strip().upper() in ("OFF", "MINIMAL", "LOW", "MEDIUM", "HIGH"):
                self._state["thinking_level"] = str(patch["thinking_level"]).strip().upper()
            if "brain_provider" in patch and str(patch["brain_provider"]) in allowed_providers:
                self._state["brain_provider"] = str(patch["brain_provider"])
            if "brain_model" in patch and str(patch["brain_model"]).strip():
                self._state["brain_model"] = str(patch["brain_model"]).strip()[:120]
            if "custom_base_url" in patch:
                url = str(patch["custom_base_url"] or "").strip()[:260]
                if url.startswith(("http://", "https://")):
                    self._state["custom_base_url"] = url.rstrip("/")
            if "custom_api_key_env" in patch:
                env_n = re.sub(r"[^A-Za-z0-9_]", "", str(patch["custom_api_key_env"] or ""))[:64]
                self._state["custom_api_key_env"] = env_n
            if "echo_fast_reflex" in patch:
                self._state["echo_fast_reflex"] = bool(patch["echo_fast_reflex"])
            if "auto_failover" in patch:
                self._state["auto_failover"] = bool(patch["auto_failover"])
            self._save()
        return self.snapshot()

    # --- Direct Provider Chat Completion Calls (stdlib urllib, 0 extra deps) ------------------

    def _call_gemini(self, system_prompt: str, user_prompt: str, model: str, timeout: float = 14.0, json_mode: bool = False) -> str:
        key = resolve_gemini_api_key()
        if not key:
            raise RuntimeError("GEMINI_API_KEY missing")
        clean_model = model.replace("models/", "").strip() or "gemini-2.5-flash"
        if "live" in clean_model or "native-audio" in clean_model:
            clean_model = "gemini-2.5-flash"
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{clean_model}:generateContent?key={key}"
        gen_cfg: dict[str, Any] = {"temperature": 0.2}
        if json_mode:
            gen_cfg["responseMimeType"] = "application/json"
        # Disable slow thinking budget on 2.5-flash for <900ms voice/Echo turns
        if "2.5-flash" in clean_model:
            gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}
        body: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": gen_cfg,
        }
        if system_prompt.strip():
            body["systemInstruction"] = {"parts": [{"text": system_prompt}]}
        req = urllib.request.Request(
            url,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            parsed = json.loads(resp.read().decode("utf-8"))
        parts = (((parsed.get("candidates") or [{}])[0].get("content") or {}).get("parts")) or []
        texts = [str(p.get("text") or "") for p in parts if not p.get("thought") and p.get("text")]
        out = "".join(texts).strip()
        if not out:
            raise RuntimeError("Empty Gemini response")
        return out

    def _call_openai_compat(
        self,
        base_url: str,
        api_key: str,
        model: str,
        system_prompt: str,
        user_prompt: str,
        timeout: float = 16.0,
    ) -> str:
        url = f"{base_url.rstrip('/')}/chat/completions"
        msgs: list[dict[str, str]] = []
        if system_prompt.strip():
            msgs.append({"role": "system", "content": system_prompt})
        msgs.append({"role": "user", "content": user_prompt})
        payload = {"model": model, "messages": msgs, "temperature": 0.2}
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            parsed = json.loads(resp.read().decode("utf-8"))
        content = (((parsed.get("choices") or [{}])[0].get("message") or {}).get("content"))
        if isinstance(content, list):
            # Reasoning models (e.g. Mistral) return content as blocks; keep only text blocks, drop thinking.
            content = "\n".join(
                str(b.get("text") or "") for b in content if isinstance(b, dict) and b.get("type") == "text"
            )
        content = str(content or "").strip()
        if not content:
            raise RuntimeError(f"Empty completion from {base_url} ({model})")
        return content

    def _call_anthropic(self, api_key: str, model: str, system_prompt: str, user_prompt: str, timeout: float = 16.0) -> str:
        if not api_key:
            raise RuntimeError("ANTHROPIC_API_KEY missing")
        payload: dict[str, Any] = {
            "model": model or "claude-sonnet-4-5",
            "max_tokens": 1024,
            "temperature": 0.2,
            "messages": [{"role": "user", "content": user_prompt}],
        }
        if system_prompt.strip():
            payload["system"] = system_prompt
        req = urllib.request.Request(
            "https://api.anthropic.com/v1/messages",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            parsed = json.loads(resp.read().decode("utf-8"))
        blocks = parsed.get("content") or []
        out = "".join(str(b.get("text") or "") for b in blocks if isinstance(b, dict)).strip()
        if not out:
            raise RuntimeError("Empty Anthropic response")
        return out

    def _invoke_single_provider(
        self,
        provider: str,
        model: str,
        system_prompt: str,
        user_prompt: str,
        *,
        timeout: float = 15.0,
        json_mode: bool = False,
    ) -> str:
        with self._lock:
            custom_url = str(self._state.get("custom_base_url") or "https://openrouter.ai/api/v1")
            custom_env = str(self._state.get("custom_api_key_env") or "OPENROUTER_API_KEY")

        if provider == "gemini":
            return self._call_gemini(system_prompt, user_prompt, model or "gemini-2.5-flash", timeout=timeout, json_mode=json_mode)
        if provider == "antigravity":
            return self._call_openai_compat("http://127.0.0.1:8765/v1", "", model or "gemini-3.8-flash-high", system_prompt, user_prompt, timeout=timeout)
        if provider == "openai":
            key = resolve_secret_by_name("OPENAI_API_KEY")
            if not key:
                raise RuntimeError("OPENAI_API_KEY missing")
            return self._call_openai_compat("https://api.openai.com/v1", key, model or "gpt-4.1", system_prompt, user_prompt, timeout=timeout)
        if provider == "anthropic":
            return self._call_anthropic(resolve_secret_by_name("ANTHROPIC_API_KEY"), model or "claude-sonnet-4-5", system_prompt, user_prompt, timeout=timeout)
        if provider == "mistral":
            key = resolve_secret_by_name("MISTRAL_API_KEY")
            if not key:
                raise RuntimeError("MISTRAL_API_KEY missing")
            return self._call_openai_compat("https://api.mistral.ai/v1", key, model or "mistral-small-latest", system_prompt, user_prompt, timeout=timeout)
        if provider == "ollama":
            return self._call_openai_compat("http://127.0.0.1:11434/v1", "", model or "qwen2.5:7b", system_prompt, user_prompt, timeout=timeout)
        if provider == "custom_openai":
            key = resolve_secret_by_name(custom_env) if custom_env else ""
            return self._call_openai_compat(custom_url, key, model, system_prompt, user_prompt, timeout=timeout)
        raise RuntimeError(f"Unsupported AI provider: {provider}")

    def generate_sync(
        self,
        user_prompt: str,
        *,
        system_prompt: str = "",
        provider_override: str = "",
        model_override: str = "",
        timeout: float = 15.0,
        json_mode: bool = False,
        allow_failover: bool | None = None,
    ) -> dict[str, Any]:
        """Run completion on the selected AI provider with optional automatic failover.

        Failover is quota-aware: a 429/RESOURCE_EXHAUSTED from one provider skips its
        remaining models (rotating models of the same subscription won't help) and jumps
        straight to the next provider tier — e.g. Antigravity bridge -> Mistral direct API.
        """
        with self._lock:
            primary_p = provider_override or str(self._state["brain_provider"])
            primary_m = model_override or str(self._state["brain_model"])
            do_failover = self._state["auto_failover"] if allow_failover is None else allow_failover

        candidates: list[tuple[str, str]] = [(primary_p, primary_m)]
        if do_failover and not provider_override:
            for fp, fm in (
                ("gemini", "gemini-2.5-flash"),
                ("antigravity", "gemini-3.8-flash-high"),
                ("antigravity", "claude-sonnet-5-5-high"),
                ("mistral", "mistral-large-latest"),
                ("mistral", "mistral-small-latest"),
            ):
                if (fp, fm) not in candidates:
                    candidates.append((fp, fm))

        errors: list[str] = []
        t0 = time.perf_counter()
        idx = 0
        while idx < len(candidates):
            prov, mdl = candidates[idx]
            idx += 1
            t_try = time.perf_counter()
            try:
                txt = self._invoke_single_provider(
                    prov,
                    mdl,
                    system_prompt,
                    user_prompt,
                    timeout=timeout,
                    json_mode=json_mode,
                )
                return {
                    "ok": True,
                    "provider": prov,
                    "model": mdl,
                    "text": txt,
                    "elapsed_ms": round((time.perf_counter() - t_try) * 1000.0, 1),
                    "total_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                    "failover_used": (prov != primary_p or mdl != primary_m),
                }
            except Exception as exc:
                errors.append(f"{prov}/{mdl}: {exc}")
                if _is_quota_error(exc):
                    # Quota errors are subscription-wide: drop this provider's remaining models.
                    candidates = candidates[:idx] + [c for c in candidates[idx:] if c[0] != prov]
                continue

        raise RuntimeError("All configured AI providers failed: " + " | ".join(errors)[:500])

    # --- Sub-Second OpenAI-Compatible Echo Show 5 Brain (`/api/echo/complete`) ----------------

    @staticmethod
    def _msg_text(content: Any) -> str:
        if isinstance(content, list):
            return "".join(str(p.get("text") or "") for p in content if isinstance(p, dict))
        return str(content or "")

    @staticmethod
    def _strip_echo_mode_prefix(raw_user: str) -> str:
        """Extract clean spoken Turkish text from HA's `[KOMUT MODU: ...] <utterance>` wrapper."""
        txt = (raw_user or "").strip()
        if txt.startswith("[") and "]" in txt:
            txt = txt.split("]", 1)[1].strip()
        return txt

    @staticmethod
    def _extract_json_dict(raw_text: str) -> dict[str, Any]:
        txt = (raw_text or "").strip()
        m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", txt, re.S)
        if m:
            txt = m.group(1)
        else:
            i, j = txt.find("{"), txt.rfind("}")
            if i != -1 and j > i:
                txt = txt[i : j + 1]
        parsed = json.loads(txt)
        if not isinstance(parsed, dict):
            raise ValueError("Expected JSON object")
        return parsed

    def complete_echo_openai_sync(
        self,
        data: dict[str, Any],
        *,
        sonos: Any = None,
    ) -> dict[str, Any]:
        """Sub-second Echo Show 5 / Home Assistant `/v1/chat/completions` engine.

        1. Checks `after_speech` tool-result cache (~0ms).
        2. Checks zero-token `run_fast_home_reflex` for unambiguous Hue/TV/Sonos/Matter/iPad commands (<25ms).
        3. Runs the active Control-Panel AI provider (Gemini 2.5 Flash / Claude / Antigravity / OpenAI / Ollama / Mistral)
           with native HA tool calling + MEZE persona (~700-1400ms instead of 21,500ms cold CLI!).
        """
        msgs = data.get("messages") or []
        now = time.time()

        # 1. Cached `after_speech` when HA returns successful tool execution results
        tail_tools: list[dict[str, Any]] = []
        for m in reversed(msgs):
            if m.get("role") in ("tool", "function"):
                tail_tools.append(m)
            else:
                break
        if tail_tools:
            with self._lock:
                for k in [k for k, v in self._echo_after_cache.items() if now - v[0] > 180.0]:
                    self._echo_after_cache.pop(k, None)
                cached_speech = None
                all_clean = True
                for tm in tail_tools:
                    hit = self._echo_after_cache.get(str(tm.get("tool_call_id") or ""))
                    body_low = self._msg_text(tm.get("content")).lower()
                    failed = any(w in body_low for w in ("error", "hata", "failed", "\"ok\": false", "'ok': false", "bulunamadı"))
                    if not hit or failed:
                        all_clean = False
                        break
                    cached_speech = hit[1]
                if all_clean and cached_speech:
                    return self._openai_envelope("meze-fast-cache", content=cached_speech)

        # 2. Tier-0 <25ms Home Reflex for direct first-turn spoken home commands!
        with self._lock:
            use_reflex = bool(self._state.get("echo_fast_reflex", True))
        last_role = (msgs[-1].get("role") if msgs else "") or ""
        last_raw = self._msg_text(msgs[-1].get("content")) if msgs else ""
        clean_utterance = self._strip_echo_mode_prefix(last_raw)

        if use_reflex and last_role == "user" and clean_utterance and not tail_tools and sonos is not None:
            # Never hijack genuine status questions ("açık mı", "kaç", "nedir"),
            # while allowing Turkish polite imperatives ("açar mısın", "kapatır mısın", "kısar mısın").
            low_u = clean_utterance.lower()
            is_polite_imperative = bool(re.search(r"r\s+m[ıiuü]s[ıiuü]n\b", low_u))
            is_question = (not is_polite_imperative) and any(
                q in low_u for q in (" mı", " mi", " mu", " mü", "kaç", "nedir", "ne zaman", "kim", "nasıl", "?")
            )
            if not is_question and not any(e in low_u for e in ("echo", "zuzi")):
                try:
                    from .smart_home import run_fast_home_reflex

                    reflex_reply = run_fast_home_reflex(clean_utterance, sonos)
                    if reflex_reply:
                        return self._openai_envelope("meze-reflex-0ms", content=reflex_reply)
                except Exception as exc:
                    logger.debug("Echo fast reflex skipped: %s", exc)

        # 3. Tier-1 Multi-AI Structured Tool & Speech Brain
        systems: list[str] = []
        convo_lines: list[str] = []
        for m in msgs:
            role = m.get("role")
            c = self._msg_text(m.get("content")).strip()
            if role == "system":
                systems.append(c)
            elif role == "user":
                convo_lines.append(f"Kullanıcı: {c}")
            elif role == "assistant":
                for tc in m.get("tool_calls") or []:
                    fn = tc.get("function") or {}
                    convo_lines.append(f"MEZE ARAÇ ÇAĞRISI: {fn.get('name')} {fn.get('arguments')}")
                if c:
                    convo_lines.append(f"MEZE: {c}")
            elif role in ("tool", "function"):
                convo_lines.append(f"ARAÇ SONUCU ({m.get('name') or m.get('tool_call_id') or ''}): {c[:2800]}")

        tools_decl = []
        known_tools: set[str] = set()
        for t in data.get("tools") or []:
            fn = t.get("function") or t
            tname = str(fn.get("name") or "")
            if tname:
                known_tools.add(tname)
                tools_decl.append(
                    {
                        "name": tname,
                        "description": fn.get("description", ""),
                        "parameters": fn.get("parameters", {}),
                    }
                )

        format_rules = (
            "\n\n## KİMLİK VE ZORUNLU JSON ÇIKTI BİÇİMİ (MEZE)\n"
            "Sen MEZE'sin (kullanıcı 'Meze' veya 'Meza' diyebilir; 3 kuyruklu Kitsune sesli işletim zekâsısın; not a legacy smart speaker).\n"
            "Cevabını YALNIZCA tek bir geçerli JSON nesnesi olarak döndür (markdown/kod bloğu ekleme):\n"
            "{\"speech\": \"...\", \"tool_calls\": [{\"name\": \"...\", \"arguments\": {...}}], \"after_speech\": \"...\"}\n"
            "Kurallar:\n"
            "- Metin anlamsız, yarım, bozuk duyulmuş veya odadaki TV/ortam sesi gibiyse HİÇBİR araç çağırma ve \"speech\": \"[SUS]\", \"tool_calls\": [] döndür.\n"
            "- Araç gerekmiyorsa: \"speech\" = 1-2 kısa, doğal Türkçe cümle (markdown/liste/emoji yok), \"tool_calls\" = [].\n"
            "- Araç gerekiyorsa: \"tool_calls\" içinde ilgili araçları çağır, \"speech\" = \"\".\n"
            "- Karmaşık sistem, RM-OS, cihaz (Flip 5, iPad, Mac, Mail, Matter) görevleri için `daak_ajan` veya `rmos_ara` aracını çağır.\n"
            "- \"after_speech\": Yalnızca ışık/TV/mod/Sonos gibi doğrudan eylem araçlarında başarılı olunca söylenecek kısa Türkçe cümle; bilgi/arama/RM-OS/durum/`daak_ajan` araçlarında BOŞ (\"\") bırak.\n"
            "- Echo mikrofonunu (mute) açıkça istenmedikçe asla kapatma."
        )
        sys_prompt = "\n\n".join(systems)
        if tools_decl:
            sys_prompt += "\n\n## KULLANABİLECEĞİN ARAÇLAR\n" + json.dumps(tools_decl, ensure_ascii=False)
        sys_prompt += format_rules
        user_prompt = "\n".join(convo_lines) + "\n\nŞimdi sıra sende (yalnızca geçerli JSON):"

        gen = self.generate_sync(
            user_prompt,
            system_prompt=sys_prompt,
            timeout=14.0,
            json_mode=True,
        )
        model_label = f"{gen['provider']}/{gen['model']}"
        try:
            parsed = self._extract_json_dict(gen["text"])
        except Exception:
            # Graceful plain-text fallback if a local/custom model answered directly without JSON wrapper
            clean_txt = re.sub(r"[`*_#]+", "", gen["text"]).strip()[:450]
            return self._openai_envelope(model_label, content=clean_txt or "Tamam.")

        calls = []
        for tc in parsed.get("tool_calls") or []:
            if not isinstance(tc, dict):
                continue
            name = str(tc.get("name") or "")
            if name not in known_tools:
                continue
            cid = "call_" + uuid.uuid4().hex[:20]
            calls.append(
                {
                    "id": cid,
                    "type": "function",
                    "function": {
                        "name": name,
                        "arguments": json.dumps(tc.get("arguments") or {}, ensure_ascii=False),
                    },
                }
            )

        after_sp = str(parsed.get("after_speech") or "").strip()
        if calls and after_sp:
            with self._lock:
                for c in calls:
                    self._echo_after_cache[c["id"]] = (time.time(), after_sp)

        if calls:
            return self._openai_envelope(model_label, content=None, tool_calls=calls)
        speech_out = str(parsed.get("speech") or after_sp or "").strip() or "Tamam."
        return self._openai_envelope(model_label, content=speech_out)

    @staticmethod
    def _openai_envelope(
        model_name: str,
        *,
        content: str | None = None,
        tool_calls: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        msg: dict[str, Any] = {"role": "assistant", "content": content}
        finish = "stop"
        if tool_calls:
            msg["tool_calls"] = tool_calls
            finish = "tool_calls"
        return {
            "id": "chatcmpl-" + uuid.uuid4().hex[:24],
            "object": "chat.completion",
            "created": int(time.time()),
            "model": model_name,
            "choices": [{"index": 0, "message": msg, "finish_reason": finish}],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        }
