from feina.kernel import Context, Plugin
from feina.studio.video import GameVideo


class GameVideoPlugin(Plugin):
    id = "game-video"
    provides = (GameVideo,)

    async def setup(self, ctx: Context):
        video = GameVideo()
        ctx.dispose(video.close)
        ctx.provide(GameVideo, video)
