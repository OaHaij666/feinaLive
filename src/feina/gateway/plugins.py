"""Local management routes are only installed on the control application."""

from typing import Literal

from fastapi.responses import JSONResponse
from pydantic import Field, StrictBool

from feina.config import Record
from feina.contracts.management import Conflict, Management, Protected


class Revision(Record):
    revision: str = Field(pattern=r"^[a-f0-9]{32}$")


class Change(Revision):
    enabled: StrictBool
    implementation: str | None = Field(default=None, max_length=64)


async def apply(operation):
    try:
        return await operation
    except Conflict as exc:
        return JSONResponse({"error": str(exc)}, 409)
    except KeyError:
        return JSONResponse({"error": "未知插件"}, 404)
    except Protected:
        return JSONResponse({"error": "管理入口所需的插件不能停用"}, 403)
    except OSError:
        return JSONResponse({"error": "无法保存配置，请检查数据目录和可用空间"}, 503)


def install(app, management: Management):
    @app.get("/api/plugins")
    async def index():
        return await management.snapshot()

    @app.put("/api/plugins/{name}")
    async def change(name: str, body: Change):
        return await apply(management.change(name, **body.model_dump()))

    @app.post("/api/plugins/{target}")
    async def repair(target: Literal["restore", "repair-settings"], body: Revision):
        return await apply(management.repair(target, revision=body.revision))
