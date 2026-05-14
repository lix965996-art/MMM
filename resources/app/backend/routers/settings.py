"""Settings API routes."""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter
from pydantic import BaseModel

from services.state_store import get_all_settings, save_settings
from services.llm_client import test_connection

router = APIRouter(prefix="/api/settings", tags=["settings"])

SENSITIVE_KEYS = frozenset({
    "minimax_api_key", "gemini_api_key",
    "executor_api_key", "reviewer_api_key",
    "editor_ai_api_key", "gpt_image_api_key",
})


def mask_value(key: str, value: str) -> str:
    if key in SENSITIVE_KEYS and len(value) > 8:
        return value[:4] + "*" * (len(value) - 8) + value[-4:]
    return value


class SettingsUpdate(BaseModel):
    settings: Dict[str, Any]


@router.get("")
async def get_settings():
    raw = await get_all_settings()
    masked = {k: mask_value(k, v) if isinstance(v, str) else v for k, v in raw.items()}
    return {"settings": masked}


@router.put("")
async def update_settings(body: SettingsUpdate):
    to_save: Dict[str, Any] = {}
    for k, v in body.settings.items():
        if k in SENSITIVE_KEYS and isinstance(v, str) and "*" in v:
            continue
        if k.endswith("_base_url") and isinstance(v, str) and v.strip() == "":
            v = None
        to_save[k] = v
    if to_save:
        await save_settings(to_save)
    return {"status": "ok", "saved": len(to_save)}


@router.post("/test/{agent}")
async def test_agent_connection(agent: str):
    try:
        return await test_connection(agent)
    except Exception as e:
        return {"ok": False, "message": str(e), "agent": agent}


@router.get("/detect-claude")
async def detect_claude():
    import platform
    import shutil
    import subprocess
    from pathlib import Path

    candidates = []

    from config import RUNTIME_NODE, IS_DESKTOP
    if IS_DESKTOP and RUNTIME_NODE:
        for p in [
            Path(RUNTIME_NODE) / "claude.cmd",
            Path(RUNTIME_NODE) / "node_modules" / ".bin" / "claude.cmd",
        ]:
            if p.exists():
                candidates.append(str(p))

    for cmd in ("claude", "claude.cmd", "claude.exe"):
        found = shutil.which(cmd)
        if found:
            candidates.append(found)

    if platform.system() == "Windows":
        for p in [
            Path.home() / "AppData" / "Roaming" / "npm" / "claude.cmd",
            Path.home() / "AppData" / "Roaming" / "npm" / "claude",
            Path.home() / ".npm-global" / "bin" / "claude.cmd",
            Path("C:/Program Files/nodejs/claude.cmd"),
        ]:
            if p.exists():
                candidates.append(str(p))
    else:
        for p in [
            Path.home() / ".npm-global" / "bin" / "claude",
            Path("/usr/local/bin/claude"),
            Path("/usr/bin/claude"),
        ]:
            if p.exists():
                candidates.append(str(p))

    seen = set()
    unique = []
    for c in candidates:
        if c not in seen:
            seen.add(c)
            unique.append(c)

    results = []
    for path in unique:
        try:
            r = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=10)
            version = r.stdout.strip() or r.stderr.strip()
            results.append({"path": path, "version": version, "ok": r.returncode == 0})
        except Exception as e:
            results.append({"path": path, "version": str(e), "ok": False})

    recommended = next((r["path"] for r in results if r["ok"]), None)
    return {"candidates": results, "recommended": recommended}
