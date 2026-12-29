"""Optional loopback-only MCP example. A fresh server starts a new expedition."""

from argparse import ArgumentParser
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

if __name__ == "__main__":
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from feina.studio.streamer.stars import Expedition as Expedition


def game_server(port=9290):
    world = Expedition()
    server = FastMCP(
        "星图航线", host="127.0.0.1", port=port, stateless_http=True, json_response=True
    )

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def scan() -> dict[str, Any]:
        """查看星图。收集 missing 中的碎片后回到港口。routes 是目的地和消耗，补给站提供一次 supply 能量。"""
        return dict(world.state(), map="stars")

    @server.tool()
    async def fly(destination: str, revision: int) -> dict[str, Any]:
        """使用最近一次 scan 的 revision 飞往 routes 中的一个目的地。到达即拾取碎片。won 或 lost 时结束活动。"""
        return dict(world.fly(destination, revision), map="stars")

    return server


if __name__ == "__main__":
    parser = ArgumentParser(description="启动一局本地星图航线")
    parser.add_argument("--port", default=9290, type=int)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("端口需在 1 至 65535 之间")
    print(f"在「工具与曲库」的 MCP 服务添加一行 stars http://127.0.0.1:{args.port}/mcp", flush=True)
    game_server(args.port).run(transport="streamable-http")
