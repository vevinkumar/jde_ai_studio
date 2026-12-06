"""Exceptions shared by the jdekit modules."""
from __future__ import annotations


class BuildError(Exception):
    """The definition cannot be built; the message says what to fix."""


class ParError(Exception):
    """The bytes are not a readable PAR (zip with manifest.xml and specs.zip)."""
