"""MH Agent 路径配置"""
from pathlib import Path
import os
import platform

__version__ = "1.0.0"

# 检测是否桌面打包模式
def _is_desktop_mode() -> bool:
    if os.environ.get("MH_DESKTOP") == "1":
        return True
    backend = Path(__file__).resolve().parent
    if (backend.parent.parent / "runtime").is_dir():
        return True
    return False

IS_DESKTOP = _is_desktop_mode()

# 定位各目录
def _find_app_dir() -> Path:
    p = Path(__file__).resolve().parent
    app = p.parent
    if (app / "skills").is_dir():
        return app
    proj = app.parent
    if (proj / "skills").is_dir():
        return proj
    return app

_BACKEND_DIR = Path(__file__).resolve().parent
_APP_DIR = _BACKEND_DIR.parent
_RESOURCES_DIR = _APP_DIR.parent
_INSTALL_DIR = _RESOURCES_DIR.parent
RUNTIME_DIR = _INSTALL_DIR / "runtime"

_USER_HOME = Path.home()
_APPDATA = _USER_HOME / "AppData" / "Roaming"
USER_DATA = _APPDATA / "MHAgent"
if not USER_DATA.exists():
    USER_DATA = _USER_HOME / ".mhagent"

SKILLS_DIR = USER_DATA / "skills"
TOOLS_DIR = _APP_DIR / "tools"
TEMPLATES_DIR = _APP_DIR / "templates"
WORKSPACES_DIR = USER_DATA / "workspaces"
DB_PATH = USER_DATA / "db" / "aris.db"

RUNTIME_PYTHON = RUNTIME_DIR / "python" / "python.exe"
RUNTIME_NODE = RUNTIME_DIR / "node"
RUNTIME_TEXLIVE = RUNTIME_DIR / "texlive"
RUNTIME_DRAWIO = RUNTIME_DIR / "draw.io"

# Claude CLI 路径
_claude_candidates = [
    RUNTIME_NODE / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe",
    RUNTIME_NODE / "claude.cmd",
]
CLAUDE_BIN = next((p for p in _claude_candidates if p.exists()), str(_claude_candidates[0]))

# 前端 dist
if IS_DESKTOP:
    FRONTEND_DIST = _APP_DIR / "dist"
else:
    _dev_dist = _APP_DIR.parent / "web" / "frontend" / "dist"
    FRONTEND_DIST = _dev_dist if _dev_dist.is_dir() else _APP_DIR / "dist"

API_PORT = int(os.environ.get("API_PORT", "18088"))
