"""Zero-token deterministic macro store persisted under profile-scoped plugin data."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

ALLOWED_MACRO_TOOLS: frozenset[str] = frozenset(
    {
        "hud_notify",
        "hud_highlight",
        "open_app",
        "capture_screen",
        "privacy_shield",
        "ask_hermes",
    }
)


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


class MacroStore:
    """Stores learned multi-step deterministic workflows that execute with 0 LLM tokens."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._macros: dict[str, dict[str, Any]] = self._load()

    def _load(self) -> dict[str, dict[str, Any]]:
        if not self.path.exists():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
        return {}

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._macros, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def list_macros(self) -> list[dict[str, Any]]:
        return [
            {
                "name": name,
                "triggers": entry.get("triggers", []),
                "steps": entry.get("steps", []),
                "runs": entry.get("runs", 0),
                "description": entry.get("description", ""),
            }
            for name, entry in sorted(self._macros.items())
        ]

    def save_macro(
        self,
        name: str,
        triggers: list[str],
        steps: list[dict[str, Any]],
        *,
        description: str = "",
    ) -> dict[str, Any]:
        slug = re.sub(r"[^a-z0-9_-]+", "_", _normalize(name)).strip("_")
        if not slug:
            raise ValueError("Macro name must contain alphanumeric characters.")
        clean_triggers = [_normalize(t) for t in triggers if _normalize(t)]
        if not clean_triggers:
            clean_triggers = [slug.replace("_", " ")]
        if not isinstance(steps, list) or not steps:
            raise ValueError("Macro must define at least one step.")

        validated_steps: list[dict[str, Any]] = []
        for idx, step in enumerate(steps):
            if not isinstance(step, dict):
                raise ValueError(f"Step {idx} must be a mapping.")
            tool = str(step.get("tool") or "").strip()
            if tool not in ALLOWED_MACRO_TOOLS:
                raise ValueError(
                    f"Unsupported macro tool {tool!r}. Allowed: {', '.join(sorted(ALLOWED_MACRO_TOOLS))}"
                )
            args = step.get("args")
            validated_steps.append({"tool": tool, "args": dict(args) if isinstance(args, dict) else {}})

        existing_runs = int(self._macros.get(slug, {}).get("runs", 0))
        entry = {
            "name": slug,
            "description": str(description or "").strip()[:200],
            "triggers": list(dict.fromkeys(clean_triggers)),
            "steps": validated_steps,
            "runs": existing_runs,
            "updated_at": int(time.time()),
        }
        self._macros[slug] = entry
        self._save()
        return entry

    def delete_macro(self, name: str) -> bool:
        slug = re.sub(r"[^a-z0-9_-]+", "_", _normalize(name)).strip("_")
        if slug in self._macros:
            del self._macros[slug]
            self._save()
            return True
        return False

    def match(self, query: str) -> dict[str, Any] | None:
        q = _normalize(query)
        if not q:
            return None
        if q in self._macros:
            return self._macros[q]
        for slug, entry in self._macros.items():
            if slug.replace("_", " ") == q:
                return entry
            for trig in entry.get("triggers", []):
                if trig == q or (len(trig) >= 4 and trig in q):
                    return entry
        return None

    def record_run(self, slug: str) -> None:
        if slug in self._macros:
            self._macros[slug]["runs"] = int(self._macros[slug].get("runs", 0)) + 1
            self._macros[slug]["last_run_at"] = int(time.time())
            self._save()
