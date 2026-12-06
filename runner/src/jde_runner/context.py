"""What a tool handler gets in the worker process."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .config import Policy, Profile


class OpError(Exception):
    """An operation failed in a way the caller can fix."""


@dataclass
class Context:
    profile: Profile
    policy: Policy
    tool: str
    _backend: object = field(default=None, repr=False)
    _reader: object = field(default=None, repr=False)

    # -- lazily opened kernel session ---------------------------------------------------------------------------
    @property
    def backend(self):
        if self._backend is None:
            from .kernel import open_backend
            self._backend = open_backend(self.profile)
        return self._backend

    @property
    def reader(self):
        if self._reader is None:
            from .query import Reader
            self._reader = Reader(self.backend, self.profile.max_rows)
        return self._reader

    @property
    def meta(self):
        from .meta import Meta
        return Meta(self.reader)

    @property
    def work_dir(self) -> Path:
        d = self.profile.work_dir / "files"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @staticmethod
    def error(message: str) -> OpError:
        return OpError(message)

    def close(self) -> None:
        if self._backend is not None:
            self._backend.close()
            self._backend = None
