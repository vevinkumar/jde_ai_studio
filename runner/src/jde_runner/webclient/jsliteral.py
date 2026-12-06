"""Parser for the JavaScript literals the E1 web client sends: object literals with unquoted keys, single or double
quoted strings, `new Array(...)`, numbers, true/false/null and bare identifiers (returned as text)."""
from __future__ import annotations

import re

_KEY = re.compile(r"[\w$]+")
_ATOM = re.compile(r"-?\d+(?:\.\d+)?|true|false|null|[\w$.]+")
_INT = re.compile(r"-?\d+")
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f"}


class LiteralError(ValueError):
    pass


def parse(text: str, start: int = 0):
    """The first literal in text from position start."""
    return _Parser(text, start).value()


class _Parser:
    def __init__(self, text: str, pos: int):
        self.s, self.i = text, pos

    def _skip(self) -> None:
        n = len(self.s)
        while self.i < n and self.s[self.i] in " \t\r\n":
            self.i += 1

    def _peek(self) -> str:
        self._skip()
        if self.i >= len(self.s):
            raise LiteralError("unexpected end of literal")
        return self.s[self.i]

    def value(self):
        c = self._peek()
        if c in "\"'":
            return self._string(c)
        if c == "{":
            return self._object()
        if c == "[":
            self.i += 1
            return self._items("]")
        if self.s.startswith("new Array(", self.i):
            self.i += len("new Array(")
            return self._items(")")
        m = _ATOM.match(self.s, self.i)
        if not m:
            raise LiteralError(f"unexpected {self.s[self.i:self.i + 20]!r}")
        self.i = m.end()
        t = m.group(0)
        if t in ("true", "false", "null"):
            return {"true": True, "false": False, "null": None}[t]
        if _INT.fullmatch(t):
            return int(t)
        if t[0].isdigit() or (t[0] == "-" and t[1:2].isdigit()):
            try:
                return float(t)
            except ValueError:
                return t
        return t

    def _object(self) -> dict:
        self.i += 1
        out = {}
        while True:
            c = self._peek()
            if c == "}":
                self.i += 1
                return out
            if c in "\"'":
                key = self._string(c)
            else:
                m = _KEY.match(self.s, self.i)
                if not m:
                    raise LiteralError(f"bad key at {self.s[self.i:self.i + 20]!r}")
                key, self.i = m.group(0), m.end()
            if self._peek() != ":":
                raise LiteralError(f"':' expected after {key}")
            self.i += 1
            out[key] = self.value()
            if self._peek() == ",":
                self.i += 1

    def _items(self, close: str) -> list:
        out = []
        while True:
            if self._peek() == close:
                self.i += 1
                return out
            out.append(self.value())
            if self._peek() == ",":
                self.i += 1

    def _string(self, quote: str) -> str:
        s, out = self.s, []
        self.i += 1
        while True:
            if self.i >= len(s):
                raise LiteralError("unterminated string")
            c = s[self.i]
            if c == quote:
                self.i += 1
                return "".join(out)
            if c == "\\":
                n = s[self.i + 1:self.i + 2]
                if n == "u":
                    out.append(chr(int(s[self.i + 2:self.i + 6], 16)))
                    self.i += 6
                    continue
                out.append(_ESCAPES.get(n, n))
                self.i += 2
                continue
            out.append(c)
            self.i += 1
