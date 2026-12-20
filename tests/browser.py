import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

ROOT = Path(__file__).resolve().parents[1]


class Model(BaseHTTPRequestHandler):
    def do_POST(self):
        prompt = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if (
            self.path != "/v1/chat/completions"
            or "小飞娜" not in prompt["messages"][0]["content"]
            or prompt["messages"][-1]["content"] != "这是本地测试"
        ):
            self.send_error(400)
            return
        data = json.dumps({"choices": [{"message": {"content": "本地模型已响应"}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


port = 19384
with tempfile.TemporaryDirectory() as folder:
    shutil.copytree(ROOT / "var/tha", Path(folder) / "tha")
    model = ThreadingHTTPServer(("127.0.0.1", 0), Model)
    Thread(target=model.serve_forever, daemon=True).start()
    proc = subprocess.Popen(
        [sys.executable, "-X", "utf8", "run.py", "--base-port", str(port), "--data", folder],
        cwd=ROOT,
    )
    try:
        for _ in range(120):
            if proc.poll() is not None:
                raise RuntimeError("Server exited")
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=1):
                    break
            except OSError:
                time.sleep(0.2)
        else:
            raise RuntimeError("Server unavailable")
        subprocess.run(
            ["node", "tests/check.cjs"],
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
        model.shutdown()
        model.server_close()
        proc.terminate()
        proc.wait(timeout=10)
