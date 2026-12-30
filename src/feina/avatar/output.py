from contextlib import contextmanager


class PortraitOutput:
    """The local browser surface, shared by standalone and embedded views."""

    def __init__(self, stage):
        self.stage = stage
        self.clients = set()

    @contextmanager
    def subscribe(self):
        with self.stage.subscribe() as queue:
            self.clients.add(queue)
            try:
                yield queue
            finally:
                self.clients.discard(queue)

    def close(self):
        for queue in self.clients:
            self.stage.clients.discard(queue)
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(None)
