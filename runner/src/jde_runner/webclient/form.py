"""A form session on the development web client, driven over HTTP without a browser.

The session starts from a launch URL (launch.py) and keeps the form's state as the server reports it: control
values by title, buttons and exits by label, grids with rows, tab pages. Each step posts the event the browser
would post for the same user action; the response is a JavaScript literal {EVTS: [...]} whose events update the
state, or a new form page (next form, modal child form).

Steps (dicts):
  {"action": "set", "control": <title>, "value": <text>}       type into an edit control / choose a combo item
  {"action": "click", "control": <label>}                       toggle a check box / choose a radio button
  {"action": "press", "button": <label or control id>}         toolbar, exit, push button (Find, Select, OK ...)
  {"action": "select", "row": <index or cell text>, "grid"?}    select a grid row
  {"action": "cell", "row": <index | "new" | cell text>, "column": <title>, "value": <text>}   edit a grid cell
  {"action": "link", "row": ..., "column": <title>}             click a hyperlink cell
  {"action": "tab", "tab": <label>}                             change tab page
  {"action": "expand" | "collapse", "row": ...}                 parent/child grid node
  {"action": "attachments", "grid"?}                            mark rows that have media objects
  {"action": "query", "name": <saved query name or OMW name>}   apply a saved query
  {"action": "parallel"}                                        collect results of asynchronous event rules
"""
from __future__ import annotations

import html
import re
import urllib.parse

from .jsliteral import LiteralError, parse

ID = r"\d+(?:_\d+)+"
ERROR_COLOR = "#ff7c7c"
FORM_PAGE = "JDEDTAFactory.createInstance"
_CREATE = re.compile(r"JDEDTAFactory\.createInstance\(\w+," + ",".join(["'([^']*)'"] * 7) + r"\)")
_TITLE = re.compile(r"<TITLE>(.*?)</TITLE>", re.S | re.I)
_SECRET = re.compile(r"(jdeloginvalue=|Password=)[^&\"' ]*", re.I)
_INDEX = re.compile(r"0|[1-9]\d*")


class AppRunError(Exception):
    """A step or the launch failed; the message says what to change."""


def redact(text: str) -> str:
    return _SECRET.sub(r"\1***", text)


def unescape_u(text: str) -> str:
    return re.sub(r"%u([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), text)


def plain(markup: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", unescape_u(markup))).strip()


def icon_cell(value):
    """An icon column cell '<image path>=||=<tooltips>' -> the image file name ('' for the blank image)."""
    if not isinstance(value, str) or "=||=" not in value:
        return value
    image = value.split("=||=")[0].rsplit("/", 1)[-1]
    return "" if image == "blank.gif" else image


def _norm(text) -> str:
    return " ".join(str(text).replace(" ", " ").split()).lower()


class Grid:
    def __init__(self, cols=None):
        self.cols: list[str] = list(cols or [])
        self.rows: dict[int, list[str]] = {}
        self.check: dict[int, tuple[str, str]] = {}      # column -> (checked value, unchecked value)
        self.combo: dict[tuple[int, int], tuple[list, list]] = {}   # (row, col) -> (texts, keys)
        self.tree: dict[int, dict] | None = None
        self.hidden: set[int] = set()
        self.icons: dict[int, str] = {}
        self.selected = None
        self.edit_row = None

    def col_index(self, title: str) -> int:
        cols = [_norm(c) for c in self.cols]
        if _norm(title) not in cols:
            raise AppRunError(f"no grid column {title!r}; columns: {[c.replace(chr(10), ' ') for c in self.cols]}")
        return cols.index(_norm(title))

    def row_index(self, ref) -> int:
        """A row by index (an int or digits without leading zeros) or by the text of one of its cells."""
        text = str(ref).strip()
        if (isinstance(ref, int) or _INDEX.fullmatch(text)) and int(text) in self.rows:
            return int(text)
        for k in sorted(self.rows):
            if text in (c.strip() for c in self.rows[k]):
                return k
        raise AppRunError(f"no grid row {text!r} (by index or cell text)")

    def shift(self, at: int, by: int) -> None:
        """Insert (by=1) at row `at`, or delete (by=-1) row `at`, moving the rows after it."""
        def move(d):
            if by > 0:
                return {(k + 1 if k >= at else k): v for k, v in d.items()}
            return {(k - 1 if k > at else k): v for k, v in d.items() if k != at}
        self.rows = move(self.rows)
        if self.tree is not None:
            self.tree = move(self.tree)
        self.hidden = set(move({k: 1 for k in self.hidden}))

    def visible(self) -> list[int]:
        return [k for k in sorted(self.rows) if k not in self.hidden]

    def set_tree(self, row: int, fields: list) -> None:
        """A tree entry: [flags (2 expanded, 4 collapsed, 8 leaf), indent per level, bitmap, node text, ...]."""
        flags = int(fields[0]) if str(fields[0]).lstrip("-").isdigit() else 0
        indent = fields[1] if isinstance(fields[1], list) else []
        text = plain(str(fields[3])) if len(fields) > 3 else ""
        state = "expanded" if flags & 2 else "collapsed" if flags & 4 else "leaf"
        if self.tree is None:
            self.tree = {}
        self.tree[row] = {"level": max(len(indent) - 2, 0), "state": state, "text": text}
        cells = self.rows.setdefault(row, [""])
        if cells:
            cells[0] = text

    def summary(self, max_rows: int) -> dict:
        keys = self.visible()
        out = {"columns": [c.replace("\n", " ") for c in self.cols], "row_count": len(keys),
               "rows": [self.rows[k] for k in keys[:max_rows]], "selected": self.selected}
        clips = sorted(r for r, icon in self.icons.items() if icon == "pclip.gif")
        if clips:
            out["attachments"] = clips
        if self.tree is not None:
            out["tree"] = [self.tree.get(k) for k in keys[:max_rows]]
        if len(keys) > max_rows:
            out["more_rows"] = len(keys) - max_rows
        return out


def _cell_text(grid: Grid, row: int, col: int, value) -> str:
    if isinstance(value, list) and len(value) == 3:          # combo cell [selected index, texts, keys]
        texts, keys = [str(t) for t in value[1]], [str(k) for k in value[2]]
        grid.combo[(row, col)] = (texts, keys)
        i = int(value[0]) if str(value[0]).lstrip("-").isdigit() else -1
        return texts[i] if 0 < i < len(texts) else ""        # item 0 is "-- Select One --"
    if value is None:
        return ""
    return str(icon_cell(value)) if isinstance(value, str) else str(value)


class FormSession:
    """One application run. `http` has open(url, data: bytes | None = None) -> str and raises AppRunError."""

    def __init__(self, http, launch_url: str):
        self.http = http
        parts = urllib.parse.urlsplit(launch_url)
        self.base = f"{parts.scheme}://{parts.netloc}"
        self.servlet = self.base + parts.path
        self.closed = False
        self.unhandled: dict[int, int] = {}
        self.forms_seen: list[str] = []
        self._load(self.http.open(launch_url))

    # -- page parsing -----------------------------------------------------------------------------------------
    def _load(self, page: str) -> None:
        m = _CREATE.search(page)
        if not m:
            t = _TITLE.search(page)
            text = re.sub(r"\s+", " ", plain(re.sub(r"(?is)<(script|style)\b.*?</\1>", "", page)))[:300]
            raise AppRunError(f"the web client sent no form (page title {t.group(1).strip() if t else '?'!r}): "
                              f"{redact(text)}")
        self.name, path, self.stack, self.state, _, self.rid, self.form_oid = m.groups()
        self.post_url = self.base + path
        t = _TITLE.search(page)
        self.title = html.unescape(t.group(1).strip()) if t else ""
        self.forms_seen.append(self.form_oid or self.name)
        self.controls: dict[str, str] = {}       # title -> control id
        self.titles: dict[str, str] = {}         # control id -> title
        self.kinds: dict[str, str] = {}          # title -> edit | checkbox | radio:<group> | combo
        self.options: dict[str, list] = {}       # combo title -> [(value, text)]
        self.values: dict[str, str] = {}
        self.tabs: dict[str, str] = {}
        self.errors: list[str] = []
        self.error_controls: set[str] = set()
        self._controls(page)
        self.buttons = self._buttons(page)
        self.grids: dict[str, Grid] = {}
        self._grids(page)

    def _controls(self, markup: str) -> None:
        for s in re.finditer(r"<SELECT\b([^>]*)>(.*?)</SELECT>", markup, re.S | re.I):
            cid = re.search(r"\bID=[\"']?C(" + ID + ")", s.group(1), re.I)
            title = re.search(r"\btitle=\"([^\"]*)\"", s.group(1), re.I)
            if not (cid and title):
                continue
            name = html.unescape(title.group(1))
            opts, current = [], ""
            for o in re.finditer(r"<OPTION\b([^>]*)>(.*?)</OPTION>", s.group(2), re.S | re.I):
                v = re.search(r"VALUE=['\"]?([^'\" >]*)", o.group(1), re.I)
                opts.append((v.group(1) if v else "", plain(o.group(2))))
                if re.search(r"\bSELECTED\b", o.group(1), re.I):
                    current = opts[-1][1]
            self._add(name, cid.group(1), "combo", current)
            self.options[name] = opts
        for tag in re.finditer(r"<(?:INPUT|TEXTAREA)\b[^>]*>", markup, re.I):
            a = tag.group(0)
            cid = re.search(r"\bID=[\"']?C(" + ID + ")", a)
            kind = re.search(r"\bTYPE=[\"']?(checkbox|radio)\b", a, re.I)
            kind = kind.group(1).lower() if kind else "edit"
            # edit controls carry TITLE= (upper case); check boxes and radio buttons title= (lower case)
            title = re.search(r"\bTITLE=\"([^\"]*)\"", a, 0 if kind == "edit" else re.I)
            if not (cid and title):
                continue
            name = title.group(1) if kind == "edit" else html.unescape(title.group(1))
            checked = re.search(r"\schecked\b", a, re.I) is not None
            if kind == "checkbox":
                self._add(name, cid.group(1), kind, "checked" if checked else "unchecked")
            elif kind == "radio":
                group = re.search(r"\bNAME=[\"']?([\w.]+)", a, re.I)
                self._add(name, cid.group(1), "radio:" + (group.group(1) if group else ""),
                          "selected" if checked else "")
            else:
                v = re.search(r"\bVALUE=\"([^\"]*)\"", a, re.I)
                self._add(name, cid.group(1), kind, html.unescape(v.group(1)) if v else "")
        for d in re.finditer(r"id=divTC(" + ID + r")[^>]*title=%?\"?([^\">]*)\"?[^>]*>(.*?)</div>", markup,
                             re.S | re.I):
            self.titles[d.group(1)] = d.group(2)
            if d.group(2) not in self.controls:           # a static text shows its value under its own title
                self.values[d.group(2)] = plain(d.group(3))
        for t in re.finditer(r"onTabChange\('(\d+_\d+)','(tab[\d_.]+)'[^>]*TITLE=\"([^\"(]+?)\s*(?:\([^\"]*\))?\"",
                             markup):
            self.tabs[_norm(t.group(3))] = t.group(2)

    def _add(self, title: str, cid: str, kind: str, value: str) -> None:
        self.controls[title], self.titles[cid], self.kinds[title], self.values[title] = cid, title, kind, value

    @staticmethod
    def _buttons(page: str) -> dict:
        out: dict[str, str] = {}
        # hyper buttons post('<id>'); Delete posts behind a browser confirm: del('<ns>','<id>') / confirmPost(...)
        call = r"(?:post\(|del\('[^']*',|confirmPost\('[^']*',)'(" + ID + ")'"
        for b in re.finditer(r"ID=\"(hc_\w+|hc\d+_\d+)\"(?:(?!post\(|del\(|confirmPost\(|ID=\"hc).){0,1500}" + call,
                             page, re.S):
            out[b.group(1)[3:].lower()] = b.group(2)
        for b in re.finditer(r"title=\"([^\"(]+?)\s*(?:\([^\"]*\))?\"[^>]*onclick=\"[^\"]*" + call, page, re.I):
            out.setdefault(_norm(b.group(1)), b.group(2))
        for b in re.finditer(r"jdeWebGUIaddMenuItem\(\"[^\"]*\",\"([^\"]+)\",\"javascript:[^\"]*?post\('(" + ID
                             + r")'\)", page):                                       # form and row exits
            out.setdefault(_norm(html.unescape(b.group(1)).replace("&", "")), b.group(2))
        for b in re.finditer(r"<BUTTON NAME=(" + ID + r")\b[^>]*onClick=\"(?:oc|del)\('[^']*', '\1'\)\"[^>]*>(.*?)"
                             r"</BUTTON>", unescape_u(page), re.S | re.I):          # push buttons
            out.setdefault(_norm(plain(b.group(2)).replace("&", "")), b.group(1))
        return out

    def _grids(self, page: str) -> None:
        for g in re.finditer(r"var colLabels(" + ID + ") = ", page):
            gid = g.group(1)
            grid = self.grids[gid] = Grid(self._literal(page, g.end(), []))
            data = re.search(r"var gridData%s=" % re.escape(gid), page)
            rows = self._literal(page, data.end(), []) if data else []
            on = re.search(r"var colCheckOn%s\s*=\s*" % re.escape(gid), page)
            off = re.search(r"var colCheckOff%s\s*=\s*" % re.escape(gid), page)
            if on and off:
                for ci, pair in enumerate(zip(self._literal(page, on.end(), []), self._literal(page, off.end(), []))):
                    if pair[0] is not None:
                        grid.check[ci] = (str(pair[0]), str(pair[1]))
            for ri, r in enumerate(rows):
                if not isinstance(r, list):                    # trailing null of a parent/child grid
                    continue
                grid.rows[ri] = [_cell_text(grid, ri, ci, c) for ci, c in enumerate(r[2:])]
            tree = re.search(r"var treeData%s\s*=\s*" % re.escape(gid), page)
            if tree:
                grid.tree = {}
                for ri, t in enumerate(self._literal(page, tree.end(), []) or []):
                    if isinstance(t, list) and ri in grid.rows:
                        grid.set_tree(ri, t)

    @staticmethod
    def _literal(text: str, pos: int, default):
        try:
            return parse(text, pos)
        except (LiteralError, IndexError, ValueError):
            return default

    @staticmethod
    def _error_lines(markup: str) -> list[str]:
        markup = unescape_u(markup)
        found = re.findall(r"addError\('[^']*',\w+,'[^']*','([^']*)','[^']*',-?\d+,(\d+),'([^']*)'\)", markup)
        if found:                                            # (title, 2 error / 1 warning, error id)
            return [f"{'ERROR' if level == '2' else 'WARNING'} {code}: {title}" for title, level, code in found]
        if re.search(r"has 0 Errors 0 Warnings", plain(markup)):
            return []
        rows = [re.sub(r"\s+", " ", plain(r)) for r in re.split(r"</tr>", markup, flags=re.I)]
        return [r for r in rows if r and r not in ("Errors", "Warnings")]

    # -- events -----------------------------------------------------------------------------------------------
    def post(self, *events: dict, parallel: bool = False) -> list:
        if self.closed:
            raise AppRunError("the application has closed; no more steps can run")
        fields = [("jdemafjasLinkTarget", ""), ("formOID", self.form_oid), ("guiChangeOnly", "1"),
                  ("stackId", self.stack), ("RID", self.rid), ("portalContainerType", "Non-WebCenter"),
                  ("stateId", self.state), ("eventCount", str(len(events)))]
        fields += [("isParallel", "1")] if parallel else [("posX", "0"), ("posY", "0")]
        for n, ev in enumerate(events):
            fields += [(f"{n}_{k}", v) for k, v in ev.items()]
        body = self.http.open(self.post_url, urllib.parse.urlencode(fields).encode())
        if not body.lstrip().startswith("{"):
            if FORM_PAGE in body:                            # a next form
                self._load(body)
                return [{"EVT": "FORM", "VAL": self.title}]
            raise AppRunError(f"unexpected response from the web client: {redact(plain(body))[:300]}")
        try:
            evts = parse(body).get("EVTS", [])
        except (LiteralError, IndexError, AttributeError) as e:
            raise AppRunError(f"cannot read the web client's response: {e}") from None
        nav = [e for e in evts if e.get("EVT") in (1, 12) and "VAL" in e]   # 1 next form/closed, 12 modal form
        if nav:
            return self._navigate(nav[0])
        refresh = [e for e in evts if e.get("EVT") == 19 and "REFRESHFORM" in e]
        if refresh:                                          # modal closed: the browser re-submits the parent
            fields = re.findall(r"name=\"?(\w+)\"? value=\"([^\"]*)\"", refresh[0]["REFRESHFORM"])
            page = self.http.open(self.servlet, urllib.parse.urlencode(fields).encode())
            if FORM_PAGE in page:
                self._load(page)
                return [{"EVT": "FORM", "VAL": self.title}]
        self._apply(evts)
        return evts

    def _navigate(self, e: dict) -> list:
        val = str(e["VAL"])
        if e.get("URLTYPE") == "PARAMS_ONLY" or not val.startswith(("/", "http")):
            url = self.servlet + "?" + val
        else:
            url = urllib.parse.urljoin(self.post_url, val)
        page = self.http.open(url)
        if FORM_PAGE in page:
            self._load(page)
            return [{"EVT": "FORM", "VAL": self.title}]
        self.closed = True
        return [{"EVT": "CLOSED"}]

    def _grid(self, gid: str) -> Grid:
        return self.grids.setdefault(gid, Grid())

    def _apply(self, evts: list) -> None:
        for e in evts:
            code, cid = e.get("EVT"), str(e.get("ID", ""))
            if code == 203:                                  # row inserted (tab separated row values)
                g = self._grid(cid)
                row = int(e.get("ROW", len(g.rows)))
                if row in g.rows:
                    g.shift(row, 1)
                parts = str(e.get("VAL", "")).split("\t")
                if g.tree is not None:                       # parent/child: 6 tree fields first
                    g.rows[row] = [str(icon_cell(c)) for c in parts[8:]]
                    g.set_tree(row, self._tree_fields(parts[:6]))
                else:
                    g.rows[row] = [str(icon_cell(c)) for c in parts[2:]]
            elif code == 202:                                # row deleted
                self._grid(cid).shift(int(e.get("ROW", -1)), -1)
            elif code == 129 and "ROW" in e:                 # tree node changed
                g = self._grid(cid)
                if g.tree is not None:
                    g.set_tree(int(e["ROW"]), self._tree_fields(str(e.get("VAL", "")).split("\t")))
            elif code in (204, 205) and "ROW" in e:          # row shown / hidden (collapsed node)
                (self._grid(cid).hidden.add if code == 205 else self._grid(cid).hidden.discard)(int(e["ROW"]))
            elif code == 200 and "ROW" in e and "COL" in e:  # one cell's display value
                r = self._grid(cid).rows.setdefault(int(e["ROW"]), [])
                c = int(e["COL"])
                r.extend([""] * (c + 1 - len(r)))
                r[c] = plain(str(e.get("VAL", "")))
            elif code == 1200:                               # cell values of a row: COLS [{C, V}]
                g = self._grid(cid)
                row = int(e["ROW"])
                r = g.rows.setdefault(row, [])
                for cv in e.get("COLS", []):
                    c = int(cv["C"])
                    r.extend([""] * (c + 1 - len(r)))
                    r[c] = _cell_text(g, row, c, cv.get("V", ""))
            elif code == 220:                                # cell colour (error marking)
                key = f"{cid}.{e.get('ROW')}.{e.get('COL')}"
                (self.error_controls.add if str(e.get("VAL", "")).lower() == ERROR_COLOR
                 else self.error_controls.discard)(key)
            elif code in (223, 1223):                        # all rows deleted
                g = self._grid(cid)
                g.rows, g.edit_row = {}, None
                if g.tree is not None:
                    g.tree = {}
            elif code == 218:
                self._grid(cid).selected = e.get("ROW")
            elif code == 217:
                self._grid(cid).selected = None
            elif code == 216 and "ROW" in e:                 # row header icon (pclip.gif: has attachments)
                self._grid(cid).icons[int(e["ROW"])] = str(e.get("VAL", ""))
            elif code in (101, 102):                         # control re-rendered (102: a tab page)
                val = unescape_u(str(e.get("VAL", "")))
                if re.search(r"<(INPUT|TEXTAREA|SELECT)\b", val, re.I):
                    self._controls(val)
                else:
                    self.values[self.titles.get(cid, cid)] = plain(val)
            elif code == 4:                                  # error and warning summary
                self.errors = self._error_lines(str(e.get("VAL", "")))
            elif code == 113:                                # control colour (error marking)
                name = self.titles.get(cid, cid)
                (self.error_controls.add if str(e.get("VAL", "")).lower() == ERROR_COLOR
                 else self.error_controls.discard)(name)
            elif code in (226, 227, 252, 253):               # aggregate start/stop, cursor, default sort
                pass
            else:
                self.unhandled[code] = self.unhandled.get(code, 0) + 1

    def _tree_fields(self, parts: list) -> list:
        parts = parts + [""] * (6 - len(parts))
        indent = self._literal(unescape_u(parts[1]), 0, []) if parts[1] else []
        return [parts[0], indent if isinstance(indent, list) else [], *parts[2:6]]

    # -- steps ------------------------------------------------------------------------------------------------
    def step(self, s: dict) -> list:
        action = str(s.get("action", "")).lower()
        handler = getattr(self, f"_step_{action}", None)
        if handler is None:
            raise AppRunError(f"unknown step action {action!r}")
        return handler(s)

    def _need(self, s: dict, key: str) -> str:
        if key not in s or s[key] is None or str(s[key]).strip() == "":
            raise AppRunError(f"step {s.get('action')}: {key} is required")
        return str(s[key])

    def _step_set(self, s):
        title, value = self._need(s, "control").strip(), str(s.get("value", ""))
        cid = self.controls.get(title)
        if not cid:
            raise AppRunError(f"no control titled {title!r}; controls: {sorted(self.controls)}")
        if self.kinds.get(title) == "combo":
            opts = self.options.get(title, [])
            hit = [v for v, t in opts if _norm(t) == _norm(value)] or [v for v, _ in opts if v == value]
            if not hit:
                raise AppRunError(f"combo box {title!r} has no item {value!r}; items: {[t for _, t in opts][:30]}")
            self.values[title] = next(t for v, t in opts if v == hit[0])
            return self.post({"cmd": "comboChange", "ctrlID": cid, "ctrlVal": hit[0], "ctrlTitle": title})
        self.values[title] = value
        return self.post({"cmd": "ctrlExit", "ctrlID": cid, "ctrlVal": value, "ctrlTitle": title})

    def _step_click(self, s):
        title = self._need(s, "control").strip()
        cid, kind = self.controls.get(title), self.kinds.get(title, "")
        if kind != "checkbox" and not kind.startswith("radio"):
            raise AppRunError(f"no check box or radio button {title!r}; known: "
                              f"{sorted(t for t, k in self.kinds.items() if k not in ('edit', 'combo'))}")
        if kind.startswith("radio"):
            for t, k in self.kinds.items():
                if k == kind:
                    self.values[t] = ""
            self.values[title] = "selected"
            return self.post({"cmd": "ctrlExit", "ctrlID": cid, "ctrlVal": cid, "ctrlTitle": title})
        on = self.values.get(title) != "checked"
        self.values[title] = "checked" if on else "unchecked"
        ev = {"cmd": "ctrlExit", "ctrlID": cid, "ctrlTitle": title}
        if on:                                               # unchecking sends no value, as the browser does
            ev["ctrlVal"] = "on"
        return self.post(ev)

    def _step_press(self, s):
        ref = self._need(s, "button").strip()
        cid = ref if re.fullmatch(ID, ref) else self.buttons.get(_norm(ref))
        if not cid:
            raise AppRunError(f"no button or exit {ref!r}; known: {sorted(self.buttons)}")
        return self.post({"cmd": cid, "ctrlTitle": ""})

    def _grid_for(self, s, tree=False) -> tuple[str, Grid]:
        if tree:
            gid = next((k for k, g in self.grids.items() if g.tree is not None), None)
            if gid is None:
                raise AppRunError("the form has no parent/child grid")
            return gid, self.grids[gid]
        gid = str(s.get("grid") or next(iter(self.grids), "0_1"))
        if gid not in self.grids:
            raise AppRunError(f"no grid {gid}; grids: {sorted(self.grids)}")
        return gid, self.grids[gid]

    def _step_select(self, s):
        gid, g = self._grid_for(s)
        row = g.row_index(self._need(s, "row") if not isinstance(s.get("row"), int) else s["row"])
        return self.post({"cmd": "rowSelect", "ctrlID": f"{gid}.{row}", "ctrlVal": "select", "ctrlTitle": ""})

    def _step_cell(self, s):
        gid, g = self._grid_for(s)
        ci = g.col_index(self._need(s, "column"))
        ref, value = s.get("row"), str(s.get("value", ""))
        if str(ref).strip().lower() == "new":                # the empty add row at the end
            ri = max(g.rows) if g.rows else 0
            if any(c.strip() for c in g.rows.get(ri, [])):
                ri += 1
        else:
            ri = g.row_index(ref if isinstance(ref, int) else self._need(s, "row"))
        events = [] if g.edit_row == ri else [{"cmd": f"egr{gid}.{ri}.{ci}", "ctrlTitle": ""}]   # enter the row
        items = g.combo.get((ri, ci)) or next((v for (_, c), v in sorted(g.combo.items()) if c == ci), None)
        if items:
            texts, keys = items
            hit = [n for n, t in enumerate(texts) if _norm(t) == _norm(value)] or \
                  [n for n, k in enumerate(keys) if k.strip() == value.strip()]
            if not hit:
                raise AppRunError(f"grid combo box {s['column']!r} has no item {value!r}; items: {texts[:30]}")
            ev = {"cmd": "ECBSelChanged", "ctrlID": f"ecb{gid}.{ri}.{ci}", "ctrlVal": str(hit[0]), "ctrlTitle": ""}
            value = texts[hit[0]]
        elif ci in g.check:
            on, off = g.check[ci]
            v = value.strip().lower()
            if v in ("checked", "on", "true", on.lower()):
                value = on
            elif v in ("unchecked", "off", "false", "", off.lower()):
                value = off
            else:
                raise AppRunError(f"grid check box {s['column']!r} takes checked or unchecked, not {value!r}")
            ev = {"cmd": "gcSelChange", "ctrlID": f"gce{gid}.{ri}.{ci}", "ctrlVal": value, "ctrlTitle": ""}
        else:
            ev = {"cmd": "gcChange", "ctrlID": f"gce{gid}.{ri}.{ci}", "ctrlVal": value, "ctrlTitle": ""}
        evts = self.post(*events, ev)
        g = self.grids.get(gid, g)
        g.edit_row = ri
        r = g.rows.setdefault(ri, [""] * len(g.cols))
        if ci < len(r) and not any(e.get("EVT") in (200, 203) and e.get("ROW") == ri for e in evts):
            r[ci] = value
        return evts

    def _step_link(self, s):
        gid, g = self._grid_for(s)
        ci = g.col_index(self._need(s, "column"))
        ri = g.row_index(s["row"] if isinstance(s.get("row"), int) else self._need(s, "row"))
        return self.post({"cmd": f"gh{gid}.{ri}.{ci}", "ctrlTitle": ""})

    def _step_tab(self, s):
        name = self._need(s, "tab")
        cmd = self.tabs.get(_norm(name))
        if not cmd:
            raise AppRunError(f"no tab page {name!r}; tabs: {sorted(self.tabs)}")
        return self.post({"cmd": cmd, "ctrlTitle": ""})

    def _toggle(self, s):
        gid, g = self._grid_for(s, tree=True)
        ri = g.row_index(s["row"] if isinstance(s.get("row"), int) else self._need(s, "row"))
        return self.post({"cmd": f"pcexpcol{gid}.{ri}", "ctrlTitle": ""})

    _step_expand = _step_collapse = _toggle

    def _step_attachments(self, s):
        gid, _ = self._grid_for(s)
        return self.post({"cmd": f"mochk{gid}", "ctrlTitle": ""})

    def _step_parallel(self, s):
        return self.post({"cmd": "parallel", "ctrlID": "ALL", "ctrlVal": "ALL"}, parallel=True)

    def _step_query(self, s):
        name = self._need(s, "name").strip()
        evts = self.post({"cmd": "aqloadobjectallowaction.1", "ctrlTitle": ""})
        lit = next((e.get("json") for e in evts if e.get("EVT") == 702), None) or "{items:[]}"
        lit = re.sub(r"\}\s*\)", "}", re.sub(r"\(\s*\{", "{", lit))
        items = self._literal(lit, 0, {}).get("items", []) if lit else []
        q = next((x for x in items if _norm(x.get("name", "")) == _norm(name)
                  or x.get("omwObjectName") in (name, "*PUBLIC" + name)), None)
        if q is None:
            raise AppRunError(f"no saved query {name!r}; queries: {[x.get('name') for x in items if x.get('name')]}")
        omw = q["omwObjectName"]
        private = "false" if omw.startswith("*PUBLIC") else "true"
        return self.post({"cmd": f"aqloadquerylist.{omw.replace('*PUBLIC', '', 1)}\n{private}", "ctrlTitle": ""})

    # -- end and result ---------------------------------------------------------------------------------------
    def logout(self) -> None:
        try:
            self.http.open(self.base + "/jde/E1Client.mafService?jdeLoginAction=LOGOUT&e1.mode=view&e1.namespace="
                           "&RENDER_MAFLET=E1Menu&e1.state=maximized&e1.service=E1Client")
        except Exception:                                    # best effort
            pass

    def snapshot(self, max_rows: int = 20) -> dict:
        out = {"form": self.form_oid or self.name, "title": self.title, "closed": self.closed,
               "values": {k: v for k, v in self.values.items() if v},
               "buttons": sorted(self.buttons),
               "grids": {gid: g.summary(max_rows) for gid, g in self.grids.items()}}
        if self.errors or self.error_controls:
            out["errors"] = self.errors
            out["error_controls"] = sorted(self.error_controls)
        if self.tabs:
            out["tabs"] = sorted(self.tabs)
        return out


def check_expect(snapshot: dict, expect: dict) -> list[str]:
    """Problems with the final state: rows / min_rows (grid rows over all grids), text (substrings of the result),
    row_with ({column title: value} that some grid row must have), no_errors."""
    problems = []
    grids = snapshot.get("grids", {}).values()
    count = sum(g["row_count"] for g in grids)
    if "rows" in expect and count != expect["rows"]:
        problems.append(f"expected {expect['rows']} grid rows, got {count}")
    if "min_rows" in expect and count < expect["min_rows"]:
        problems.append(f"expected at least {expect['min_rows']} grid rows, got {count}")
    import json
    printed = [" | ".join(str(c).strip() for c in r) for g in grids for r in g["rows"]]
    blob = "\n".join([json.dumps(snapshot, ensure_ascii=False), *printed])
    problems += [f"text not found: {t!r}" for t in expect.get("text", []) if t not in blob]
    for want in expect.get("row_with", []):
        hit = False
        for g in grids:
            cols = [_norm(c) for c in g["columns"]]
            if any(_norm(c) not in cols for c in want):
                continue
            idx = {c: cols.index(_norm(c)) for c in want}
            hit = hit or any(all(idx[c] < len(r) and _norm(r[idx[c]]) == _norm(v) for c, v in want.items())
                             for r in g["rows"])
        if not hit:
            problems.append(f"no grid row with {want}")
    if expect.get("no_errors") and snapshot.get("errors"):
        problems.append("the form shows errors: " + "; ".join(snapshot["errors"]))
    return problems
