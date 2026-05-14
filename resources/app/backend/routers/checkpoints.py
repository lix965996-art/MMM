"""Checkpoints 路由 — 人工检查点查询与确认"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from models.schemas import CheckpointResponse
from services.state_store import get_db
from services.workflow_engine import resolve_checkpoint

router = APIRouter(prefix="/api/workflows", tags=["checkpoints"])


@router.get("/{wf_id}/checkpoints/current")
async def get_current_checkpoint(wf_id: str):
    """获取工作流当前等待确认的检查点信息"""
    db = await get_db()
    try:
        from services.state_store import get_workflow
        wf = await get_workflow(db, wf_id)
        if not wf:
            raise HTTPException(status_code=404, detail="Workflow not found")

        # 查找处于 waiting_checkpoint 状态的步骤
        for step in wf.get("steps", []):
            if step.get("status") == "waiting_checkpoint":
                return {
                    "checkpoint_type": step.get("checkpoint_type"),
                    "step_name": step.get("skill_name"),
                    "data": step.get("output_files", []),
                }

        return {"checkpoint_type": None, "step_name": None, "data": {}}
    finally:
        await db.close()


@router.post("/{wf_id}/checkpoints/resolve")
async def resolve(wf_id: str, body: CheckpointResponse):
    """确认检查点，继续执行工作流"""
    try:
        result = await resolve_checkpoint(wf_id, body)
        return result
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
