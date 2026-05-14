"""工作流 CRUD + 启动/停止 + 导出/导入"""
from __future__ import annotations

import asyncio
import json
import logging
import shutil
import sqlite3
import tempfile
import uuid
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, UploadFile, File
from fastapi.responses import FileResponse

from config import WORKSPACES_DIR
from models.schemas import WorkflowCreate
from services.state_store import (
    get_db,
    list_workflows,
    update_workflow,
    export_workflow_data,
    import_workflow_data,
)
from services.workflow_engine import (
    create_new_workflow,
    run_workflow,
    run_single_step,
    resolve_checkpoint,
    TEMPLATES,
)
from services.claude_runner import claude_runner

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/workflows", tags=["workflows"])
_tasks: dict[str, asyncio.Task] = {}
_heartbeat_task: asyncio.Task | None = None


# ---------------------------------------------------------------------------
# Heartbeat — periodically check DB for stale "running" workflows
# ---------------------------------------------------------------------------

async def _heartbeat_check():
    """心跳检查：定期检查数据库里状态为 running 但没有对应 task，自动修正。"""
    import logging
    log = logging.getLogger(__name__)
    while True:
        await asyncio.sleep(60)
        try:
            db = await get_db()
            try:
                cur = await db.execute("SELECT id FROM workflows WHERE status='running'")
                running = [row['id'] for row in await cur.fetchall()]
            finally:
                await db.close()

            for wf_id in running:
                task = _tasks.get(wf_id)
                has_process = claude_runner.is_running(wf_id)
                task_alive = task and not task.done()

                if not task_alive and not has_process:
                    # Re-check in case a task was just created
                    recheck = _tasks.get(wf_id)
                    if recheck and not recheck.done():
                        continue
                    log.warning("Heartbeat: workflow %s is running in DB but has no task/process — auto-resuming", wf_id)
                    new_task = asyncio.create_task(run_workflow(wf_id))
                    _tasks[wf_id] = new_task
        except Exception as e:
            logging.getLogger(__name__).debug("Heartbeat check error: %s", e)


def start_heartbeat():
    """启动周期心跳检查。"""
    global _heartbeat_task
    if _heartbeat_task is None or _heartbeat_task.done():
        _heartbeat_task = asyncio.create_task(_heartbeat_check())


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------

@router.post("", status_code=201)
async def create(body: WorkflowCreate) -> dict:
    """创建新工作流。"""
    try:
        wf_id = await create_new_workflow(
            body.template.value, body.title, body.params, body.enable_checkpoints
        )
    except ValueError as e:
        raise HTTPException(400, str(e))
    except sqlite3.OperationalError as e:
        raise HTTPException(409, f"数据库繁忙，请稍后重试: {e}")
    except Exception as e:
        if "database is locked" in str(e) or "locked" in str(e).lower():
            raise HTTPException(409, "数据库繁忙（并发读写冲突），请稍后重试")
        import traceback
        traceback.print_exc()
        raise HTTPException(500, f"创建失败: {e}")
    return {"id": wf_id}


@router.get("")
async def list_all() -> list[dict]:
    """列出所有工作流。"""
    db = await get_db()
    try:
        result = await list_workflows(db)
    finally:
        await db.close()
    return result


@router.get("/{wf_id}")
async def get_one(wf_id: str) -> dict:
    """获取单个工作流详情。"""
    db = await get_db()
    try:
        # Fetch workflow row
        cur = await db.execute("SELECT * FROM workflows WHERE id=?", (wf_id,))
        wf = await cur.fetchone()
        if not wf:
            raise HTTPException(404, "Workflow not found")
        wf = dict(wf)
        wf["params"] = json.loads(wf["params"])

        # Fetch steps
        cur2 = await db.execute(
            "SELECT * FROM workflow_steps WHERE workflow_id=? ORDER BY step_order",
            (wf_id,),
        )

        steps = []
        from services.workflow_engine import TEMPLATES
        tmpl = TEMPLATES.get(wf.get("template", ""))
        for row in await cur2.fetchall():
            s = dict(row)
            s["output_files"] = json.loads(s["output_files"])
            s["has_checkpoint"] = bool(s["has_checkpoint"])

            if tmpl and s["step_order"] < len(tmpl.sub_steps):
                s["primary_output"] = tmpl.sub_steps[s["step_order"]].primary_output
            else:
                s["primary_output"] = s["output_files"][0] if s["output_files"] else None

            steps.append(s)
        wf["steps"] = steps

        return wf
    finally:
        await db.close()


@router.get("/{wf_id}/logs")
async def get_logs(wf_id: str, limit: int = 500) -> list[dict]:
    """从数据库获取历史日志（WebSocket 断开时的降级）。"""
    db = await get_db()
    try:
        cur = await db.execute(
            "SELECT step_name, message, created_at FROM workflow_logs WHERE workflow_id=? ORDER BY id DESC LIMIT ?",
            (wf_id, limit),
        )
        rows = [
            {"step_name": r["step_name"], "message": r["message"], "created_at": r["created_at"]}
            for r in await cur.fetchall()
        ]
    finally:
        await db.close()
    return rows


# ---------------------------------------------------------------------------
# 启动 / 暂停 / 恢复 / 检查点 / 重启 / 重跑单步
# ---------------------------------------------------------------------------

@router.post("/{wf_id}/start")
async def start(wf_id: str) -> dict:
    """启动工作流执行。"""
    existing = _tasks.get(wf_id)
    if existing and not existing.done():
        raise HTTPException(400, "Already running (task exists)")

    db = await get_db()
    try:
        cur = await db.execute("SELECT status FROM workflows WHERE id=?", (wf_id,))
        row = await cur.fetchone()
        if not row:
            raise HTTPException(404)
        if row["status"] == "running":
            raise HTTPException(400, "Already running")

        if row["status"] in ("failed", "completed"):
            await db.execute(
                "UPDATE workflow_steps SET status='pending', error_message=NULL, started_at=NULL, completed_at=NULL "
                "WHERE workflow_id=? AND status != 'completed'",
                (wf_id,),
            )
            await db.commit()

        import logging
        _log = logging.getLogger(__name__)
        cur2 = await db.execute(
            "SELECT skill_name, status FROM workflow_steps WHERE workflow_id=? ORDER BY step_order",
            (wf_id,),
        )
        step_rows = await cur2.fetchall()
        for sr in step_rows:
            _log.info("[START] Step '%s' status: %s", sr["skill_name"], sr["status"])
    finally:
        await db.close()

    task = asyncio.create_task(run_workflow(wf_id))
    _tasks[wf_id] = task
    return {"status": "started"}


@router.post("/{wf_id}/pause")
async def pause(wf_id: str) -> dict:
    """暂停工作流。"""
    task = _tasks.pop(wf_id, None)
    if task and not task.done():
        task.cancel()
        try:
            await asyncio.wait_for(task, timeout=5)
        except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
            pass

    await claude_runner.cancel(wf_id)
    db = await get_db()
    try:
        await update_workflow(db, wf_id, status="paused")
    finally:
        await db.close()
    return {"status": "paused"}


@router.post("/{wf_id}/resume")
async def resume(wf_id: str) -> dict:
    """恢复暂停的工作流。"""
    db = await get_db()
    try:
        cur = await db.execute("SELECT status FROM workflows WHERE id=?", (wf_id,))
        row = await cur.fetchone()
        if not row:
            raise HTTPException(404, "Workflow not found")
        if row["status"] == "running":
            raise HTTPException(400, "Already running")
        if row["status"] not in ("paused", "failed", "pending"):
            raise HTTPException(400, f"Cannot resume from status: {row['status']}")
    finally:
        await db.close()

    old_task = _tasks.pop(wf_id, None)
    if old_task and not old_task.done():
        old_task.cancel()

    task = asyncio.create_task(run_workflow(wf_id))
    _tasks[wf_id] = task
    return {"status": "resumed"}


@router.post("/{wf_id}/checkpoint")
async def submit_checkpoint(wf_id: str, body: dict) -> dict:
    """提交人工检查点确认。"""
    await resolve_checkpoint(wf_id, body)
    return {"status": "resolved"}


@router.post("/{wf_id}/restart")
async def restart(wf_id: str) -> dict:
    """完全重置工作流，从头重新执行所有步骤。"""
    # Cancel existing task
    task = _tasks.pop(wf_id, None)
    if task and not task.done():
        task.cancel()
        try:
            await asyncio.wait_for(task, timeout=5)
        except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
            pass
    await claude_runner.cancel(wf_id)

    db = await get_db()
    try:
        cur = await db.execute("SELECT status FROM workflows WHERE id=?", (wf_id,))
        row = await cur.fetchone()
        if not row:
            raise HTTPException(404)

        await db.execute(
            "UPDATE workflow_steps SET status='pending', error_message=NULL, started_at=NULL, completed_at=NULL, "
            "output_files='[]' WHERE workflow_id=?",
            (wf_id,),
        )
        await update_workflow(db, wf_id, status="pending")
    finally:
        await db.close()

    new_task = asyncio.create_task(run_workflow(wf_id))
    _tasks[wf_id] = new_task
    return {"status": "restarted"}


@router.post("/{wf_id}/steps/{skill_name}/rerun")
async def rerun_step(wf_id: str, skill_name: str) -> dict:
    """重新执行工作流中的单个步骤。"""
    # Cancel existing task
    task = _tasks.pop(wf_id, None)
    if task and not task.done():
        task.cancel()
        try:
            await asyncio.wait_for(task, timeout=5)
        except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
            pass
    await claude_runner.cancel(wf_id)

    db = await get_db()
    try:
        cur = await db.execute("SELECT status FROM workflows WHERE id=?", (wf_id,))
        row = await cur.fetchone()
        if not row:
            raise HTTPException(404, "Workflow not found")

        cur2 = await db.execute(
            "SELECT skill_name FROM workflow_steps WHERE workflow_id=? AND skill_name=?",
            (wf_id, skill_name),
        )
        step_row = await cur2.fetchone()
        if not step_row:
            raise HTTPException(404, f"Step not found: {skill_name}")
    finally:
        await db.close()

    new_task = asyncio.create_task(run_single_step(wf_id, skill_name))
    _tasks[wf_id] = new_task
    return {"status": "rerunning", "step": skill_name}


# ---------------------------------------------------------------------------
# 删除
# ---------------------------------------------------------------------------

_delete_lock = asyncio.Lock()


@router.delete("/{wf_id}")
async def delete(wf_id: str) -> dict:
    """删除工作流。"""
    async with _delete_lock:
        try:
            return await _do_delete(wf_id)
        except Exception as e:
            log.error("Delete workflow %s failed: %s", wf_id, str(e))
            raise


async def _do_delete(wf_id: str) -> dict:
    """删除工作流的实际逻辑：先取消 task，再删 DB 记录，最后后台异步删除文件。"""
    # Cancel task
    task = _tasks.pop(wf_id, None)
    if task and not task.done():
        task.cancel()
        try:
            await asyncio.wait_for(task, timeout=5)
        except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
            pass

    # Cancel claude process
    try:
        await claude_runner.cancel(wf_id)
    except Exception:
        pass

    # Delete DB records with retry
    workspace_dir = None
    for attempt in range(3):
        db = await get_db()
        try:
            row = await db.execute("SELECT workspace_dir FROM workflows WHERE id=?", (wf_id,))
            wf = await row.fetchone()
            if wf:
                workspace_dir = wf[0]

            await db.execute("DELETE FROM workflow_logs WHERE workflow_id=?", (wf_id,))
            await db.execute("DELETE FROM workflow_steps WHERE workflow_id=?", (wf_id,))
            await db.execute("DELETE FROM checkpoints WHERE workflow_id=?", (wf_id,))
            await db.execute("DELETE FROM workflows WHERE id=?", (wf_id,))
            await db.commit()

            # Successfully deleted
            await db.close()
            break
        except Exception as e:
            if "locked" in str(e).lower() and attempt < 2:
                await asyncio.sleep(0.5 + attempt)
                # close db and retry
                await db.close()
                continue
            log.warning("DB delete failed for %s (attempt %d): %s", wf_id, attempt, e)
            if attempt == 2:
                raise
            await db.close()
            continue

    # Schedule workspace cleanup in background
    if workspace_dir:
        asyncio.create_task(_cleanup_workspace(workspace_dir, wf_id))

    return {"status": "deleted"}


async def _cleanup_workspace(workspace_dir: str, wf_id: str):
    """后台异步删除工作区目录，处理各种权限问题。"""
    import shutil
    import subprocess
    import logging
    from pathlib import Path
    _log = logging.getLogger(__name__)

    ws_path = Path(workspace_dir)
    if not ws_path.exists() or not ws_path.is_dir():
        return

    # Wait a moment for file handles to release
    await asyncio.sleep(1)

    # Try shutil.rmtree first
    try:
        shutil.rmtree(str(ws_path), ignore_errors=True)
    except Exception:
        pass

    if not ws_path.exists():
        _log.info("Deleted workspace: %s", ws_path)
        return

    # Try Windows rd command
    await asyncio.sleep(3)
    try:
        subprocess.run(f'rd /s /q "{ws_path}"', shell=True, capture_output=True, timeout=30)
    except Exception:
        pass

    if not ws_path.exists():
        _log.info("Deleted workspace (rd): %s", ws_path)
        return

    # Force remove files individually
    for f in ws_path.rglob("*"):
        if f.is_file():
            try:
                f.chmod(0o777)
                f.unlink()
            except Exception:
                pass

    for d in sorted(ws_path.rglob("*"), reverse=True):
        if d.is_dir():
            try:
                d.rmdir()
            except Exception:
                pass

    try:
        ws_path.rmdir()
    except Exception:
        pass

    try:
        pass
    except Exception:
        pass

    if ws_path.exists():
        _log.warning("Workspace not fully deleted (will retry on next startup): %s", ws_path)

        try:
            cleanup_file = Path(workspace_dir).parent / "_pending_cleanup.txt"
            with open(cleanup_file, "a", encoding="utf-8") as f:
                f.write(str(ws_path) + "\n")
        except Exception:
            return
    else:
        _log.info("Deleted workspace (force): %s", ws_path)


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------

_EXPORT_SKIP_DIRS = frozenset({
    'node_modules', '.git', '_templates', '_editor_backup',
    '__pycache__', '_sandbox', '_tmp', '_utils',
})
_EXPORT_SKIP_EXTS = frozenset({
    '.bbl', '.fls', '.lot', '.pyc', '.log', '.blg',
    '.lof', '.toc', '.fdb_latexmk', '.synctex.gz',
    '.vrb', '.xdv', '.nav', '.out', '.snm', '.aux',
})
_EXPORT_SKIP_NAMES = frozenset({'CLAUDE.md', '_created_files.json'})


def _should_include_file(rel: Path) -> bool:
    """判断文件是否应包含在导出 zip 中。"""
    parts = rel.parts

    # Skip hidden directories/files
    if any(part.startswith('.') for part in parts):
        return False

    # Skip known skip directories
    if any(part in _EXPORT_SKIP_DIRS for part in parts):
        return False

    # Skip paper backup directories
    if any(part.startswith('paper_backup') or part.startswith('paper-backup') for part in parts):
        return False

    # Skip known extensions
    if rel.suffix.lower() in _EXPORT_SKIP_EXTS:
        return False

    # Skip known filenames
    if rel.name in _EXPORT_SKIP_NAMES:
        return False

    return True


def _build_export_zip(zip_path, wf_id, workspace, manifest):
    """构建导出 zip 文件（同步，在线程池中调用）。"""
    with zipfile.ZipFile(zip_path, 'w', compresslevel=zipfile.ZIP_DEFLATED) as zf:
        manifest_json = json.dumps(manifest, indent=2, ensure_ascii=False, default=str)
        zf.writestr("manifest.json", manifest_json)

        # Add workspace files
        if workspace and workspace.exists() and workspace.is_dir():
            for p in sorted(workspace.rglob("*")):
                if not p.is_file():
                    continue
                rel = p.relative_to(workspace)
                if not _should_include_file(rel):
                    continue

                # Skip files > 200MB
                try:
                    if p.stat().st_size > 209715200:
                        continue
                except OSError:
                    continue

                arcname = f"workspace/{rel.as_posix()}"
                zf.write(p, arcname)


@router.get("/{wf_id}/export")
async def export_one(wf_id: str):
    """导出工作流为 zip，包含 DB 元数据 + 工作区文件。"""
    from starlette.background import BackgroundTask

    # Get DB data
    db_data = await export_workflow_data(wf_id)
    if not db_data:
        raise HTTPException(404, "Workflow not found")

    # Get workspace path
    db = await get_db()
    try:
        cur = await db.execute("SELECT workspace_dir FROM workflows WHERE id=?", (wf_id,))
        row = await cur.fetchone()
        workspace = Path(row["workspace_dir"]) if row and row["workspace_dir"] else None
    finally:
        await db.close()

    # Build title-safe filename
    title_safe = "".join(
        c for c in db_data["workflow"]["title"][:30] if c.isalnum() or c in " _-"
    ).strip() or "workflow"
    date_str = datetime.now().strftime("%Y%m%d_%H%M%S")

    manifest = {
        "version": "1.0",
        "exported_at": datetime.now().isoformat(),
        "app_version": "1.0.0",
        **db_data,
    }

    # Create temp file
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".zip")
    tmp.close()
    tmp_path = tmp.name

    loop = asyncio.get_event_loop()
    await loop.run_in_executor(
        None, _build_export_zip, tmp_path, wf_id, workspace, manifest
    )

    filename = f"MHAgent_{title_safe}_{date_str}.zip"

    def _cleanup():
        try:
            Path(tmp_path).unlink(missing_ok=True)
        except Exception:
            pass

    # RFC 6266 Content-Disposition header
    from urllib.parse import quote
    filename_ascii = filename.encode("ascii", errors="ignore").decode("ascii") or "MHAgent_export.zip"
    filename_utf8 = quote(filename, safe="")
    cd_header = f'attachment; filename="{filename_ascii}"; filename*=UTF-8\'\'{filename_utf8}'

    return FileResponse(
        tmp_path,
        filename=filename_ascii,
        media_type="application/zip",
        headers={"Content-Disposition": cd_header},
        background=BackgroundTask(_cleanup),
    )


# ---------------------------------------------------------------------------
# 批量导出
# ---------------------------------------------------------------------------

from pydantic import BaseModel as _BaseModel


class _BatchExportRequest(_BaseModel):
    ids: list[str]


@router.post("/export-batch")
async def export_batch(body: _BatchExportRequest):
    """批量导出多个工作流为单独 zip。"""
    from starlette.background import BackgroundTask

    if not body.ids:
        raise HTTPException(400, "ids 不能为空")
    if len(body.ids) > 50:
        raise HTTPException(400, "一次最多导出 50 个工作流")

    batch_items = []

    for wf_id in body.ids:
        db_data = await export_workflow_data(wf_id)
        if not db_data:
            continue

        db = await get_db()
        try:
            cur = await db.execute("SELECT workspace_dir FROM workflows WHERE id=?", (wf_id,))
            row = await cur.fetchone()
            workspace = Path(row["workspace_dir"]) if row and row["workspace_dir"] else None
        finally:
            await db.close()

        batch_items.append({
            "db_data": db_data,
            "workspace": workspace,
        })

    if not batch_items:
        raise HTTPException(404, "没有找到可导出的工作流")

    # Build batch zip
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".zip")
    tmp.close()
    tmp_path = tmp.name

    def _build_batch():
        with zipfile.ZipFile(tmp_path, 'w', compresslevel=zipfile.ZIP_DEFLATED) as zf:
            for item in batch_items:
                wf = item["db_data"]["workflow"]
                prefix = "".join(
                    c for c in wf.get("title", wf["id"]) if c.isalnum() or c in " _-"
                ).strip()[:12]
                if not prefix:
                    prefix = wf["id"]

                manifest = {
                    "version": "1.0",
                    "exported_at": datetime.now().isoformat(),
                    "app_version": "1.0.0",
                    **item["db_data"],
                }
                zf.writestr(f"{prefix}/manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False, default=str))

                workspace = item["workspace"]
                if workspace and workspace.exists() and workspace.is_dir():
                    for p in sorted(workspace.rglob("*")):
                        if not p.is_file():
                            continue
                        rel = p.relative_to(workspace)
                        if not _should_include_file(rel):
                            continue
                        try:
                            if p.stat().st_size > 209715200:
                                continue
                        except OSError:
                            continue
                        arcname = f"{prefix}/workspace/{rel.as_posix()}"
                        zf.write(p, arcname)

    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, _build_batch)

    date_str = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"MHAgent_batch_{date_str}.zip"

    def _cleanup():
        try:
            Path(tmp_path).unlink(missing_ok=True)
        except Exception:
            pass

    from urllib.parse import quote as _quote
    _fn_ascii = filename.encode("ascii", errors="ignore").decode("ascii") or "MHAgent_batch_export.zip"
    _fn_utf8 = _quote(filename, safe="")
    _cd = f'attachment; filename="{_fn_ascii}"; filename*=UTF-8\'\'{_fn_utf8}'

    return FileResponse(
        tmp_path,
        filename=_fn_ascii,
        media_type="application/zip",
        headers={"Content-Disposition": _cd},
        background=BackgroundTask(_cleanup),
    )


# ---------------------------------------------------------------------------
# 导入
# ---------------------------------------------------------------------------

@router.post("/import")
async def import_workflows(file: UploadFile):
    """从 zip 文件导入工作流，支持单个或多个工作流 zip。"""
    if not file.filename.lower().endswith(".zip"):
        raise HTTPException(400, "请上传 .zip 文件")

    content = await file.read()
    if len(content) > 2147483648:
        raise HTTPException(400, "文件不能超过 2GB")

    tmp_zip = tempfile.NamedTemporaryFile(delete=False, suffix=".zip")
    tmp_zip.write(content)
    tmp_zip.close()

    imported = []

    try:
        zf = zipfile.ZipFile(tmp_zip.name, "r")
        names = zf.namelist()

        # Find all manifest.json files
        manifests = [n for n in names if n.endswith("manifest.json") and n.count("/") <= 1 and not n.startswith("workspace/")]

        if not manifests:
            raise HTTPException(400, "zip 内未找到 manifest.json，不是有效的导出文件")

        for manifest_path in manifests:
            try:
                manifest_raw = zf.read(manifest_path).decode("utf-8")
                manifest = json.loads(manifest_raw)
            except (json.JSONDecodeError, UnicodeDecodeError) as e:
                log.warning("Failed to parse %s: %s", manifest_path, e)
                continue

            wf_data = manifest.get("workflow")
            if not wf_data or not wf_data.get("template") or not wf_data.get("title"):
                log.warning("Invalid manifest in %s: missing workflow/template/title", manifest_path)
                continue

            old_id = wf_data.get("id", "unknown")
            new_id = uuid.uuid4().hex[:12]

            # Extract workspace files
            ws_prefix = manifest_path.rsplit("/", 1)[0] + "/workspace/" if "/" in manifest_path else "workspace/"
            parent_dir = Path(WORKSPACES_DIR)
            new_ws = parent_dir / new_id
            new_ws.mkdir(parents=True, exist_ok=True)

            file_count = 0
            for name in names:
                if name.startswith(ws_prefix) and not name.endswith("/"):
                    rel_path = name[len(ws_prefix):]
                    # Security: prevent path traversal
                    dest = (new_ws / rel_path).resolve()
                    if not str(dest).startswith(str(new_ws.resolve())):
                        log.warning("Skipping path traversal attempt: %s", name)
                        continue
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(name) as src, open(dest, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    file_count += 1

            # Deduplicate title
            db = await get_db()
            try:
                cur = await db.execute(
                    "SELECT title FROM workflows WHERE title=? OR title LIKE ?",
                    (wf_data["title"], f"{wf_data['title']}（%"),
                )
                existing_titles = {row["title"] for row in await cur.fetchall()}
            finally:
                await db.close()

            candidate = wf_data["title"]
            n = 2
            while candidate in existing_titles:
                candidate = f"{wf_data['title']}（{n}）"
                n += 2

            # Normalize status for import
            safe_status = wf_data.get("status", "pending")
            if safe_status in ("running", "waiting_checkpoint"):
                safe_status = "pending"

            wf_data_copy = {**wf_data, "title": candidate, "status": safe_status}

            manifest_copy = {**manifest, "workflow": wf_data_copy}
            steps = manifest_copy.get("steps", [])
            for s in steps:
                if s.get("status") in ("running", "waiting_checkpoint"):
                    s["status"] = "pending"

            try:
                await import_workflow_data(manifest_copy, new_id, str(new_ws))
            except Exception as e:
                log.error("Failed to import workflow %s to DB: %s", old_id, e)
                shutil.rmtree(str(new_ws), ignore_errors=True)
                continue

            imported.append({
                "old_id": old_id,
                "new_id": new_id,
                "title": candidate,
                "template": wf_data.get("template"),
                "files": file_count,
            })
            log.info("Imported workflow: %s -> %s (%s, %d files)", old_id, new_id, candidate, file_count)

        zf.close()
    except zipfile.BadZipFile:
        raise HTTPException(400, "无效的 zip 文件")
    finally:
        try:
            Path(tmp_zip.name).unlink(missing_ok=True)
        except Exception:
            pass

    if not imported:
        raise HTTPException(400, "zip 里没有找到有效的工作流数据")

    return {"imported": imported, "count": len(imported)}
