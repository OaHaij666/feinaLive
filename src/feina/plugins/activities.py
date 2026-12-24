from feina.activity.runtime import Scheduler
from feina.contracts.activity import Activities
from feina.kernel import Plugin


class ActivityPlugin(Plugin):
    id = "activities"
    provides = (Activities,)

    async def setup(self, ctx):
        scheduler = Scheduler(ctx)
        ctx.dispose(scheduler.close)
        ctx.provide(Activities, scheduler)
