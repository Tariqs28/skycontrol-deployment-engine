"""Live deployment logs over WebSocket.

On connect the client first receives every line logged so far, then each new
line and status change as it happens. The socket closes itself once the
deployment reaches a state where it is waiting or finished.
"""

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from ...db import Deployment, SessionLocal
from ...services.deployment_engine import TERMINAL, broker

router = APIRouter(tags=["websocket"])


@router.websocket("/ws/deployments/{deployment_id}")
async def deployment_stream(websocket: WebSocket, deployment_id: str) -> None:
    await websocket.accept()
    queue = broker.subscribe(deployment_id)  # subscribe first so no line is missed
    try:
        with SessionLocal() as db:
            dep = db.get(Deployment, deployment_id)
            if dep is None:
                await websocket.send_json({"type": "error", "detail": "Deployment not found"})
                await websocket.close(code=4404)
                return
            history, status = dep.logs, dep.status
        for line in history.splitlines():
            await websocket.send_json({"type": "log", "line": line, "replay": True})
        await websocket.send_json({"type": "status", "status": status.value})
        if status in TERMINAL:
            await websocket.close()
            return
        while True:
            msg = await queue.get()
            await websocket.send_json(msg)
            if msg.get("type") == "status" and msg["status"] in {s.value for s in TERMINAL}:
                await websocket.close()
                return
    except WebSocketDisconnect:
        pass
    finally:
        broker.unsubscribe(deployment_id, queue)
