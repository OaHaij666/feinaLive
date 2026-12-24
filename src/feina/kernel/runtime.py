"""Serialize lifecycle changes. Never expose staged or retiring services."""

import asyncio
from collections.abc import Coroutine
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, cast

from .context import Context
from .dispatch import Dispatcher, HandlerInfo
from .events import validate_event
from .hooks import Guard, Transform
from .plugin import Definition, Plugin, State, Status, dependency_order


async def _finish_cleanup(coro: Coroutine[Any, Any, None]) -> None:
    """Keep ownership of the lock and resources until cleanup finishes, even on repeated cancel."""
    operation = asyncio.create_task(coro)
    cancelled = None
    while not operation.done():
        try:
            await asyncio.shield(operation)
        except asyncio.CancelledError as exc:
            cancelled = exc
        except Exception:
            break  # Surface the failure below, preserving a pending cancellation.
    if cancelled is not None:
        raise cancelled from operation.exception()
    operation.result()


@dataclass(slots=True)
class _Entry:
    definition: Definition
    state: State = State.WAITING
    instance: Plugin | None = None
    context: Context | None = None
    error: str | None = None
    blocked: bool = False

    async def release(self) -> None:
        assert self.context is not None
        try:
            await self.context._close()
        except Exception as exc:
            self.state = State.FAILED
            self.error = type(exc).__name__
            self.blocked = True
            raise
        finally:
            self.instance = self.context = None


class Kernel:
    def __init__(self):
        self._entries: dict[str, _Entry] = {}
        self._services: dict[type, object] = {}
        self._retiring: set[type] = set()
        self._order: tuple[str, ...] = ()
        self._dispatcher = Dispatcher()
        self._lock = asyncio.Lock()
        self._closed = False

    async def __aenter__(self):
        self._check_open()
        return self

    async def __aexit__(self, *exc):
        await self.shutdown()

    @asynccontextmanager
    async def _manage(self):
        # Setup, cleanup and callbacks cannot wait for their own scope to drain.
        if self._dispatcher.in_plugin.get():
            raise RuntimeError("plugin callbacks cannot await lifecycle changes on their kernel")
        async with self._lock:
            token = self._dispatcher.in_plugin.set(True)
            try:
                yield
            finally:
                self._dispatcher.in_plugin.reset(token)

    def _check_open(self) -> None:
        if self._closed:
            raise RuntimeError("kernel has shut down")

    def _editable(self, name: str) -> _Entry:
        self._check_open()
        entry = self._entries[name]
        if entry.blocked:
            raise RuntimeError(f"{name}: previous cleanup failed")
        return entry

    def require[T](self, key: type[T]) -> T:
        # Cleanup callbacks retain access to their still-running providers. New callers
        # outside the plugin scope cannot enter a chain already being dismantled.
        if key not in self._services or (
            key in self._retiring and not self._dispatcher.in_plugin.get()
        ):
            raise LookupError(f"service unavailable: {key.__name__}")
        return cast(T, self._services[key])

    def listeners(self, event_type: type) -> tuple[HandlerInfo, ...]:
        validate_event(event_type)
        return self._dispatcher.describe(event_type)

    def hooks(self, key: Transform | Guard) -> tuple[HandlerInfo, ...]:
        if not isinstance(key, Transform | Guard):
            raise TypeError("expected a Transform or Guard")
        return self._dispatcher.describe(key)

    def status(self, name: str) -> Status:
        entry = self._entries[name]
        missing = tuple(k for k in entry.definition.requires if k not in self._services)
        return Status(name, entry.state, missing, entry.error, entry.blocked)

    async def load(self, plugin: type[Plugin], *, enabled: bool = True) -> None:
        if type(enabled) is not bool:
            raise TypeError("enabled must be a boolean")
        async with self._manage():
            self._check_open()
            definition = Definition.read(plugin)
            if definition.id in self._entries:
                raise ValueError(f"duplicate plugin: {definition.id}")
            existing = [entry.definition for entry in self._entries.values()]
            self._order = dependency_order([*existing, definition])
            state = State.WAITING if enabled else State.DISABLED
            self._entries[definition.id] = _Entry(definition, state=state)
            await self._activate_ready()

    async def enable(self, name: str) -> None:
        async with self._manage():
            entry = self._editable(name)
            if entry.state in (State.DISABLED, State.FAILED):
                entry.state = State.WAITING
                entry.error = None
            await self._activate_ready()

    async def _activate_ready(self) -> None:
        errors = []
        for name in self._order:
            entry = self._entries[name]
            if entry.state != State.WAITING or self.status(name).missing:
                continue
            definition = entry.definition
            imports = {k: self._services[k] for k in definition.requires}
            ctx = Context(name, imports, definition.provides, self._dispatcher)
            entry.state = State.STARTING
            entry.context = ctx
            try:
                entry.instance = definition.factory()
                await entry.instance.setup(ctx)
                self._services.update(ctx._commit())
                entry.state = State.ACTIVE
            except (Exception, asyncio.CancelledError) as exc:
                entry.state = State.FAILED
                entry.error = type(exc).__name__
                exc.add_note(f"while starting plugin {name}")
                try:
                    await _finish_cleanup(entry.release())
                except Exception as rollback:
                    if isinstance(exc, asyncio.CancelledError):
                        raise exc from rollback
                    errors.append(rollback)
                if isinstance(exc, asyncio.CancelledError):
                    raise
                errors.append(exc)
        if errors:
            raise ExceptionGroup("plugin startup failed", errors)

    async def disable(self, name: str) -> None:
        async with self._manage():
            self._editable(name)
            await _finish_cleanup(self._stop_chain(name))

    async def unload(self, name: str) -> None:
        async with self._manage():
            self._editable(name)
            await _finish_cleanup(self._stop_chain(name))
            del self._entries[name]
            self._order = tuple(key for key in self._order if key != name)

    async def shutdown(self) -> None:
        async with self._manage():
            if not self._closed:
                self._closed = True
                await _finish_cleanup(self._stop_chain(None))

    async def _stop_chain(self, root: str | None) -> None:
        affected = []
        withdrawn: set[type] = set()
        for name in self._order:
            entry = self._entries[name]
            definition = entry.definition
            if root is None or name == root or not withdrawn.isdisjoint(definition.requires):
                affected.append(entry)
                withdrawn.update(definition.provides)

        self._retiring = withdrawn
        for entry in affected:
            if entry.context is not None:
                entry.context._retiring = True
        try:
            await self._release_chain(root, affected)
        finally:
            self._retiring.clear()

    async def _release_chain(self, root: str | None, affected: list[_Entry]) -> None:
        errors = []
        for entry in reversed(affected):
            definition = entry.definition
            disable = root is None or definition.id == root
            if entry.state == State.ACTIVE:
                entry.state = State.STOPPING
                for key in definition.provides:
                    del self._services[key]
                try:
                    await entry.release()
                except Exception as exc:
                    errors.append(exc)
                    continue
                entry.state = State.WAITING
            if disable and not entry.blocked:
                entry.state = State.DISABLED
        if errors:
            raise ExceptionGroup("plugin shutdown failed", errors)
