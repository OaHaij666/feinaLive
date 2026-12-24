"""One activation owns one private service staging area and one resource scope."""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Coroutine
from inspect import isawaitable
from typing import Any, cast

type Cleanup = Callable[[], Awaitable[None] | None]


class Context:
    def __init__(self, name: str, imports: dict[type, object], provides: tuple[type, ...]):
        self._name = name
        self._imports = imports
        self._provides = provides
        self._staged: dict[type, object] = {}
        self._published = False
        self._closed = False
        self._tasks: set[asyncio.Task] = set()
        self._callbacks: list[Cleanup] = []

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
        self._published = True
        return self._staged

    def dispose(self, callback: Cleanup) -> None:
        self._check_open()
        if not callable(callback):
            raise TypeError("disposer must be callable")
        self._callbacks.append(callback)

    def task[T](self, coroutine: Coroutine[Any, Any, T]) -> asyncio.Task[T]:
        if self._closed:
            coroutine.close()
            raise RuntimeError(f"{self._name}: context closed")
        task = asyncio.create_task(coroutine, name=self._name)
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
        self._closed = True
        tasks = [task for task in self._tasks if not task.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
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
