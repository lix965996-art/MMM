"""WebSocket 路由 — 实时推送工作流状态"""
from __future__ import annotations

import logging
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

log = logging.getLogger(__name__)

router = APIRouter(tags=["ws"])


class ConnectionManager:
    """管理 WebSocket 连接，支持按 workflow_id 分组广播"""

    def __init__(self):
        self.active_connections: dict[str, list[WebSocket]] = {}

    async def connect(self, ws: WebSocket, workflow_id: str):
        await ws.accept()
        self.active_connections.setdefault(workflow_id, []).append(ws)
        log.info("WS connected: workflow=%s total=%d", workflow_id, len(self.active_connections[workflow_id]))

    def disconnect(self, ws: WebSocket, workflow_id: str):
        conns = self.active_connections.get(workflow_id, [])
        if ws in conns:
            conns.remove(ws)
        if not conns:
            self.active_connections.pop(workflow_id, None)
        log.info("WS disconnected: workflow=%s remaining=%d", workflow_id, len(conns))

    async def broadcast(self, workflow_id: str, message: dict):
        """向指定工作流的所有连接广播消息"""
        conns = self.active_connections.get(workflow_id, [])
        dead: list[WebSocket] = []
        for ws in conns:
            try:
                await ws.send_json(message)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws, workflow_id)


manager = ConnectionManager()


@router.websocket("/ws/{workflow_id}")
async def ws_endpoint(ws: WebSocket, workflow_id: str):
    """WebSocket 端点 — 客户端连接后实时接收工作流事件"""
    await manager.connect(ws, workflow_id)
    try:
        while True:
            # 保持连接，接收客户端心跳或指令
            data = await ws.receive_text()
            log.debug("WS received from %s: %s", workflow_id, data)
    except WebSocketDisconnect:
        manager.disconnect(ws, workflow_id)
    except Exception:
        manager.disconnect(ws, workflow_id)
