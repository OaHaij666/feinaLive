from contextlib import contextmanager


class PortraitOutput:
    """The local browser surface, shared by standalone and embedded views."""

    def __init__(self, stage):
        self.stage = stage
        self.clients = set()
        self.closed = False

    @contextmanager
    def subscribe(self):
        if self.closed:
            raise RuntimeError("画面输出已关闭")
        with self.stage.subscribe() as queue:
            self.clients.add(queue)
            try:
                yield queue
            finally:
                self.clients.discard(queue)

    def close(self):
        self.closed = True
        for queue in self.clients:
            self.stage.unsubscribe(queue)
        self.clients.clear()
