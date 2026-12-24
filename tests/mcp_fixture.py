"""Loopback-only Streamable HTTP fixture shared by protocol and lifecycle tests."""

import asyncio
import socket
from contextlib import asynccontextmanager

import uvicorn


@asynccontextmanager
async def echo_server():
    from mcp.server.fastmcp import FastMCP

    local = FastMCP("Rehearsal", stateless_http=True, json_response=True)

    @local.tool()
    def echo(value: str) -> str:
        return "received " + value

    async with serve_mcp(local) as url:
        yield url


@asynccontextmanager
async def serve_mcp(local):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(
            uvicorn.Config(local.streamable_http_app(), log_level="error", access_log=False)
        )
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(10):
                while not server.started:
                    if task.done():
                        task.result()
                        raise RuntimeError("MCP fixture stopped before startup")
                    await asyncio.sleep(0.04)
            yield f"http://127.0.0.1:{sock.getsockname()[1]}/mcp"
        finally:
            server.should_exit = True
            await task
