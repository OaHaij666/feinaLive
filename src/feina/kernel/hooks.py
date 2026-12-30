"""Identity-keyed, ordered hook chains. A retired policy can never silently allow an action."""

import asyncio
from dataclasses import dataclass

from .dispatch import Binding, Subscriptions


@dataclass(frozen=True, eq=False, slots=True)
class _Key[T]:
    value_type: type[T]

    def __post_init__(self):
        if not isinstance(self.value_type, type):
            raise TypeError("a hook requires a concrete value type")

    def validate(self, value: T) -> None:
        if not isinstance(value, self.value_type):
            raise TypeError(f"hook expected {self.value_type.__name__}, got {type(value).__name__}")


class Transform[T](_Key[T]):
    """A chain of T -> T callbacks, identified by this declaration."""

    __slots__ = ()


class Guard[T](_Key[T]):
    """An ordered set of T -> bool checks, identified by this declaration."""

    __slots__ = ()


class HookUnavailable(RuntimeError):
    """An activation or registration retired during the operation."""


async def _invoke(scope: Subscriptions, item: Binding, value):
    if not scope.active or scope.retiring or not item.admitting:
        raise HookUnavailable("hook registration expired")
    task = scope.start(item, value)
    # The caller's cancellation must win even if the callback suppresses CancelledError.
    # A cancelled child alone is different: it can indicate a retiring plugin.
    await asyncio.gather(task, return_exceptions=True)
    if not scope.active or scope.retiring or not item.admitting:
        raise HookUnavailable("hook result expired")
    return task.result()


def _check_snapshot(items: tuple[Binding, ...]) -> None:
    if any(not item.admitting for item in items):
        raise HookUnavailable("a previous hook registration expired")


async def apply[T](scope: Subscriptions, key: Transform[T], value: T) -> T:
    if not isinstance(key, Transform):
        raise TypeError("apply requires a Transform")
    key.validate(value)
    items = scope.snapshot(key)
    _check_snapshot(items)
    for item in items:
        value = await _invoke(scope, item, value)
        key.validate(value)
    _check_snapshot(items)
    return value


async def check[T](scope: Subscriptions, key: Guard[T], value: T) -> bool:
    if not isinstance(key, Guard):
        raise TypeError("check requires a Guard")
    key.validate(value)
    items = scope.snapshot(key)
    _check_snapshot(items)
    for item in items:
        allowed = await _invoke(scope, item, value)
        if type(allowed) is not bool:
            raise TypeError("a guard must return an explicit bool")
        if not allowed:
            return False
    _check_snapshot(items)
    return True
