import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


class Model(BaseHTTPRequestHandler):
    release = Event()

    def do_GET(self):
        if self.path != "/v1/release" or self.release.is_set():
            self.send_error(409)
            return
        self.release.set()
        self.send_response(204)
        self.end_headers()

    def do_POST(self):
        prompt = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/v1/embeddings":
            assert prompt["input"] == ["星图", "起飞"]
            assert prompt["dimensions"] == 2
            data = json.dumps(
                {"data": [{"index": 1, "embedding": [0, 1]}, {"index": 0, "embedding": [1, 0]}]}
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path == "/v1/audio/speech":
            # MPEG-2 Layer III, 24 kHz mono, 64 kbit/s silence, zero spectral coefficients.
            frame = bytes.fromhex("fff384c4000000034800000000").ljust(192, b"\0")
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.end_headers()
            self.wfile.write(frame * 120)
            self.wfile.flush()
            if not self.release.wait(timeout=12):
                self.release.set()
                return
            try:
                self.wfile.write(frame * 96)
            except OSError:
                pass
            return
        if prompt.get("model") in ("fixture-host", "fixture-game"):
            messages = prompt["messages"]
            if prompt["model"] == "fixture-game":
                assert "读取当地时间" in messages[1]["content"]
                assert len(prompt["tools"]) == 1
                alias = prompt["tools"][0]["function"]["name"]
                assert "system_time" in alias
                if messages[-1]["role"] == "tool":
                    assert "local" in json.loads(messages[-1]["content"])
                    message = {
                        "content": json.dumps(
                            {
                                "report": "时钟已同步",
                                "next": "finish",
                                "delivery": "proactive",
                                "event": "victory",
                            }
                        )
                    }
                else:
                    message = {
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "clock",
                                "type": "function",
                                "function": {"name": alias, "arguments": "{}"},
                            }
                        ],
                    }
            else:
                assert not prompt.get("tools")
                line = (
                    "时间核对完成，我们出发吧。" if "时钟已同步" in messages[-1]["content"] else ""
                )
                message = {"content": json.dumps({"say": line, "mood": "happy"})}
            data = json.dumps({"choices": [{"message": message}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if prompt.get("response_format"):
            assert prompt["messages"][-1]["content"][-1]["image_url"]["url"].startswith(
                "data:image/png;base64,"
            )
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(
                json.dumps({"choices": [{"message": {"content": '{"ok":true}'}}]}).encode()
            )
            return
        if (
            self.path != "/v1/chat/completions"
            or "小飞娜" not in prompt["messages"][0]["content"]
            or prompt["messages"][-1]["content"] not in ("这是本地测试", "取消测试")
        ):
            self.send_error(400)
            return
        if prompt.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()

            def push(delta, finish=None):
                data = json.dumps(
                    {"choices": [dict(index=0, delta=delta, finish_reason=finish)]},
                    ensure_ascii=False,
                )
                self.wfile.write(f"data: {data}\n\n".encode())
                self.wfile.flush()

            if prompt.get("tools"):
                name = prompt["tools"][0]["function"]["name"]
                push(
                    dict(
                        tool_calls=[
                            dict(index=0, id="test-tool", function=dict(name=name, arguments="{}"))
                        ]
                    ),
                    "tool_calls",
                )
            else:
                push(dict(content="本地模型"))
                if prompt["messages"][-1]["content"] == "取消测试":
                    time.sleep(2)
                    return
                time.sleep(0.08)
                push(dict(content="已响应"), "stop")
            self.wfile.write(b"data: [DONE]\n\n")
            return
        data = json.dumps({"choices": [{"message": {"content": "本地模型已响应"}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


async def exercise(data, model, script="check.cjs"):
    from feina.hosting.diagnostics import diagnostics
    from feina.hosting.server import serve

    port = 19384
    with diagnostics(data):
        server = asyncio.create_task(serve(ROOT, data, port))
        try:
            async with httpx.AsyncClient(trust_env=False, timeout=1) as client:
                for _ in range(120):
                    if server.done():
                        server.result()
                        raise RuntimeError("Server exited")
                    try:
                        response = await client.get(f"http://127.0.0.1:{port}/api/state")
                        response.raise_for_status()
                        break
                    except httpx.TransportError:
                        await asyncio.sleep(0.2)
                else:
                    raise RuntimeError("Server unavailable")
            await asyncio.to_thread(
                subprocess.run,
                ["node", f"tests/{script}"],
                cwd=ROOT,
                env={
                    **os.environ,
                    "FEINA_TEST_PORT": str(port),
                    "TEST_MODEL_URL": f"http://127.0.0.1:{model.server_port}/v1",
                },
                check=True,
                timeout=115,
            )
        finally:
            server.cancel()
            try:
                await server
            except asyncio.CancelledError:
                pass


async def recovery(data, model):
    data.mkdir()
    plan = b'{"implementations":{"live":"not-installed"}}'
    settings = json.dumps({"tools": {"limit": -1}, "profile": {"name": "Kept"}}).encode()
    (data / "plugins.json").write_bytes(plan)
    (data / "settings.json").write_bytes(settings)
    await exercise(data, model, "recovery.cjs")
    for name, content in [("plugins", plan), ("settings", settings)]:
        backups = list(data.glob(f"{name}.*.bak"))
        if len(backups) != 1 or backups[0].read_bytes() != content:
            raise AssertionError(f"missing or incorrect {name} backup")


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory() as folder,
        ThreadingHTTPServer(("127.0.0.1", 0), Model) as model,
    ):
        shutil.copytree(ROOT / "var/tha", Path(folder) / "tha")
        Thread(target=model.serve_forever, daemon=True).start()
        try:
            loop = asyncio.SelectorEventLoop if sys.platform == "win32" else None
            asyncio.run(exercise(Path(folder), model), loop_factory=loop)
            asyncio.run(recovery(Path(folder) / "recovery", model), loop_factory=loop)
        finally:
            model.shutdown()
