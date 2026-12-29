from dataclasses import dataclass, field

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


def compare(world):
    """Only the built-in map has known costs. Do not simulate by calling real tools."""
    if world.get("map") != "stars" or world.get("status") != "playing":
        return None
    g = Expedition(
        world["location"],
        world["energy"],
        world["revision"],
        set(world["missing"]),
        world["supply"],
    )
    path = ["补给站"] if g.supply and g.location != "补给站" else []
    path += [place for place in ["月湾", "碎星带"] if place in g.missing] + ["港口"]
    for place in path:
        if g.status != "playing":
            return None
        g.fly(place, g.revision)
    if g.status != "won":
        return None
    return f"从{world['location']}出发，按{'、'.join(path)}的路线，预计回港还剩 {g.energy} 格能量。"
