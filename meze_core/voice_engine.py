"""Universal Hybrid Voice STT & 24kHz PCM16 TTS helpers for non-Gemini Brain LLMs.

When the user selects ``hybrid_universal`` voice mode in the MEZE Control Panel, incoming
16kHz microphone audio is transcribed rapidly and routed to ANY configured Brain AI
(Claude, OpenAI GPT, Mistral, OpenRouter, or Local Ollama), then synthesized back into
24kHz PCM16 chunks for zero-click playback through Meze.app or the browser console.
"""

from __future__ import annotations

import base64
import io
import json
import urllib.request
import wave

from .config import resolve_gemini_api_key


def pcm16_to_wav(pcm_bytes: bytes, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def transcribe_wav_gemini(wav_bytes: bytes) -> str:
    """Fast speech-to-text using Gemini 2.5 Flash with thinkingBudget=0."""
    key = resolve_gemini_api_key()
    if not key or not wav_bytes:
        return ""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={key}"
    payload = {
        "contents": [
            {
                "parts": [
                    {"inline_data": {"mime_type": "audio/wav", "data": base64.b64encode(wav_bytes).decode("ascii")}},
                    {"text": "Transcribe the user's exact spoken words cleanly. If only silence/noise, return empty string."},
                ]
            }
        ],
        "generationConfig": {"thinkingConfig": {"thinkingBudget": 0}, "temperature": 0.0},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=12.0) as resp:
        parsed = json.loads(resp.read().decode("utf-8"))
    parts = (((parsed.get("candidates") or [{}])[0].get("content") or {}).get("parts")) or []
    return "".join(str(p.get("text") or "") for p in parts if not p.get("thought")).strip()


def synthesize_pcm24k_gemini(text: str, voice_name: str = "Puck") -> bytes:
    """Synthesize natural 24kHz mono 16-bit PCM audio via Gemini 2.5 Flash Preview TTS."""
    key = resolve_gemini_api_key()
    clean = (text or "").strip()[:480]
    if not key or not clean:
        return b""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash-preview-tts:generateContent?key={key}"
    payload = {
        "contents": [{"parts": [{"text": clean}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice_name or "Puck"}}},
        },
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=14.0) as resp:
        parsed = json.loads(resp.read().decode("utf-8"))
    parts = (((parsed.get("candidates") or [{}])[0].get("content") or {}).get("parts")) or []
    for p in parts:
        inline = p.get("inlineData") or p.get("inline_data") or {}
        if inline.get("data"):
            return base64.b64decode(inline["data"])
    return b""
