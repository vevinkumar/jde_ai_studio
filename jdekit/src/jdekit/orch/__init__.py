"""Orchestrator Studio import zips: build from a definition, lint, inspect (pure Python, offline).

  build(definition) -> bytes        definition (dict) -> import zip; raises DefinitionError listing every problem
  lint(zip) -> dict                 {"errors", "warnings", "objects"} for a zip (bytes)
  inspect(zip) -> dict              entries, orchestrations (inputs, steps, mapped outputs), service requests, rules
  definition_help() -> str          the definition format, for an agent
  check_definition(definition)      the normalised definition (defaults filled, placeholder OMW names)
  objects(definition)               the UDOs a definition builds or uses (for the confirmed scope)

The design rules behind the checks are in docs/orchestration-guide.md.
"""
from __future__ import annotations

from .builder import build, objects
from .definition import DefinitionError
from .definition import check as check_definition
from .help import definition_help
from .lint import lint
from .reader import ZipFormatError, inspect

__all__ = ["build", "lint", "inspect", "definition_help", "check_definition", "objects", "DefinitionError",
           "ZipFormatError"]
