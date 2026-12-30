import logging

import httpx
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.datastructures import Headers, MutableHeaders

from feina.studio.services import Unavailable
from feina.studio.settings import ApplyFailed
from feina.tools.policy import ToolDenied, UnknownOutcome

from . import http, plugins, sockets


class LocalOnly:
    def __init__(self, app, port, role, ports):
        self.role = role
        self.ports = ports
        self.app = app
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        host = headers.get("host")
        origin = headers.get("origin")
        if (
            host not in self.hosts
            or (origin and origin != "http://" + host)
            or headers.get("sec-fetch-site") == "cross-site"
        ):
            if scope["type"] == "websocket":
                return await send({"type": "websocket.close", "code": 1008})
            return await JSONResponse({"error": "仅允许本机同源访问"}, 403)(scope, receive, send)

        async def secure(message):
            if message["type"] == "http.response.start":
                h = MutableHeaders(scope=message)
                h["cache-control"] = "no-store"
                h["x-content-type-options"] = "nosniff"
                domain = host.split(":")[0]
                parent = (
                    f"http://{domain}:{self.ports['control']} http://{domain}:{self.ports['overlay']}"
                    if self.role == "portrait"
                    else "'none'"
                )
                frame = (
                    f"http://{domain}:{self.ports['portrait']}"
                    if self.role in ("control", "overlay")
                    else "'none'"
                )
                h["content-security-policy"] = (
                    "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; media-src 'self' blob:; connect-src 'self' ws://"
                    + host
                    + f"; object-src 'none'; frame-ancestors {parent}; frame-src {frame}"
                )
            await send(message)

        await self.app(scope, receive, secure)


async def failed(request, exc):
    logging.getLogger(__name__).warning("request_failed %s %s", request.method, type(exc).__name__)
    if isinstance(exc, ApplyFailed):
        return JSONResponse({"error": str(exc), "application": exc.state}, 503)
    if isinstance(exc, Unavailable):
        return JSONResponse({"error": "该服务当前未启用，请稍后再试"}, 503)
    if isinstance(exc, ToolDenied):
        return JSONResponse({"error": "工具调用被策略拒绝"}, 403)
    if isinstance(exc, UnknownOutcome):
        return JSONResponse({"error": "工具调用超时，执行结果未知，请先确认外部状态"}, 504)
    if isinstance(exc, (RequestValidationError, ValidationError)):
        error = exc.errors()[0]
        message = f"{'.'.join(map(str, error['loc']))} {error['msg']}"
    elif isinstance(exc, httpx.HTTPStatusError):
        message = f"服务返回 HTTP {exc.response.status_code}，请检查模型、地址与凭据"
    elif isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        return JSONResponse({"error": "服务请求超时，执行结果未知，请先确认外部状态"}, 504)
    elif isinstance(exc, httpx.HTTPError):
        message = "服务连接失败"
    elif type(exc) is ValueError:
        message = str(exc)[:200]
    else:
        message = "操作失败，请检查服务和配置"
    return JSONResponse({"error": message}, 422)


def create(role, root, studio, management=None):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(LocalOnly, port=studio.ports[role], role=role, ports=studio.ports)
    for kind in [
        RequestValidationError,
        ToolDenied,
        ValidationError,
        ValueError,
        httpx.HTTPError,
        TimeoutError,
        KeyError,
        TypeError,
        IndexError,
        RuntimeError,
    ]:
        app.add_exception_handler(kind, failed)
    if role == "control":
        http.controls(app, studio)
        if management is not None:
            plugins.install(app, management)
    if role == "overlay":
        http.outputs(app, studio)
    sockets.install(app, studio, role)
    app.mount("/shared", StaticFiles(directory=root / "web/shared"))
    app.mount("/", StaticFiles(directory=root / "web" / role, html=True))
    return app
