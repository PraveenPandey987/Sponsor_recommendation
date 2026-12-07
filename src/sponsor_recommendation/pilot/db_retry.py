"""Retry entire rollback-safe operations on SQLite's coarse-grained locks."""

from functools import wraps
from sqlite3 import SQLITE_BUSY, SQLITE_LOCKED
from time import sleep

from django.db import OperationalError, connection


def retry_locked(operation):
    @wraps(operation)
    def retry(*args, **kwargs):
        for attempt in range(7):
            try:
                return operation(*args, **kwargs)
            except OperationalError as exc:
                code = getattr(exc.__cause__, "sqlite_errorcode", 0)
                if (
                    connection.vendor != "sqlite"
                    or code & 255 not in (SQLITE_BUSY, SQLITE_LOCKED)
                    or attempt == 6
                ):
                    raise
                sleep(0.015 * 2**attempt)

    return retry
