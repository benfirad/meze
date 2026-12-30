"""CLI subcommands registered under ``hermes meze <subcommand>``."""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .config import MezeConfig as KarenConfig, is_loopback_host
from .hub_client import hub_get, hub_post
from .macros import MacroStore

PLUGIN_ROOT = Path(__file__).resolve().parent.parent


def setup_cli_parser(subparser: argparse.ArgumentParser) -> None:
    sub = subparser.add_subparsers(dest="meze_action", metavar="<action>")

    p_start = sub.add_parser("start", help="Start the MEZE live voice & screen HUD hub")
    p_start.add_argument("--host", default=None, help="Bind host (default: 127.0.0.1)")
    p_start.add_argument("--port", type=int, default=None, help="Bind port (default: 8792)")
    p_start.add_argument("--lan", action="store_true", help="Bind 0.0.0.0 with mandatory bearer token")

    sub.add_parser("status", help="Check MEZE hub status, active screen context, and savings metrics")

    p_speak = sub.add_parser("speak", help="Announce a message aloud / on the floating MEZE HUD")
    p_speak.add_argument("text", help="Message to announce")
    p_speak.add_argument("--urgent", action="store_true", help="Mark as urgent alert")

    p_notify = sub.add_parser("notify", help="Push a non-blocking HUD notification card")
    p_notify.add_argument("message", help="Notification text")
    p_notify.add_argument("--title", default="MEZE", help="Card header")

    p_hi = sub.add_parser("highlight", help="Draw an E.D.I.T.H. targeting box on screen")
    p_hi.add_argument("x", type=float)
    p_hi.add_argument("y", type=float)
    p_hi.add_argument("--width", type=float, default=180.0)
    p_hi.add_argument("--height", type=float, default=48.0)
    p_hi.add_argument("--label", default="Target")
    p_hi.add_argument("--duration", type=float, default=3.5)

    p_shield = sub.add_parser("shield", help="Lock or unlock PrivacyShield")
    p_shield.add_argument("state", choices=["on", "off"])

    sub.add_parser("screen", help="Show the latest PrivacyShield-filtered screen context")
    sub.add_parser("macros", help="List saved zero-token deterministic macros")

    p_build = sub.add_parser("build", help="Compile the native macOS Swift MEZE HUD app from local source")
    p_build.add_argument("--install", action="store_true", help="Install Meze.app into /Applications")

    sub.add_parser("doctor", help="Check Gemini API key, Python runtime, Swift toolchain, and hub reachability")


def handle_cli(args: argparse.Namespace) -> int:
    action = getattr(args, "meze_action", None) or "status"
    cfg = KarenConfig.load()

    if action == "start":
        host = "0.0.0.0" if getattr(args, "lan", False) else (getattr(args, "host", None) or cfg.host)
        port = getattr(args, "port", None) or cfg.port
        overrides: dict[str, Any] = {
            "host": host,
            "port": port,
            "live_model": cfg.live_model,
            "voice_name": cfg.voice_name,
            "persona_name": cfg.persona_name,
            "wake_words": list(cfg.wake_words),
            "language": cfg.language,
            "idle_sleep_seconds": cfg.idle_sleep_seconds,
            "privacy_shield_enabled": cfg.privacy_shield_enabled,
            "extra_shield_patterns": list(cfg.extra_shield_patterns),
            "hub_token": cfg.hub_token,
            "enable_ui_automation": cfg.enable_ui_automation,
            "context_files": list(cfg.context_files),
            "local_webhooks": dict(cfg.local_webhooks),
        }
        from .server import run_server

        run_server(KarenConfig.from_settings(overrides, data_dir=cfg.data_dir))
        return 0

    if action == "status":
        res = hub_get(cfg, "/api/status")
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 1

    if action == "speak":
        res = hub_post(cfg, "/api/speak", {"text": args.text, "urgent": bool(args.urgent)})
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 1

    if action == "notify":
        res = hub_post(cfg, "/api/notify", {"title": args.title, "message": args.message})
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 1

    if action == "highlight":
        res = hub_post(
            cfg,
            "/api/highlight",
            {
                "x": args.x,
                "y": args.y,
                "width": args.width,
                "height": args.height,
                "label": args.label,
                "duration": args.duration,
            },
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 1

    if action == "shield":
        res = hub_post(cfg, "/api/shield", {"locked": args.state == "on"})
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 1

    if action == "screen":
        res = hub_get(cfg, "/api/screen")
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 1

    if action == "macros":
        store = MacroStore(cfg.macros_path)
        print(json.dumps({"ok": True, "macros": store.list_macros()}, indent=2, ensure_ascii=False))
        return 0

    if action == "build":
        return _build_macos_app(install=bool(getattr(args, "install", False)))

    if action == "doctor":
        return _run_doctor(cfg)

    print(f"Unknown meze action: {action}")
    return 2


def _build_macos_app(*, install: bool = False) -> int:
    if platform.system() != "Darwin":
        print("Meze.app native HUD is macOS-only. On Linux/Windows use the built-in Web HUD (`hermes meze start`).")
        return 1
    swift_dir = PLUGIN_ROOT / "clients" / "macos-swift"
    build_script = PLUGIN_ROOT / "scripts" / "build-macos-app.sh"
    if not swift_dir.is_dir() or not build_script.is_file():
        print(f"Swift client sources not found under {swift_dir}")
        return 1
    if not shutil.which("swift"):
        print("Swift toolchain not found. Install Xcode Command Line Tools (`xcode-select --install`).")
        return 1
    cmd = ["/bin/bash", str(build_script)]
    if install:
        cmd.append("--install")
    res = subprocess.run(cmd, cwd=str(PLUGIN_ROOT), check=False)
    return int(res.returncode)


def _run_doctor(cfg: KarenConfig) -> int:
    health = hub_get(cfg, "/health", timeout=1.0)
    checks = {
        "platform": platform.system(),
        "gemini_api_key": bool(cfg.gemini_api_key()),
        "loopback_bind": is_loopback_host(cfg.host),
        "hub_url": cfg.hub_url,
        "hub_running": bool(health.get("ok")),
        "swift_available": bool(shutil.which("swift")),
        "macos_app_installed": Path("/Applications/Meze.app").exists() if platform.system() == "Darwin" else None,
        "data_dir": str(cfg.data_dir),
    }
    print(json.dumps({"ok": checks["gemini_api_key"], "checks": checks}, indent=2))
    return 0 if checks["gemini_api_key"] else 1
