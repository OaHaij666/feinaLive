import asyncio
import socket
from argparse import ArgumentParser
from contextlib import ExitStack, nullcontext
from pathlib import Path

import uvicorn

from feina.gateway import create

from .build import build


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
        async with build(root, data, ports) as studio:
            servers = [
                Listener(
                    uvicorn.Config(
                        create(role, root, studio),
                        lifespan="off",
                        access_log=False,
                        log_level="warning",
                        ws_max_size=65536,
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
        asyncio.run(serve(root, args.data.resolve(), args.base_port), loop_factory=loop_factory)
    except OSError as exc:
        parser.error(str(exc))
    except KeyboardInterrupt:
        pass
