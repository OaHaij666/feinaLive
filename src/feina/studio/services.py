"""Late binding for long-lived gateway views. No plugin management access."""


class Unavailable(RuntimeError):
    pass


class View:
    def __init__(self, lookup):
        self._lookup = lookup

    def optional[T](self, key: type[T]) -> T | None:
        try:
            return self._lookup(key)
        except LookupError:
            return None


class Service[T]:
    """Resolve a required port at use time, including for already connected sockets."""

    def __init__(self, key: type[T]):
        self.key = key

    def __set__(self, view, value):
        raise AttributeError("replace services through their provider")

    def __get__(self, view: View, owner) -> T:
        if view is None:
            return self
        value = view.optional(self.key)
        if value is None:
            raise Unavailable(self.key.__name__)
        return value
