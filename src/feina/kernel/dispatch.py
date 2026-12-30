"""Shared registration and ownership for notifications and hook calls."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Coroutine
from contextvars import ContextVar, copy_context
from dataclasses import dataclass
from inspect import isawaitable
from typing import Any
from weakref import ref

type Handler[T, R] = Callable[[T], R | Awaitable[R]]
type Unsubscribe = Callable[[], None]


@dataclass(frozen=True, slots=True)
class HandlerInfo:
    plugin_id: str
    handler: str
    priority: int | None


@dataclass(eq=False, slots=True, weakref_slot=True)
class Binding:
    owner: Subscriptions
    key: object
    callback: Callable
    priority: int | None
    active: bool = False

    async def invoke(self, value):
        # The owner may have stopped between task creation and its first timeslice.
        if not self.admitting:
            raise asyncio.CancelledError
        result = self.callback(value)
        return await result if isawaitable(result) else result

    @property
    def admitting(self) -> bool:
        return self.active and not self.owner.retiring

    def describe(self) -> HandlerInfo:
        name = getattr(self.callback, "__name__", type(self.callback).__name__)
        return HandlerInfo(self.owner.name, name, self.priority)


class Dispatcher:
    """A Kernel-local index. Registering and taking a snapshot never suspend."""

    def __init__(self):
        self.in_plugin = ContextVar("in_plugin", default=False)
        self._index: dict[object, list[Binding]] = {}

    def attach(self, item: Binding) -> None:
        group = self._index.setdefault(item.key, [])
        group.append(item)
        if item.priority is not None:
            group.sort(key=lambda binding: binding.priority or 0, reverse=True)
        item.active = True

    def detach(self, item: Binding) -> None:
        if item.active:
            item.active = False
            group = self._index[item.key]
            group.remove(item)
            if not group:
                del self._index[item.key]

    def snapshot(self, key: object) -> tuple[Binding, ...]:
        return tuple(self._index.get(key, ()))

    def describe(self, key: object) -> tuple[HandlerInfo, ...]:
        return tuple(item.describe() for item in self.snapshot(key) if item.admitting)


class Subscriptions:
    """One activation. Both sender and receiver can retire an in-flight call."""

    def __init__(self, name: str, bus: Dispatcher):
        self.name = name
        self._bus = bus
        self._bindings: list[Binding] = []
        self._calls: set[asyncio.Task] = set()
        self.active = False
        self.retiring = False

    def register(self, key: object, callback: Callable, priority: int | None) -> Unsubscribe:
        if not callable(callback):
            raise TypeError("a handler must be callable")
        if any(b.key is key and b.callback == callback for b in self._bindings):
            raise ValueError(f"{self.name}: duplicate handler")
        item = Binding(self, key, callback, priority)
        self._bindings.append(item)
        if self.active:
            self._bus.attach(item)

        # A retained unsubscribe handle must not pin a callback, plugin or kernel.
        token = ref(item)

        def remove() -> None:
            binding = token()
            if binding is not None:
                binding.owner._remove(binding)

        return remove

    def _remove(self, item: Binding) -> None:
        if self.retiring and item.active:
            return
        if item in self._bindings:
            self._bindings.remove(item)
            self._bus.detach(item)

    def publish(self) -> None:
        for item in self._bindings:
            self._bus.attach(item)
        self.active = True

    def pending_calls(self) -> set[asyncio.Task]:
        return {task for task in self._calls if not task.done()}

    def withdraw(self) -> None:
        self.active = False
        for item in self._bindings:
            self._bus.detach(item)
        self._bindings.clear()

    def snapshot(self, key: object) -> tuple[Binding, ...]:
        if not self.active or self.retiring:
            raise RuntimeError(f"{self.name}: dispatch requires an active context")
        return self._bus.snapshot(key)

    def spawn[T](self, coroutine: Coroutine[Any, Any, T], *, name: str) -> asyncio.Task[T]:
        # An external caller can enter a plugin via a service even after setup has finished.
        context = copy_context()
        context.run(self._bus.in_plugin.set, True)
        return asyncio.create_task(coroutine, name=name, context=context)

    def start(self, item: Binding, value: Any) -> asyncio.Task:
        task = self.spawn(item.invoke(value), name=f"handler:{item.owner.name}")
        for scope in {self, item.owner}:
            scope._calls.add(task)
            task.add_done_callback(scope._calls.discard)
        return task
