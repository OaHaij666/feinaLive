"""A small rotating operational log. Only emit fixed event names and exception classes."""

import logging
from contextlib import contextmanager
from logging.handlers import RotatingFileHandler


@contextmanager
def diagnostics(data):
    data.mkdir(parents=True, exist_ok=True)
    target = logging.getLogger("feina")
    handler = RotatingFileHandler(
        data / "studio.log", maxBytes=1024 * 1024, backupCount=3, encoding="utf8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    level = target.level
    target.setLevel(logging.INFO)
    target.addHandler(handler)
    try:
        target.info("starting")
        yield
    except Exception as exc:
        target.error("runtime_error %s", type(exc).__name__)
        raise
    finally:
        target.info("stopped")
        target.removeHandler(handler)
        target.setLevel(level)
        handler.close()
