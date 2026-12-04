# core/websockets.py
import logging
from typing import Any

from fastapi import WebSocket

logger = logging.getLogger("rutas_digitales.websockets")


class ConnectionManager:
    def __init__(self) -> None:
        self.active_connections: dict[str, WebSocket] = {}
        self.admin_connections: set[WebSocket] = set()

    async def connect(self, websocket: WebSocket, technician_id: str) -> None:
        await websocket.accept()
        self.active_connections[technician_id] = websocket

    def disconnect(self, technician_id: str) -> None:
        self.active_connections.pop(technician_id, None)

    async def notify_technician(
        self,
        technician_id: str,
        message: dict[str, Any],
    ) -> None:
        websocket = self.active_connections.get(technician_id)
        if not websocket:
            return
        try:
            await websocket.send_json(message)
        except Exception as exc:
            logger.warning(
                "Error enviando mensaje WS al técnico %s: %s",
                technician_id,
                exc,
            )
            self.disconnect(technician_id)

    async def connect_admin(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self.admin_connections.add(websocket)

    def disconnect_admin(self, websocket: WebSocket) -> None:
        self.admin_connections.discard(websocket)

    async def notify_admins(self, message: dict[str, Any]) -> None:
        dead_sockets: list[WebSocket] = []
        for websocket in list(self.admin_connections):
            try:
                await websocket.send_json(message)
            except Exception as exc:
                logger.warning("Error enviando actualización WS a admin: %s", exc)
                dead_sockets.append(websocket)

        for websocket in dead_sockets:
            self.disconnect_admin(websocket)


manager = ConnectionManager()