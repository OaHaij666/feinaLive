"""Offline preflight. No secrets, room data, model endpoints, or MCP connections."""

import argparse
import json
import sys
from hashlib import file_digest
from importlib.util import find_spec
from pathlib import Path

from install_tha import FILES

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def checks(data):
    result = {
        "python": sys.version_info[:2] == (3, 12),
        "web": all(
            (ROOT / "web" / role / "index.html").is_file()
            for role in ("control", "overlay", "portrait")
        ),
        "portrait": (ROOT / "web/portrait/feina.png").is_file(),
    }
    for module in (
        "httpx_sse",
        "uvicorn",
        "fastapi",
        "jsonschema",
        "keyring",
        "mcp",
        "PIL",
        "bilibili_api",
    ):
        result[module] = bool(find_spec(module))
    try:
        from feina.hosting.build import SCHEMAS

        path = data / "settings.json"
        raw = json.loads(path.read_text(encoding="utf8")) if path.is_file() else {}
        for name, schema in SCHEMAS.items():
            schema.model_validate(raw.get(name, {}))
        result["settings"] = True
    except (ImportError, AttributeError, ValueError, OSError):
        result["settings"] = False
    try:
        from feina.hosting.selection import Selection, read

        Selection.parse(read(data / "plugins.json"))
        result["plugins"] = True
    except (ImportError, ValueError, OSError, RecursionError):
        result["plugins"] = False
    optional = {"onnxruntime": bool(find_spec("onnxruntime")), "numpy": bool(find_spec("numpy"))}
    for name, (_, _, sha) in FILES.items():
        try:
            with (data / "tha" / name).open("rb") as file:
                optional[name] = file_digest(file, "sha256").hexdigest() == sha
        except OSError:
            optional[name] = False
    return result, optional


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=ROOT / "var")
    parser.add_argument("--tha", action="store_true")
    args = parser.parse_args()
    required, optional = checks(args.data)
    ok = all(required.values()) and (not args.tha or all(optional.values()))
    print(json.dumps(dict(ok=ok, required=required, tha=optional), indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
