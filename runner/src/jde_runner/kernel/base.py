"""What every kernel backend provides: column layouts and filtered row reads."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator, Protocol, Sequence

# Everest data types (EVDT) by id, as named in the data dictionary.
EVDT = {1: "Character", 2: "String", 3: "Short", 5: "Long", 7: "ID", 9: "Math Numeric", 11: "Date",
        15: "Integer", 20: "Text", 55: "UTime"}
INTEGER_TYPES = ("Integer", "Long", "ID", "Short")
COMPARISONS = ("=", "!=", "<", "<=", ">", ">=")


class KernelError(Exception):
    """The kernel refused a call, or the session is not available."""


@dataclass(frozen=True)
class Column:
    alias: str
    type: str
    length: int = 0
    decimals: int = 0
    sql_name: str = ""

    def as_dict(self) -> dict:
        return {"alias": self.alias, "type": self.type, "length": self.length, "decimals": self.decimals,
                "sql_name": self.sql_name}


@dataclass(frozen=True)
class ColRef:
    """A column of a table, or of table instance n inside a business view."""
    table: str
    instance: int
    alias: str
    type: str


@dataclass(frozen=True)
class Condition:
    """One single-value comparison. value is canonical text: dates YYYY-MM-DD, numbers as decimals."""
    ref: ColRef
    op: str
    value: str


class Backend(Protocol):
    release: str | None

    def columns(self, table: str, datasource: str | None) -> list[Column]:
        """Column layout of a table; KernelError if the table cannot be opened."""

    def select(self, name: str, is_view: bool, groups: Sequence[Sequence[Condition]],
               refs: Sequence[ColRef], datasource: str | None) -> Iterator[tuple[str, ...]]:
        """Rows matching any group (conditions in a group are ANDed), as formatted text for refs."""

    def glossary(self, item: str) -> str | None:
        """Data dictionary glossary text, if available."""

    def session_info(self) -> dict:
        """Facts about the attached session (environment, release)."""

    def close(self) -> None:
        """Release the session."""
