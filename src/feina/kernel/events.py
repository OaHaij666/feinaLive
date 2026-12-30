"""Events are immutable records. Observers do not determine a business result."""

import asyncio
import logging
from dataclasses import is_dataclass

from .dispatch import Subscriptions


def validate_event(key: type) -> None:
    if not isinstance(key, type) or not is_dataclass(key) or not key.__dataclass_params__.frozen:
        raise TypeError("events must be frozen dataclasses")


async def emit(scope: Subscriptions, event: object) -> None:
    key = type(event)
    validate_event(key)
    items = tuple(item for item in scope.snapshot(key) if item.admitting)
    tasks = [scope.start(item, event) for item in items]
    # Cancelling a single subscription must not cancel the remaining listeners.
    await asyncio.gather(*tasks, return_exceptions=True)
    for item, task in zip(items, tasks, strict=True):
        if not task.cancelled() and (error := task.exception()) is not None:
            logging.getLogger(__name__).error(
                "event_listener_failed %s %s", item.owner.name, type(error).__name__
            )
