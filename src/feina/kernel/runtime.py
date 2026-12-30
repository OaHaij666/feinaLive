"""Serialize lifecycle changes. Never expose staged or retiring services."""

import asyncio
from collections.abc import Coroutine
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, cast

from .context import Context
from .dispatch import Dispatcher, HandlerInfo
from .events import validate_event
from .hooks import Guard, Transform
from .plugin import Definition, Plugin, State, Status, dependency_order


async def _finish_cleanup(operation: asyncio.Task, timeout: float) -> None:
    """Wait for cleanup up to its deadline without cancelling the cleanup task."""
    deadline = asyncio.get_running_loop().time() + timeout
    cancelled = None
    while not operation.done():
        try:
            remaining = max(0, deadline - asyncio.get_running_loop().time())
            if not (await asyncio.wait((operation,), timeout=remaining))[0]:
                if cancelled is not None:
                    raise cancelled
                raise TimeoutError("plugin cleanup is still running")
        except asyncio.CancelledError as exc:
            cancelled = exc
            if asyncio.get_running_loop().time() >= deadline and not operation.done():
                raise
    if cancelled is not None:
        raise cancelled from (None if operation.cancelled() else operation.exception())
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
    def __init__(self, *, startup_timeout: float = 30, cleanup_timeout: float = 125):
        self._startup_timeout = startup_timeout
        self._cleanup_timeout = cleanup_timeout
        self._operations: dict[asyncio.Task, tuple[set[str], set[str]]] = {}
        self._entries: dict[str, _Entry] = {}
        self._services: dict[type, object] = {}
        self._retiring: set[type] = set()
        self._cleanup_scope: ContextVar[frozenset[type]] = ContextVar(
            "cleanup_services", default=frozenset()
        )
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
        if entry.blocked or any(name in affected for affected, _ in self._operations.values()):
            raise RuntimeError(f"{name}: previous cleanup failed")
        return entry

    def require[T](self, key: type[T]) -> T:
        # Cleanup callbacks retain access to their still-running providers. New callers
        # outside the plugin scope cannot enter a chain already being dismantled.
        if key not in self._services or (
            key in self._retiring and key not in self._cleanup_scope.get()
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
        pending = any(name in protected for _, protected in self._operations.values())
        return Status(name, entry.state, missing, entry.error, entry.blocked or pending)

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
            self._check_open()
            entry = self._entries[name]
            joining = None
            if entry.state is State.STARTING and entry.error is None:
                joining = next(
                    task for task, (affected, _) in self._operations.items() if name in affected
                )
            else:
                self._editable(name)
                if entry.state in (State.DISABLED, State.FAILED):
                    entry.state = State.WAITING
                    entry.error = None
        if joining and not (await asyncio.wait((joining,), timeout=self._startup_timeout))[0]:
            raise ExceptionGroup("plugin startup is still running", [TimeoutError(name)])
        if joining:
            joining.result()
        await self._activate_ready()

    async def _activate_ready(self) -> None:
        errors = []
        for name in self._order:
            entry = self._entries.get(name)
            if self._closed or entry is None or entry.state != State.WAITING:
                continue
            definition = entry.definition
            if self.status(name).missing or not self._retiring.isdisjoint(definition.requires):
                continue
            if any(name in affected for affected, _ in self._operations.values()):
                continue
            try:
                await self._activate(entry)
            except ExceptionGroup as exc:
                errors.extend(exc.exceptions)
        if errors:
            raise ExceptionGroup("plugin startup failed", errors)

    async def _activate(self, entry: _Entry) -> None:
        definition = entry.definition
        name = definition.id
        imports = {key: self._services[key] for key in definition.requires}
        ctx = Context(name, imports, definition.provides, self._dispatcher)
        entry.state = State.STARTING
        entry.context = ctx
        aborted: Exception | asyncio.CancelledError | None = None

        startup_error = None

        async def setup():
            nonlocal startup_error
            try:
                entry.instance = definition.factory()
                await entry.instance.setup(ctx)
            except (Exception, asyncio.CancelledError) as exc:
                startup_error = exc

        boot = self._spawn(setup())

        async def finish():
            try:
                await boot
                if aborted is not None:
                    raise aborted
                if startup_error is not None:
                    raise startup_error
                self._services.update(ctx._commit())
                entry.state = State.ACTIVE
            except (Exception, asyncio.CancelledError) as failure:
                exc = aborted if aborted is not None else failure
                entry.state = State.FAILED
                entry.error = (
                    "StartupTimeout" if isinstance(exc, TimeoutError) else type(exc).__name__
                )
                exc.add_note(f"while starting plugin {name}")
                try:
                    await entry.release()
                except Exception as rollback:
                    if isinstance(exc, asyncio.CancelledError):
                        raise exc from rollback
                    raise ExceptionGroup("startup rollback failed", [rollback, exc]) from None
                if isinstance(exc, asyncio.CancelledError):
                    raise exc from None
                raise ExceptionGroup("plugin startup failed", [exc]) from None

        task = self._track(finish(), {name})
        try:
            done, _ = await asyncio.wait((boot,), timeout=self._startup_timeout)
        except asyncio.CancelledError as exc:
            if not boot.done():
                aborted = exc
                ctx._quiesce()
                boot.cancel()
            try:
                await _finish_cleanup(task, self._cleanup_timeout)
            except Exception as failure:
                raise exc from failure
            raise
        if not done:
            aborted = TimeoutError("plugin startup timed out")
            ctx._quiesce()
            entry.error = "StartupTimeout"
            boot.cancel()
            raise ExceptionGroup("plugin startup timed out", [aborted])
        try:
            await _finish_cleanup(task, self._cleanup_timeout)
        except TimeoutError as exc:
            raise ExceptionGroup("plugin startup cleanup timed out", [exc]) from exc

    async def disable(self, name: str) -> None:
        async with self._manage():
            self._editable(name)
            await self._stop_chain(name)

    async def unload(self, name: str) -> None:
        async with self._manage():
            self._editable(name)
            await self._stop_chain(name)
            del self._entries[name]
            self._order = tuple(key for key in self._order if key != name)

    async def shutdown(self) -> None:
        async with self._manage():
            if self._operations:
                _, pending = await asyncio.wait(
                    tuple(self._operations), timeout=self._cleanup_timeout
                )
                if pending:
                    raise RuntimeError("plugins are still cleaning up")
            if not self._closed:
                self._closed = True
                await self._stop_chain(None)

    def _spawn(self, coroutine: Coroutine[Any, Any, None]) -> asyncio.Task:
        token = self._dispatcher.in_plugin.set(True)
        try:
            return asyncio.create_task(coroutine)
        finally:
            self._dispatcher.in_plugin.reset(token)

    def _track(self, cleanup: Coroutine[Any, Any, None], affected: set[str]) -> asyncio.Task:
        # Preserve providers used by cleanup, including shared upstream dependencies.
        protected = affected.copy()
        required: set[type] = set()
        for name in reversed(self._order):
            definition = self._entries[name].definition
            if name in protected or not required.isdisjoint(definition.provides):
                protected.add(name)
                required.update(definition.requires)

        async def finish():
            try:
                await cleanup
            finally:
                self._operations.pop(asyncio.current_task(), None)

        task = self._spawn(finish())
        task.add_done_callback(lambda item: None if item.cancelled() else item.exception())
        self._operations[task] = affected, protected
        return task

    async def _drain(self, cleanup: Coroutine[Any, Any, None], affected: set[str]) -> None:
        task = self._track(cleanup, affected)
        try:
            await _finish_cleanup(task, self._cleanup_timeout)
        except TimeoutError as exc:
            for name in affected:
                entry = self._entries[name]
                if entry.state is State.STOPPING:
                    entry.error = "CleanupTimeout"
            raise ExceptionGroup("plugin cleanup timed out", [exc]) from exc

    async def _stop_chain(self, root: str | None) -> None:
        affected = []
        withdrawn: set[type] = set()
        for name in self._order:
            entry = self._entries[name]
            definition = entry.definition
            if root is None or name == root or not withdrawn.isdisjoint(definition.requires):
                affected.append(entry)
                withdrawn.update(definition.provides)

        names = {entry.definition.id for entry in affected}
        if any(not names.isdisjoint(protected) for _, protected in self._operations.values()):
            raise ExceptionGroup(
                "plugin cleanup still in progress", [RuntimeError("dependency is retiring")]
            )
        self._retiring.update(withdrawn)
        for entry in affected:
            if entry.context is not None:
                entry.context._quiesce()

        async def finish():
            token = self._cleanup_scope.set(frozenset(withdrawn))
            try:
                await self._release_chain(root, affected)
            finally:
                self._cleanup_scope.reset(token)
                self._retiring.difference_update(withdrawn)

        await self._drain(finish(), names)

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
                entry.error = None
            if disable and not entry.blocked:
                entry.state = State.DISABLED
        if errors:
            raise ExceptionGroup("plugin shutdown failed", errors)
