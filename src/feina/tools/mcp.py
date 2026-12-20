import asyncio
import logging
from contextlib import asynccontextmanager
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
    def __init__(self, registry, opener=open_session):
        self.registry = registry
        self.open = opener
        self.workers = {}
        self.status = {}
        self.lock = asyncio.Lock()

    def snapshot(self):
        return dict(self.status)

    async def replace(self, servers):
        async with self.lock:
            for task in self.workers.values():
                task.cancel()
            await asyncio.gather(*self.workers.values(), return_exceptions=True)
            self.status = {name: "连接中" for name in servers}
            self.workers = {
                name: asyncio.create_task(self.watch(name, url)) for name, url in servers.items()
            }

    async def close(self):
        await self.replace({})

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
                                        t.inputSchema,
                                        partial(call, session, t.name),
                                    )
                                    for t in result.tools
                                )
                                cursor = result.nextCursor
                                if not cursor:
                                    break
                        self.registry.replace(group, tools)
                        self.status[name] = f"已连接 · {len(tools)} 个工具"
                        await asyncio.sleep(15)
            except Exception as exc:
                logging.getLogger(__name__).warning("mcp_retry %s", type(exc).__name__)
                self.status[name] = "离线，稍后重连"
            finally:
                self.registry.remove(group)
            await asyncio.sleep(8)
