"""Local, deterministic THA render benchmark. No live capture or network requests."""

import argparse
import json
import sys
from pathlib import Path
from statistics import median
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def main():
    from feina.avatar import Pose
    from feina.avatar.tha import THA

    parser = argparse.ArgumentParser()
    parser.add_argument("--frames", type=int, default=48)
    parser.add_argument("--data", type=Path, default=ROOT / "var")
    args = parser.parse_args()
    if not 10 <= args.frames <= 300:
        parser.error("frames must be between 10 and 300")
    start = perf_counter()
    renderer = THA(args.data / "tha", ROOT / "web/portrait/feina.png")
    poses = [
        Pose(i / args.frames, 0, "happy", "nod", 0.7, i / args.frames) for i in range(args.frames)
    ]
    renderer.render(Pose(0, 0, "neutral", "none", 1, 0))
    report = {
        "device": renderer.device,
        "first_frame_ms": round(1000 * (perf_counter() - start), 2),
        "frames": args.frames,
    }
    for label, batch in [("motion", poses), ("repeat", poses[-10:] * 5)]:
        times = []
        sizes = []
        for pose in batch:
            start = perf_counter()
            data = renderer.render(pose)
            times.append((perf_counter() - start) * 1000)
            sizes.append(len(data))
        report[label] = {
            "median_bytes": int(median(sizes)),
            "p50_ms": round(median(times), 4),
            "p95_ms": round(sorted(times)[int(0.95 * (len(times) - 1))], 4),
        }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
