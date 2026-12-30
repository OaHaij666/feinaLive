from feina.kernel import Context, Plugin
from feina.studio.video import GameVideo, VideoSource


class GameVideoPlugin(Plugin):
    id = "game-video"
    provides = (GameVideo,)

    async def setup(self, ctx: Context):
        video = GameVideo()
        ctx.dispose(video.close)
        ctx.provide(GameVideo, video)


class DesktopCapturePlugin(Plugin):
    id = "desktop-capture"
    requires = (GameVideo,)

    async def setup(self, ctx: Context):
        ctx.dispose(ctx.require(GameVideo).register(VideoSource("desktop", "本机窗口采集", True)))
