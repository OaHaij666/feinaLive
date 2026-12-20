"""Build a reproducible source bundle from public project files only."""

import tomllib
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]


def build():
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf8"))["project"][
        "version"
    ]
    name = f"FeinaLive-{version}"
    folder = ROOT / "var" / "dist"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / (name + ".zip")
    files = [
        ROOT / item
        for item in ["README.md", "pyproject.toml", "uv.lock", "setup.cmd", "start.cmd", "run.py"]
    ]
    for directory, extensions in [
        ("src", {".py"}),
        ("web", {".svg", ".png", ".webp", ".html", ".js", ".css"}),
        ("scripts", {".py"}),
        ("tests", {".py", ".cjs"}),
        ("docs", {".md", ".png", ".svg"}),
    ]:
        for path in (ROOT / directory).rglob("*"):
            if path.is_file() and (path.suffix in extensions or path.name.startswith("LICENSE-")):
                files.append(path)
    with ZipFile(target.with_suffix(".tmp"), "w") as bundle:
        for path in sorted(files):
            if not path.resolve().is_relative_to(ROOT) or path.is_symlink():
                raise ValueError(path.name)
            entry = ZipInfo(f"{name}/{path.relative_to(ROOT).as_posix()}")
            entry.external_attr = 0o100644 << 16
            bundle.writestr(entry, path.read_bytes(), compress_type=ZIP_DEFLATED)
    target.with_suffix(".tmp").replace(target)
    digest = sha256(target.read_bytes()).hexdigest()
    target.with_suffix(".sha256").write_text(f"{digest}  {target.name}\n", encoding="ascii")
    print(target, digest)


if __name__ == "__main__":
    build()
