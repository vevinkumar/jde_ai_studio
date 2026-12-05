"""Kernel backends."""
from __future__ import annotations

from .base import Backend, ColRef, Column, Condition, KernelError, EVDT, INTEGER_TYPES, COMPARISONS


def open_backend(profile) -> Backend:
    if profile.backend == "fake":
        from .fake import FakeBackend
        return FakeBackend(profile.fake_fixture)
    from .jdb import JdbBackend
    return JdbBackend(profile.system_bin)


__all__ = ["Backend", "ColRef", "Column", "Condition", "KernelError", "EVDT", "INTEGER_TYPES", "COMPARISONS",
           "open_backend"]
