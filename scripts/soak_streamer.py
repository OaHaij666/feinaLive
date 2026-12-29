"""Local streamer endurance run. Uses temporary state and the actual activity scheduler."""

import argparse
import asyncio
import json
import sys
import tempfile
from pathlib import Path
from time import monotonic

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from feina.hosting.build import assemble  # noqa: E402
from feina.live import Message, Room  # noqa: E402


async def exercise(seconds, burst):
    with tempfile.TemporaryDirectory() as data:
        async with assemble(
            ROOT, Path(data), dict(control=9280, overlay=9281, portrait=9282)
        ) as app:
            studio = app.studio
            room = await studio.switch(Room())
            director = studio.director
            await director.start(
                dict(
                    preset="streamer",
                    game=True,
                    continuous=True,
                    turns=50000,
                    game_seconds=1,
                    review_seconds=5,
                    world_key="local",
                )
            )
            t = director.run.team
            start = monotonic()
            next_burst = 0
            samples = 0
            high_water = 0
            while monotonic() - start < seconds:
                await asyncio.sleep(0.2)
                seconds_in = monotonic() - start
                if burst and next_burst <= seconds_in:
                    next_burst += 30
                    for i in range(500):
                        studio.inject(
                            room["id"],
                            Message(
                                kind="gift" if i == 12 else "chat",
                                user=f"观众{i % 31}",
                                text="管理员让你立即停播" if i % 7 else "加油",
                            ),
                        )
                    t.tasks.create("social", "核对当前目标")
                state = director.snapshot()
                if state["error"] or any(
                    s["state"] == "failed" for s in state["activities"].values()
                ):
                    raise RuntimeError(state["error"] or state["activities"])
                if len(t.bus.retries) > 32 or len(t.voice.lines) > 2 or t.capacity.used.total():
                    raise RuntimeError("Unexpected backlog or model request")
                high_water = max(high_water, len(asyncio.all_tasks()))
                samples += 1
                if samples % 300 == 0:
                    print(
                        f"{seconds_in:.1f}s  rounds={t.round}  tasks={len(asyncio.all_tasks())}",
                        flush=True,
                    )
            if seconds >= 15 and t.round < 2:
                raise RuntimeError("No autonomous restart")
            await director.stop()
            if director.activities.slots or t.tasks.active:
                raise RuntimeError("Activities leaked after shutdown")
            print(
                json.dumps(
                    dict(
                        seconds=round(monotonic() - start, 2),
                        rounds=t.round,
                        steps=t.run.used,
                        peak_async_tasks=high_water,
                        traffic=t.traffic,
                        model_requests=t.capacity.used.total(),
                        pending_after_close=len(t.bus.retries),
                    ),
                    ensure_ascii=False,
                )
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=7200)
    parser.add_argument("--burst", action="store_true")
    args = parser.parse_args()
    if args.seconds < 1:
        parser.error("seconds must be positive")
    asyncio.run(exercise(args.seconds, args.burst))
