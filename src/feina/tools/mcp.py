import asyncio
import logging
from contextlib import asynccontextmanager
from copy import deepcopy
from functools import partial

from pydantic import Field, field_validator

from feina.config import Record, endpoint

from . import Tool


class Servers(Record):
    servers: dict[str, str] = Field(default_factory=dict, max_length=12)

    @field_validator("servers")
    @classmethod
    def check(cls, items):
        for name, url in items.items():
            if not name.isidentifier() or len(name) > 32:
                raise ValueError("连接名请使用字母、数字和下划线")
            endpoint(url)
        return items


@asynccontextmanager
async def open_session(url):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async with (
        streamable_http_client(url) as (read, write, _),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        yield session


class Connections:
    def __init__(self, registry, opener=open_session, *, refresh=15, retry=8):
        self.refresh = refresh
        self.retry = retry
        self.closed = False
        self.stopping = False
        self.registry = registry
        self.open = opener
        self.workers = {}
        self.status = {}
        self.lock = asyncio.Lock()

    def snapshot(self):
        return dict(self.status)

    async def _stop(self):
        # Withdraw the whole directory before waiting. A refresh must not publish it again.
        self.stopping = True
        try:
            await self.registry.retire(*("mcp." + name for name in self.workers))
        finally:
            for task in self.workers.values():
                task.cancel()
            if self.workers:
                done, pending = await asyncio.wait(self.workers.values(), timeout=5)
                for task in done:
                    if not task.cancelled():
                        task.result()
                if pending:
                    raise RuntimeError("MCP 连接未退出")
            self.status.clear()
        self.workers.clear()
        self.stopping = False

    async def replace(self, servers):
        async with self.lock:
            if self.closed:
                raise RuntimeError("MCP 服务已关闭")
            await self._stop()
            if self.closed:
                return
            self.status = {name: "连接中" for name in servers}
            self.workers = {
                name: asyncio.create_task(self.watch(name, url)) for name, url in servers.items()
            }

    async def close(self):
        self.closed = True
        async with self.lock:
            await self._stop()

    async def watch(self, name, url):
        group = "mcp." + name
        while True:
            try:
                async with self.open(url) as session:

                    async def call(session, tool, args):
                        result = await session.call_tool(tool, arguments=args)
                        if result.isError:
                            raise ValueError("MCP 工具执行失败")
                        return result.model_dump(mode="json", exclude_none=True)

                    current = {}
                    while True:
                        tools = []
                        cursor = None
                        async with asyncio.timeout(12):
                            for _ in range(32):
                                result = await session.list_tools(cursor=cursor)
                                tools.extend(
                                    Tool(
                                        t.name,
                                        t.description or t.name,
                                        deepcopy(t.inputSchema),
                                        partial(call, session, t.name),
                                        readonly=getattr(
                                            getattr(t, "annotations", None), "readOnlyHint", False
                                        )
                                        is True,
                                    )
                                    for t in result.tools
                                )
                                cursor = result.nextCursor
                                if not cursor:
                                    break
                        if self.stopping:
                            # Keep the session alive for dispatched calls until _stop cancels us.
                            await asyncio.Future()
                        # Within one session a refresh can reuse unchanged declarations.
                        refreshed = []
                        for tool in tools:
                            previous = current.get(tool.name)
                            if previous and (
                                previous.description,
                                previous.schema,
                                previous.readonly,
                            ) == (tool.description, tool.schema, tool.readonly):
                                tool = previous
                            refreshed.append(tool)
                        self.registry.replace(group, refreshed)
                        current = {tool.name: tool for tool in refreshed}
                        self.status[name] = f"已连接 · {len(tools)} 个工具"
                        await asyncio.sleep(self.refresh)
            except Exception as exc:
                logging.getLogger(__name__).warning("mcp_retry %s", type(exc).__name__)
                self.status[name] = "离线，稍后重连"
            finally:
                self.registry.remove(group)
            if self.stopping:
                return
            await asyncio.sleep(self.retry)
