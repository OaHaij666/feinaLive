"""Replayable audio spool. Each browser request reads from offset zero."""

import asyncio
from contextlib import aclosing


class Buffer:
    def __init__(self):
        self.data = bytearray()
        self.marks = []
        self.changed = asyncio.Event()
        self.done = False
        self.failed = False
        self.worker = None

    def close(self):
        self.done = True
        self.changed.set()
        if self.worker and not self.worker.done() and self.worker is not asyncio.current_task():
            self.worker.cancel()

    async def pump(self, source, fail):
        try:
            async with asyncio.timeout(80), aclosing(source):
                async for chunk in source:
                    if self.done:
                        break
                    self.data.extend(chunk.data)
                    self.marks.extend(chunk.marks)
                    self.changed.set()
        except Exception:
            self.failed = True
            fail(self)
        finally:
            self.done = True
            self.changed.set()

    async def ready(self):
        while not self.done and len(self.data) < 12:
            self.changed.clear()
            await self.changed.wait()
        if self.failed or len(self.data) < 12:
            raise ValueError("语音流未返回有效音频")

    async def read(self):
        offset = 0
        while True:
            if len(self.data) > offset:
                end = len(self.data)
                yield bytes(self.data[offset:end])
                offset = end
            elif self.done:
                return
            else:
                self.changed.clear()
                await self.changed.wait()

    def caption(self, position):
        if not self.marks:
            return None
        page = 0
        for i in range(36, len(self.marks), 36):
            if self.marks[i][0] > position:
                break
            page = i
        return "".join(char for _, char in self.marks[page : page + 36])
