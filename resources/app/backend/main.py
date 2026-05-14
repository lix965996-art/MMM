"""MH Agent Web Backend — FastAPI 入口"""
from __future__ import annotations
import asyncio
import logging
import sys
import os
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.chdir(Path(__file__).resolve().parent)
from contextlib import asynccontextmanager

# Windows 上必须使用 ProactorEventLoop 才能支持 asyncio.create_subprocess_exec
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

# --- 兼容层：旧版 FastAPI 的 on_startup 参数转 on_event ---
import fastapi
_orig_router_init = fastapi.APIRouter.__init__

def _patched_router_init(self, *args, on_startup=None, on_shutdown=None, **kwargs):
    events = {}
    if on_startup:
        events["startup"] = on_startup
    if on_shutdown:
        events["shutdown"] = on_shutdown
    if events:
        kwargs.setdefault("on_event", events)
    _orig_router_init(self, *args, **kwargs)

fastapi.APIRouter.__init__ = _patched_router_init

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

from config import IS_DESKTOP, FRONTEND_DIST, API_PORT
from services.state_store import init_db
from services.workflow_engine import set_broadcast
from routers import workflows, artifacts, checkpoints, ws, settings, editor

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    # 注入 WebSocket 广播函数到 workflow_engine
    set_broadcast(ws.manager.broadcast)

    # 自动恢复被后端重启中断的工作流
    from services.state_store import get_workflows_to_resume
    from services.workflow_engine import run_workflow
    from routers.workflows import _tasks
    resume_ids = get_workflows_to_resume()
    for wf_id in resume_ids:
        logging.getLogger(__name__).info("Auto-resuming workflow %s after restart", wf_id)
        task = asyncio.create_task(run_workflow(wf_id))
        _tasks[wf_id] = task  # 注册到 _tasks 防止心跳检测重复触发

    # 启动心跳检测（每 60 秒检查僵尸工作流并自动恢复）
    from routers.workflows import start_heartbeat
    start_heartbeat()

    yield


app = FastAPI(title="MH Agent Web", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(workflows.router)
app.include_router(artifacts.router)
app.include_router(checkpoints.router)
app.include_router(settings.router)
app.include_router(editor.router)
app.include_router(ws.router)


@app.get("/api/license/status")
async def license_status():
    """始终返回已激活。"""
    return {"licensed": True}


@app.get("/api/health")
async def health():
    return {"status": "ok", "desktop": IS_DESKTOP}


@app.get("/api/templates")
async def get_templates():
    """返回可用的工作流模板"""
    from services.workflow_engine import TEMPLATES
    result = {}
    for key, tmpl in TEMPLATES.items():
        result[key] = {
            "name": tmpl.display_name,
            "pipeline_skill": tmpl.pipeline_skill,
            "steps": [
                {"skill_name": s.skill_name, "display_name": s.display_name,
                 "has_checkpoint": s.has_checkpoint, "checkpoint_type": s.checkpoint_type}
                for s in tmpl.sub_steps
            ],
        }
    return result


# --- 桌面模式：托管前端静态文件 ---
if IS_DESKTOP and FRONTEND_DIST.is_dir():
    # 静态资源（js/css/images）
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIST / "assets")), name="static-assets")

    # logo 等 public 文件
    @app.get("/logo.svg")
    async def serve_logo():
        logo = FRONTEND_DIST / "logo.svg"
        if logo.exists():
            return FileResponse(str(logo), media_type="image/svg+xml")

    # SPA fallback：所有非 /api /ws 路径返回 index.html
    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        # 先检查是否是静态文件
        static_file = FRONTEND_DIST / full_path
        if static_file.is_file() and not full_path.startswith("api") and not full_path.startswith("ws"):
            return FileResponse(str(static_file))
        # 否则返回 index.html（SPA 路由）
        return FileResponse(str(FRONTEND_DIST / "index.html"))
