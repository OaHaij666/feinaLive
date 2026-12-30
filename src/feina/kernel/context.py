"""One activation owns one private service staging area and one resource scope."""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Coroutine
from inspect import isawaitable
from typing import Any, cast, overload

from . import events, hooks
from .dispatch import Dispatcher, Handler, Subscriptions, Unsubscribe
from .hooks import Guard, Transform

type Cleanup = Callable[[], Awaitable[None] | None]


class Context:
    def __init__(
        self,
        name: str,
        imports: dict[type, object],
        provides: tuple[type, ...],
        dispatcher: Dispatcher,
    ):
        self._name = name
        self._subscriptions = Subscriptions(name, dispatcher)
        self._imports = imports
        self._provides = provides
        self._staged: dict[type, object] = {}
        self._published = False
        self._closed = False
        self._retiring = False
        self._tasks: set[asyncio.Task] = set()
        self._callbacks: list[Cleanup] = []

    @property
    def retiring(self) -> bool:
        """The whole dependency chain stops admitting work before cleanup may suspend."""
        return self._retiring or self._closed

    def _quiesce(self) -> None:
        self._retiring = True
        self._subscriptions.retiring = True

    def _check_open(self) -> None:
        if self._closed:
            raise RuntimeError(f"{self._name}: context closed")

    def require[T](self, key: type[T]) -> T:
        self._check_open()
        if key not in self._imports:
            raise LookupError(f"{self._name}: undeclared dependency {key.__name__}")
        return cast(T, self._imports[key])

    def provide[T](self, key: type[T], value: T) -> None:
        self._check_open()
        if self._published:
            raise RuntimeError(f"{self._name}: setup has finished")
        if key not in self._provides or key in self._staged or value is None:
            raise ValueError(f"{self._name}: unexpected, duplicate or empty {key.__name__}")
        self._staged[key] = value

    def _commit(self) -> dict[type, object]:
        for key in self._provides:
            if key not in self._staged:
                raise ValueError(f"{self._name}: missing export {key.__name__}")
        self._subscriptions.publish()
        self._published = True
        return self._staged

    def on[T](self, event_type: type[T], callback: Handler[T, None]) -> Unsubscribe:
        if self.retiring:
            raise RuntimeError(f"{self._name}: context retiring")
        events.validate_event(event_type)
        return self._subscriptions.register(event_type, callback, None)

    async def emit(self, event: object) -> None:
        self._check_open()
        await events.emit(self._subscriptions, event)

    @overload
    def hook[T](
        self, key: Transform[T], callback: Handler[T, T], *, priority: int = 0
    ) -> Unsubscribe: ...

    @overload
    def hook[T](
        self, key: Guard[T], callback: Handler[T, bool], *, priority: int = 0
    ) -> Unsubscribe: ...

    def hook(self, key: Transform | Guard, callback: Callable, *, priority: int = 0) -> Unsubscribe:
        if self.retiring:
            raise RuntimeError(f"{self._name}: context retiring")
        if not isinstance(key, Transform | Guard) or type(priority) is not int:
            raise TypeError("hook requires a Transform or Guard and integer priority")
        return self._subscriptions.register(key, callback, priority)

    async def apply[T](self, key: Transform[T], value: T) -> T:
        self._check_open()
        return await hooks.apply(self._subscriptions, key, value)

    async def check[T](self, key: Guard[T], value: T) -> bool:
        self._check_open()
        return await hooks.check(self._subscriptions, key, value)

    def dispose(self, callback: Cleanup) -> None:
        self._check_open()
        if not callable(callback):
            raise TypeError("disposer must be callable")
        self._callbacks.append(callback)

    def task[T](self, coroutine: Coroutine[Any, Any, T]) -> asyncio.Task[T]:
        if self.retiring:
            coroutine.close()
            raise RuntimeError(f"{self._name}: context closed")
        task = self._subscriptions.spawn(coroutine, name=self._name)
        self._tasks.add(task)
        task.add_done_callback(self._finished)
        return task

    def _finished(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and (error := task.exception()) is not None:
            logging.getLogger(__name__).error(
                "plugin_task_failed %s %s", self._name, type(error).__name__
            )

    async def _close(self) -> None:
        self._quiesce()
        self._closed = True
        try:
            await self._release_resources()
        finally:
            # Until cleanup ends hooks remain visible to dispatch as retired registrations.
            self._subscriptions.withdraw()

    async def _release_resources(self) -> None:
        calls = self._subscriptions.pending_calls()
        tasks = [task for task in self._tasks if not task.done()]
        # Handler outcomes go to the dispatching caller, not to the resource callbacks.
        for call in calls:
            call.cancel()
        for task in tasks:
            task.cancel()
        if tasks or calls:
            await asyncio.gather(*tasks, *calls, return_exceptions=True)
        errors = [
            error
            for task in tasks
            if not task.cancelled() and (error := task.exception()) is not None
        ]
        while self._callbacks:
            try:
                result = self._callbacks.pop()()
                if isawaitable(result):
                    await result
            except asyncio.CancelledError:
                errors.append(RuntimeError(f"{self._name}: disposer cancelled"))
            except Exception as exc:
                errors.append(exc)
        self._imports.clear()
        self._staged.clear()
        if errors:
            raise ExceptionGroup(f"{self._name}: cleanup failed", errors)
