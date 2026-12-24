"""Optional loopback-only MCP example. A fresh server starts a new expedition."""

from argparse import ArgumentParser
from dataclasses import dataclass, field
from typing import Any

from mcp.server.fastmcp import FastMCP

ROUTES = {
    "港口": {"月湾": 2, "碎星带": 3, "补给站": 1},
    "月湾": {"碎星带": 1, "补给站": 1, "港口": 2},
    "碎星带": {"月湾": 1, "补给站": 1, "港口": 3},
    "补给站": {"港口": 1, "月湾": 1, "碎星带": 1},
}


@dataclass
class Expedition:
    location: str = "港口"
    energy: int = 6
    revision: int = 0
    missing: set[str] = field(default_factory=lambda: {"月湾", "碎星带"})
    supply: int = 2

    @property
    def status(self):
        if not self.missing and self.location == "港口":
            return "won"
        return "lost" if self.energy < min(ROUTES[self.location].values()) else "playing"

    def state(self, note=""):
        return dict(
            location=self.location,
            revision=self.revision,
            energy=self.energy,
            missing=sorted(self.missing),
            routes=ROUTES[self.location].copy(),
            supply=self.supply,
            status=self.status,
            note=note,
        )

    def fly(self, destination, revision):
        if self.status != "playing":
            return self.state("本局结束")
        if revision != self.revision:
            return self.state("状态已变化，本次未移动")
        cost = ROUTES[self.location].get(destination)
        if not cost or self.energy < cost:
            return self.state("航线不可用或能量不足")
        self.energy -= cost
        self.revision += 1
        self.location = destination
        self.missing.discard(destination)
        if destination == "补给站":
            self.energy += self.supply
            self.supply = 0
        return self.state("已抵达" + destination)


def game_server(port=9290):
    world = Expedition()
    server = FastMCP(
        "星图航线", host="127.0.0.1", port=port, stateless_http=True, json_response=True
    )

    @server.tool()
    async def scan() -> dict[str, Any]:
        """查看星图。收集 missing 中的碎片后回到港口。routes 是目的地和消耗，补给站提供一次 supply 能量。"""
        return world.state()

    @server.tool()
    async def fly(destination: str, revision: int) -> dict[str, Any]:
        """使用最近一次 scan 的 revision 飞往 routes 中的一个目的地。到达即拾取碎片。won 或 lost 时结束活动。"""
        return world.fly(destination, revision)

    return server


if __name__ == "__main__":
    parser = ArgumentParser(description="启动一局本地星图航线")
    parser.add_argument("--port", default=9290, type=int)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("端口需在 1 至 65535 之间")
    print(f"在「工具与曲库」的 MCP 服务添加一行 stars http://127.0.0.1:{args.port}/mcp", flush=True)
    game_server(args.port).run(transport="streamable-http")
