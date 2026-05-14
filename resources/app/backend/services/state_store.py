"""状态存储 — SQLite 数据库操作"""
from __future__ import annotations

import aiosqlite
import json
import logging
from pathlib import Path
from datetime import datetime
from typing import Dict, List, Optional

from config import DB_PATH

log = logging.getLogger(__name__)

# 数据库路径
_schema_path = Path(__file__).resolve().parent.parent / "db" / "schema.sql"


async def get_db():
    """获取数据库连接"""
    db = await aiosqlite.connect(str(DB_PATH))
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA journal_mode=WAL")
    await db.execute("PRAGMA busy_timeout=30000")
    return db


async def init_db():
    """初始化数据库"""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = await get_db()
    schema = _schema_path.read_text(encoding="utf-8")
    await db.executescript(schema)

    try:
        await db.execute("SELECT enable_checkpoints FROM workflows LIMIT 1")
    except Exception:
        await db.execute("ALTER TABLE workflows ADD COLUMN enable_checkpoints INTEGER DEFAULT 0")
        await db.commit()

    # 清理残留的 claude 进程
    import subprocess
    import platform
    import logging
    log = logging.getLogger(__name__)
    try:
        if platform.system() == "Windows":
            result = subprocess.run(
                ["taskkill", "/F", "/IM", "claude.exe", "/T"],
                capture_output=True, timeout=10
            )
            if result.returncode == 0:
                log.info("Killed orphan claude processes on restart")
        else:
            subprocess.run(["pkill", "-f", "claude.*-p"], capture_output=True, timeout=10)
    except Exception as e:
        log.debug("No orphan claude processes to kill: %s", e)

    # 将 running 状态重置为 paused
    await db.execute(
        "UPDATE workflows SET status='paused', updated_at=CURRENT_TIMESTAMP WHERE status='running'"
    )
    await db.execute(
        "UPDATE workflow_steps SET status='pending', error_message=NULL WHERE status='running'"
    )
    await db.commit()

    # 查询需要恢复的工作流（最近 1 小时内 paused 的）
    cur = await db.execute(
        "SELECT id FROM workflows WHERE status='paused' AND updated_at > datetime('now', '-1 hour')"
    )
    rows = await cur.fetchall()
    _workflows_to_resume[:] = [row["id"] for row in rows]
    if _workflows_to_resume:
        log.info("Found %d workflows to resume after restart: %s", len(_workflows_to_resume), _workflows_to_resume)

    await db.close()
    await _startup_cleanup()


async def _startup_cleanup():
    """启动时清理：处理上次未完成的工作区清理任务"""
    import shutil
    from config import WORKSPACES_DIR
    try:
        cleanup_file = WORKSPACES_DIR / "_pending_cleanup.txt"
        if not cleanup_file.exists():
            return
        paths = cleanup_file.read_text(encoding="utf-8").strip().splitlines()
        count = 0
        for p in paths:
            p = p.strip()
            if not p:
                continue
            ws = Path(p)
            try:
                shutil.rmtree(str(ws), ignore_errors=True)
                count += 1
            except Exception:
                pass
        cleanup_file.unlink(missing_ok=True)
        log.info("Startup cleanup: removed %d leftover workspaces", count)
    except Exception as e:
        log.warning("Startup cleanup failed: %s", e)


_workflows_to_resume: List[str] = []


def get_workflows_to_resume() -> List[str]:
    """返回需要恢复的工作流 ID 列表，调用后清空。"""
    ids = _workflows_to_resume[:]
    _workflows_to_resume.clear()
    return ids


async def create_workflow(db, wf):
    """创建工作流"""
    await db.execute(
        """INSERT INTO workflows (id, template, title, params, status, enable_checkpoints, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (wf["id"], wf["template"], wf["title"],
         json.dumps(wf.get("params", {})), wf.get("status", "pending"),
         1 if wf.get("enable_checkpoints") else 0,
         wf.get("created_at"), wf.get("updated_at"))
    )
    await db.commit()


async def update_workflow(db, wf_id, **fields):
    """更新工作流字段，带重试逻辑应对并发锁竞争。"""
    import asyncio
    import logging
    log = logging.getLogger(__name__)
    sets = ", ".join(f"{k}=?" for k in fields)
    vals = list(fields.values()) + [wf_id]
    for attempt in range(3):
        try:
            await db.execute(f"UPDATE workflows SET {sets}, updated_at=CURRENT_TIMESTAMP WHERE id=?", vals)
            await db.commit()
            return
        except Exception as e:
            if "locked" in str(e).lower() and attempt < 2:
                log.warning("DB locked updating workflow %s (attempt %d/3), retrying...", wf_id, attempt + 1)
                await asyncio.sleep(1 + attempt)
            else:
                raise


async def get_workflow(db, wf_id):
    """获取工作流"""
    cursor = await db.execute("SELECT * FROM workflows WHERE id = ?", (wf_id,))
    row = await cursor.fetchone()
    if not row:
        return None
    wf = dict(row)
    if wf.get("params"):
        wf["params"] = json.loads(wf["params"])
    else:
        wf["params"] = {}

    # 获取步骤
    cursor = await db.execute(
        "SELECT * FROM workflow_steps WHERE workflow_id = ? ORDER BY step_order",
        (wf_id,)
    )
    steps = await cursor.fetchall()
    wf["steps"] = []
    for s in steps:
        step = dict(s)
        if step.get("output_files"):
            step["output_files"] = json.loads(step["output_files"])
        else:
            step["output_files"] = []
        step["has_checkpoint"] = bool(step.get("has_checkpoint"))
        wf["steps"].append(step)

    return wf


async def list_workflows(db):
    """列出所有工作流"""
    cursor = await db.execute(
        "SELECT * FROM workflows ORDER BY updated_at DESC"
    )
    rows = await cursor.fetchall()
    result = []
    for row in rows:
        wf = dict(row)
        if wf.get("params"):
            wf["params"] = json.loads(wf["params"])
        else:
            wf["params"] = {}

        # 获取步骤
        cursor2 = await db.execute(
            "SELECT * FROM workflow_steps WHERE workflow_id = ? ORDER BY step_order",
            (wf["id"],)
        )
        steps = await cursor2.fetchall()
        wf["steps"] = []
        for s in steps:
            step = dict(s)
            if step.get("output_files"):
                step["output_files"] = json.loads(step["output_files"])
            else:
                step["output_files"] = []
            step["has_checkpoint"] = bool(step.get("has_checkpoint"))
            wf["steps"].append(step)

        result.append(wf)
    return result


async def get_all_settings() -> Dict[str, str]:
    """获取所有设置"""
    db = await get_db()
    try:
        cursor = await db.execute("SELECT key, value FROM settings")
        rows = await cursor.fetchall()
        return {row["key"]: row["value"] for row in rows}
    finally:
        await db.close()


async def save_settings(data: Dict[str, str]):
    """保存设置"""
    db = await get_db()
    try:
        for key, value in data.items():
            await db.execute(
                "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=CURRENT_TIMESTAMP",
                (key, value)
            )
        await db.commit()
    finally:
        await db.close()


async def get_setting(key: str, default=None):
    """获取单个设置"""
    db = await get_db()
    try:
        cursor = await db.execute("SELECT value FROM settings WHERE key=?", (key,))
        row = await cursor.fetchone()
        return row["value"] if row else default
    finally:
        await db.close()


async def export_workflow_data(wf_id: str):
    """导出工作流数据"""
    db = await get_db()
    try:
        cursor = await db.execute("SELECT * FROM workflows WHERE id = ?", (wf_id,))
        wf_row = await cursor.fetchone()
        if not wf_row:
            return None
        wf = dict(wf_row)
        if wf.get("params"):
            wf["params"] = json.loads(wf["params"])

        cursor = await db.execute(
            "SELECT * FROM workflow_steps WHERE workflow_id = ? ORDER BY step_order",
            (wf_id,)
        )
        steps = []
        for row in await cursor.fetchall():
            s = dict(row)
            if s.get("output_files"):
                s["output_files"] = json.loads(s["output_files"])
            s["has_checkpoint"] = bool(s.get("has_checkpoint"))
            steps.append(s)

        cursor = await db.execute(
            "SELECT * FROM workflow_logs WHERE workflow_id = ? ORDER BY created_at",
            (wf_id,)
        )
        logs = [dict(l) for l in await cursor.fetchall()]

        return {
            "workflow": wf,
            "steps": steps,
            "logs": logs,
        }
    finally:
        await db.close()


async def import_workflow_data(data: Dict, new_id: str, workspace_dir: str):
    """导入工作流数据"""
    db = await get_db()
    try:
        wf = data["workflow"]
        await db.execute(
            """INSERT INTO workflows (id, template, title, params, status, current_step, workspace_dir, enable_checkpoints, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (new_id, wf["template"], wf["title"], json.dumps(wf.get("params", {})),
             "pending", None, workspace_dir, int(wf.get("enable_checkpoints", 0)),
             datetime.now().isoformat(), datetime.now().isoformat())
        )

        for step in data.get("steps", []):
            await db.execute(
                """INSERT INTO workflow_steps (workflow_id, skill_name, display_name, step_order, status, has_checkpoint, checkpoint_type, output_files)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (new_id, step["skill_name"], step.get("display_name"),
                 step.get("step_order", 0), "pending",
                 step.get("has_checkpoint", 0), step.get("checkpoint_type"),
                 step.get("output_files", "[]"))
            )

        for entry in data.get("logs", []):
            await db.execute(
                """INSERT INTO workflow_logs (workflow_id, step_name, level, message, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (new_id, entry.get("step_name"), entry.get("level", "info"),
                 entry.get("message"), entry.get("created_at"))
            )

        await db.commit()
    finally:
        await db.close()
