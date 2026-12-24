"""Activation-scoped ASGI applications behind the host's three permanent sockets."""

import asyncio

from fastapi.responses import JSONResponse

from . import create


async def offline(scope, receive, send):
    if scope["type"] == "websocket":
        return await send({"type": "websocket.close", "code": 1013})
    await JSONResponse({"error": "工作台网关未启用"}, 503)(scope, receive, send)


class Applications:
    def __init__(self, root, studio, management):
        self.closing = asyncio.Event()
        self.roles = {role: create(role, root, studio, management) for role in studio.ports}
        for app in self.roles.values():
            app.state.closing = self.closing
        self.requests = 0
        self.idle = asyncio.Event()
        self.idle.set()

    async def serve(self, role, scope, receive, send):
        if self.closing.is_set():
            return await offline(scope, receive, send)
        self.requests += 1
        self.idle.clear()
        try:
            await self.roles[role](scope, receive, send)
        finally:
            self.requests -= 1
            if not self.requests:
                self.idle.set()

    async def close(self):
        self.closing.set()
        async with asyncio.timeout(121):
            await self.idle.wait()
