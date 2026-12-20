import asyncio
from contextlib import asynccontextmanager

import httpx

from feina import text, voice
from feina.avatar import Appearance, Performance
from feina.avatar.stage import Stage
from feina.avatar.tha import THA
from feina.config import Store, Vault
from feina.config.catalog import Catalog
from feina.live import Session
from feina.live.bilibili import bilibili
from feina.playout import Playback
from feina.studio.library import Library
from feina.studio.runtime import Studio
from feina.studio.schema import Layout, Profile, Scenes
from feina.studio.screens import Screens
from feina.studio.settings import Settings
from feina.tools import Registry, Rules
from feina.tools.components import ComponentTools
from feina.tools.mcp import Connections, Servers

SCHEMAS = {
    "profile": Profile,
    "tools": Rules,
    "layout": Layout,
    "scenes": Scenes,
    "text": text.TextRoute,
    "voice": voice.VoiceRoute,
    "avatar": Appearance,
    "mcp": Servers,
}


async def watchdog(audio):
    while True:
        await asyncio.sleep(0.15)
        audio.expire()


@asynccontextmanager
async def build(root, data, ports):
    store = Store(data / "settings.json", SCHEMAS)
    vault = Vault(data.resolve())
    catalogs = {
        "text": Catalog("text", text.PRESETS, text.PROTOCOLS, vault),
        "voice": Catalog("voice", voice.PRESETS, voice.PROTOCOLS, vault),
    }
    screens = Screens()
    perf = Performance()
    tools = Registry(lambda: store["tools"])
    room = Session(screens.cast, {"bilibili": bilibili})
    audio = Playback(screens.cast, screens.direct, perf.speak)
    if not store.path.exists() and not all(
        (data / "tha" / name).is_file() for name in ("decomposer.onnx", "merge.onnx")
    ):
        store.replace("avatar", {"driver": "puppet"})
    stage = Stage(
        lambda: store["avatar"],
        perf,
        {"tha": lambda: THA(data / "tha", root / "web/portrait/feina.png")},
    )
    async with httpx.AsyncClient(timeout=60) as http:
        mcp = Connections(tools)
        settings = Settings(
            store, vault, catalogs, screens, stage, mcp, lambda: asyncio.to_thread(voice.local.sapi)
        )
        studio = Studio(
            settings,
            screens,
            room,
            audio,
            text.Generation(http, lambda: store["text"], catalogs["text"]),
            voice.Speech(http, lambda: store["voice"], catalogs["voice"]),
            tools,
            ComponentTools(tools, screens.direct),
            mcp,
            perf,
            stage,
            Library(data / "songs"),
            ports,
        )
        studio.internal()
        await studio.mcp.replace(store["mcp"].servers)
        workers = [asyncio.create_task(stage.run()), asyncio.create_task(watchdog(audio))]
        try:
            yield studio
        finally:
            await studio.broadcast.close()
            for worker in workers:
                worker.cancel()
            await asyncio.gather(*workers, return_exceptions=True)
            await studio.mcp.replace({})
            await room.switch()
