import asyncio
import socket
from argparse import ArgumentParser
from contextlib import ExitStack, nullcontext
from pathlib import Path

import uvicorn
from pydantic import ValidationError

from feina.studio.video import MAX_FRAME

from .build import assemble
from .diagnostics import diagnostics


class Listener(uvicorn.Server):
    def capture_signals(self):
        return nullcontext()


async def serve(root, data, base):
    ports = {"control": base, "overlay": base + 1, "portrait": base + 2}
    if base < 1 or base > 65533:
        raise ValueError("请使用 1 到 65533 之间的起始端口")
    with ExitStack() as stack:
        sockets = []
        for port in ports.values():
            sock = stack.enter_context(socket.socket())
            sock.bind(("127.0.0.1", port))
            sockets.append(sock)
        async with assemble(root, data, ports) as app:
            servers = [
                Listener(
                    uvicorn.Config(
                        app.endpoint(role),
                        lifespan="off",
                        access_log=False,
                        log_level="warning",
                        ws_max_size=MAX_FRAME if role == "control" else 65536,
                        # Portrait frames are already PNG compressed. Avoid deflating each
                        # frame again on the event loop for every viewer.
                        ws_per_message_deflate=role != "portrait",
                        timeout_graceful_shutdown=2,
                    )
                )
                for role in ports
            ]
            tasks = [
                asyncio.create_task(server.serve(sockets=[sock]))
                for server, sock in zip(servers, sockets, strict=True)
            ]
            for key, port in ports.items():
                print(f"{key:10} http://127.0.0.1:{port}/", flush=True)
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            finally:
                for server in servers:
                    server.should_exit = True
                await asyncio.gather(*tasks, return_exceptions=True)


def main(root):
    parser = ArgumentParser()
    parser.add_argument("--base-port", type=int, default=9280)
    parser.add_argument("--data", type=Path, default=root / "var")
    args = parser.parse_args()
    try:
        # The studio uses TCP streams only. On Windows the selector loop also
        # avoids Proactor shutdown races when a browser discards an iframe.
        import sys

        loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
        with diagnostics(args.data.resolve()):
            asyncio.run(serve(root, args.data.resolve(), args.base_port), loop_factory=loop_factory)
    except ValidationError as exc:
        parser.error(
            "配置项无效，请检查 settings.json 中的 " + ".".join(map(str, exc.errors()[0]["loc"]))
        )
    except ValueError:
        parser.error("配置或端口无效，请运行 scripts/doctor.py 检查")
    except OSError as exc:
        parser.error(str(exc))
    except KeyboardInterrupt:
        pass
