"""OMW session on the signed-in fat client: the JDB session of the kernel backend, PTI.dll (OMW automation) and
the spec API.

Every OMW call goes through OmwSession.pti(), which refuses check-in, promote, project status changes, deletes,
transfers and the project-level PAR loaders whatever the caller asks, and allows only the calls the runner uses.
Feature modules get the session with omw_session(ctx); tests put a fake into ctx.omw_session first.

After ptiOMWImportObjectToProject or ptiOMWRestoreObjectToProject, freeing the JDB user and environment crashes
the process although every change is committed; finish() therefore leaves the session to the process exit.
"""
from __future__ import annotations

import ctypes as C
import datetime as dt
import os
import time
from pathlib import Path

from .base import KernelError
from .jdb import DBREF, JDEDATE, MATH_NUMERIC
from .omw_jdb import JdbTables
from .omw_par import SPEC_TYPES

W, vp, i = C.c_wchar, C.c_void_p, C.c_int
NID = W * 11
PASSED, SPEC_PASSED = 1, 26
SPEC_MISSING = (23, 24, 30)         # no entries, no more entries, record not found

# PTI calls the runner never makes, and name parts that are refused in any call.
REFUSED_CALLS = frozenset({
    "ptiOMWCheckInObjectFromProject", "ptiOMWLoadProjectFromPAR", "ptiCALoadProjectFromPAR",
    "ptiOMWPromoteObjectsinProject", "ptiOMWChangeProjectStatus", "ptiOMWDeleteOMWObject",
    "ptiOMWRollbackProjectFromF96700R", "ptiOMWRestoreProjectFromF96700R"})
REFUSED_PARTS = ("CheckIn", "Promote", "ChangeProjectStatus", "Delete", "Transfer", "LoadProjectFromPAR",
                 "RestoreProject", "RollbackProject")
ALLOWED_CALLS = frozenset({
    "ptiOMWSaveObjectFromProject", "ptiOMWRestoreObjectToProject", "ptiOMWAddObjectToProject",
    "ptiOMWRemoveObjectFromProject", "ptiOMWCopyOLObject", "ptiOMWCreateSimpleProject",
    "ptiOMWImportObjectToProject"})
LEAVE_OPEN_AFTER = frozenset({"ptiOMWImportObjectToProject", "ptiOMWRestoreObjectToProject"})
SAVE = "ptiOMWSaveObjectFromProject"
SAVE_GAP_SECONDS = 1.2              # the save history row is keyed by the second


def check_pti_call(name: str) -> None:
    """Raise KernelError for a PTI call the runner must not make."""
    if name in REFUSED_CALLS or any(part.lower() in name.lower() for part in REFUSED_PARTS):
        raise KernelError(f"{name} is refused: check-in, promote, status changes, deletes, transfers and project "
                          "PAR loads are done by a person in the client")
    if name not in ALLOWED_CALLS:
        raise KernelError(f"{name} is not an OMW call the runner makes")


# -- structures ----------------------------------------------------------------------------------------------------
class BLOB(C.Structure):            # JDETYPES.H jdedbblob
    _fields_ = [("lpValue", vp), ("lSize", C.c_uint), ("lMaxSize", C.c_uint), ("lCharSize", C.c_uint)]


class F98780R(C.Structure):         # include64/f98780r.h
    _fields_ = [("omwobjid", W * 201), ("rls", W * 11), ("jdevers", W * 11), ("omwot", W * 11),
                ("omrblob", BLOB), ("user", W * 11), ("utime", C.c_ushort * 8), ("pid", W * 11),
                ("mkey", W * 16), ("orfu1", W), ("orfu2", W), ("orfu3", W * 51), ("orfu4", W * 51),
                ("orfu5", W * 101), ("orfu6", W * 101), ("orfu7", MATH_NUMERIC), ("orfu8", MATH_NUMERIC),
                ("orfu9", C.c_ushort * 8), ("orfu10", C.c_ushort * 8)]


class KEY1_F98780R(C.Structure):
    _fields_ = [("omwobjid", W * 201), ("rls", W * 11), ("jdevers", W * 11)]


class F983051(C.Structure):         # include64/f983051.h
    _fields_ = [("pid", NID), ("vers", NID), ("reportid", C.c_uint), ("versionid", C.c_uint), ("jd", W * 51),
                ("excl", W), ("user", NID), ("vcd", JDEDATE), ("ved", JDEDATE), ("proptmid", C.c_uint),
                ("poid", C.c_uint), ("opcr", W), ("vlistmode", i), ("vertxtid", C.c_uint), ("chkoutsts", W),
                ("chkoutdat", JDEDATE), ("usr0", NID), ("vrsavail", W), ("enhv", NID), ("mkey", W * 16),
                ("podata", BLOB), ("dstnm", NID), ("vcc1", W * 4), ("vcc2", W * 4), ("vcc3", W * 4),
                ("vcc4", W * 4), ("vcc5", W * 4), ("frmtstr", W * 255)]


class KEY1_F983051(C.Structure):
    _fields_ = [("pid", NID), ("vers", NID)]


def _ol_fields(spec: str) -> list:
    """ctypes fields from 'name:len' (JCHAR[len]), 'name' (JCHAR), 'name:ID', 'name:DATE', 'name:MN'."""
    out = []
    for f in spec.split():
        n, _, t = f.partition(":")
        out.append((n, {"": W, "ID": C.c_uint, "DATE": JDEDATE, "MN": MATH_NUMERIC}.get(t) or W * int(t)))
    return out


class F9860(C.Structure):           # include64/f9860.h, prefix SI
    _fields_ = _ol_fields(
        "obnm:11 md:61 sy:5 syr:5 funo:5 funu:4 pfx:3 srclng:4 ansif cato:5 cldf cpyd omit opdf applid:ID "
        "curtyp:3 bflocn gboptn gtfile:11 gttype:11 gtffu1:11 jdetext propid:ID mid1:11 base:11 pardll:11 "
        "parobn:11 pkgcol:5 olcd01:5 olcd02:5 olcd03:5 olcd04:5 olcd05:5 pid:11 user:11 jobn:11 upmj:DATE upmt:MN")


class F9861(C.Structure):           # include64/f9861.h
    _fields_ = _ol_fields(
        "obnm:11 mkey:16 enhv:11 user:11 dm:DATE jdevers:11 msar:9 stce dvp mrgmod mrgopt rls:11 pathcd:11 "
        "modcmt:31 pid:11 jobn:11 upmj:DATE upmt:MN")


class F9862(C.Structure):           # include64/f9862.h
    _fields_ = _ol_fields(
        "obnm:11 fctnm:33 md:61 evdsc1:ID fctnid:ID dstmplid:ID jdevers:11 mrgmod mrgopt buf1:4 buf2:4 buf3:4 "
        "buf4:4 buf5:4 pid:11 user:11 jobn:11 upmj:DATE upmt:MN dstnm:11 evsk:37")


class SPECDATA(C.Structure):        # specencapstructures.h JDESPEC_DATA
    _fields_ = [("DataLen", C.c_uint), ("DataType", i), ("pSpecData", vp), ("pSpecInfo", vp), ("pRDBRec", vp)]


class KEY_NAMES(C.Structure):       # leading spec key of name-keyed types: name [, version], rest zero
    _fields_ = [("name", NID), ("version", NID), ("rest", C.c_byte * 256)]


class KEY_RDA(C.Structure):         # RDASPEC key: report, version, record type, ids
    _fields_ = [("name", NID), ("version", NID), ("rcrdtp", C.c_uint), ("id1", C.c_uint), ("id2", C.c_uint),
                ("id3", C.c_uint), ("id4", C.c_uint)]


class KEY1_GBRLINK(C.Structure):
    _fields_ = [("idProdType", C.c_uint), ("szApplication", NID), ("szVersion", NID), ("szForm", NID),
                ("id2", C.c_uint), ("idEvent", C.c_uint), ("id3", C.c_uint)]


class KEY1_GBRSPEC(C.Structure):
    _fields_ = [("szEventSpecKey", W * 37), ("idSeq", C.c_uint)]


class D9800100(C.Structure):        # GetAuditInfo (B9800100)
    _fields_ = [("szUserName", NID), ("jdDate", JDEDATE), ("mnTime", MATH_NUMERIC),
                ("szWorkstation_UserId", NID), ("szMachineKey", W * 16)]


class D9860WF(C.Structure):         # RequestCheckOut (N9860WA)
    _fields_ = [("szObjectID", W * 51), ("szWebObjectName", W * 31), ("szWebObjectUser", W * 31),
                ("szCodePath", NID), ("nReturn", i), ("szOMWProjectName", W * 31), ("szOMWObjectName", W * 201),
                ("szOMWObjectType", NID), ("szSourceRelease", NID), ("szErrorCode", NID)]


class D9000A(C.Structure):          # GetUID (B9090002)
    _fields_ = [("szTaskID", W * 37)]


VERSION_NAME_BYTES = 22             # report / version name in a local RDASPEC / RDATEXT version record


def omw_session(ctx):
    """The OMW session of this tool call (created on first use)."""
    s = getattr(ctx, "omw_session", None)
    if s is None:
        s = OmwSession(ctx.backend)
        ctx.omw_session = s
    return s


class OmwSession:
    """Kernel side of the OMW tools. Methods raise KernelError with a message the developer can act on."""

    def __init__(self, backend):
        if not getattr(backend, "system_bin", None):
            raise KernelError("OMW operations need the jdb backend of a signed-in fat client")
        self.b = backend
        self.leave_open = False
        self._last_save = 0.0
        f = backend.fn
        self._open = f("JDB_OpenTable", i, [vp, C.c_wchar_p, C.c_uint, vp, C.c_ushort, C.c_wchar_p, C.POINTER(vp)])
        self._close = f("JDB_CloseTable", i, [vp])
        self._fetch_keyed = f("JDB_FetchKeyed", i, [vp, C.c_uint, vp, C.c_short, vp, i])
        self._select_keyed = f("JDB_SelectKeyed", i, [vp, C.c_uint, vp, C.c_short])
        self._insert = f("JDB_InsertTable", i, [vp, C.c_wchar_p, C.c_uint, vp])
        self._update = f("JDB_UpdateTable", i, [vp, C.c_wchar_p, C.c_uint, C.c_uint, vp, C.c_short, vp])
        self._create_table = f("JDB_CreateTable", i, [vp, C.c_wchar_p, vp, vp, vp])
        self._parse = f("ParseNumericString", vp, [C.POINTER(MATH_NUMERIC), C.c_wchar_p])
        self._utime_now = f("jdeUTime_SetCurrentTime", C.c_short, [vp])
        self._env_name = f("jdeGetUsersEnvironmentName", vp, [vp, vp])
        self._env_pathcode = f("jdeGetEnvironmentPathCode", i, [vp, C.c_wchar_p, C.c_wchar_p])
        pti = os.path.join(backend.system_bin, "PTI.dll")
        if not os.path.exists(pti):
            raise KernelError(f"PTI.dll not found in {backend.system_bin}")
        self._pti = C.WinDLL(pti)
        self._user = None
        self._tables = None

    # -- session facts ----------------------------------------------------------------------------------------
    @property
    def environment(self) -> str:
        p = self._env_name(self.b.henv, self.b.huser)
        return C.wstring_at(p).strip() if p else ""

    @property
    def pathcode(self) -> str:
        buf = C.create_unicode_buffer(64)
        self._env_pathcode(self.b.huser, self.environment, buf)
        if not buf.value.strip():
            raise KernelError(f"no path code for environment {self.environment}")
        return buf.value.strip().upper()

    @property
    def pathcode_dir(self) -> Path:
        """<install>\\<path code>, next to the client's system folder."""
        return Path(self.b.system_bin).resolve().parent.parent / self.pathcode

    def signed_in(self) -> dict:
        """{'user', 'machine'} of the signed-in session (GetAuditInfo)."""
        if self._user is None:
            ds = D9800100()
            if self.call_bsfn("GetAuditInfo", ds) != 0 or not ds.szUserName.strip():
                raise KernelError("GetAuditInfo failed: cannot tell the signed-in user")
            self._user = {"user": ds.szUserName.strip(),
                          "machine": (ds.szMachineKey.strip() or os.environ.get("COMPUTERNAME", "")).upper()}
        return self._user

    @property
    def tables(self) -> JdbTables:
        if self._tables is None:
            self._tables = JdbTables(self.b, self.pathcode_dir / "include64")
        return self._tables

    # -- PTI ----------------------------------------------------------------------------------------------------
    def pti(self, name: str, *args: str) -> int:
        check_pti_call(name)
        f = getattr(self._pti, name, None)
        if f is None:
            raise KernelError(f"PTI.dll has no {name}")
        f.restype, f.argtypes = i, [C.c_wchar_p] * len(args)
        if name == SAVE:
            wait = self._last_save + SAVE_GAP_SECONDS - time.time()
            if wait > 0:
                time.sleep(wait)
        if name in LEAVE_OPEN_AFTER:
            self.leave_open = True
        rc = f(*[str(a) for a in args])
        if name == SAVE:
            self._last_save = time.time()
        return rc

    def finish(self) -> None:
        """End of the tool call: after an OMW import or restore the session is left to the process exit."""
        if self.leave_open:
            self.b.huser = C.c_void_p()
            self.b.henv = C.c_void_p()

    # -- business functions ------------------------------------------------------------------------------------
    def call_bsfn(self, name: str, ds) -> int:
        create = self.b.fn("jdeCreateBusinessFunctionParms", i, [vp, C.POINTER(vp), C.POINTER(vp)])
        free = self.b.fn("jdeFreeBusinessFunctionParms", None, [vp, vp])
        call = self.b.fn("jdeCallObject", C.c_uint, [C.c_wchar_p, vp, vp, vp, vp, vp, i, C.c_wchar_p,
                                                      C.c_wchar_p, i])
        bc, lpv = vp(), vp()
        if not create(self.b.huser, C.byref(bc), C.byref(lpv)):
            raise KernelError("jdeCreateBusinessFunctionParms failed")
        try:
            return call(name, None, bc, lpv, C.byref(ds), None, 0, None, None, 0)
        finally:
            free(bc, lpv)

    def new_task_id(self) -> str:
        ds = D9000A()
        if self.call_bsfn("GetUID", ds) != 0 or not ds.szTaskID.strip():
            raise KernelError("GetUID (B9090002) failed")
        return ds.szTaskID.strip()

    def request_checkout(self, oid: str, obj: str, user: str, pathcode: str, project: str, otype: str,
                         release: str) -> dict:
        """RequestCheckOut (N9860WA) of a UDO into project: token, checkout and the user's record."""
        ds = D9860WF(szObjectID=oid, szWebObjectName=obj, szWebObjectUser=user, szCodePath=pathcode,
                     szOMWProjectName=project, szOMWObjectName=obj, szOMWObjectType=otype, szSourceRelease=release)
        rc = self.call_bsfn("RequestCheckOut", ds)
        return {"rc": rc, "return": ds.nReturn, "error": ds.szErrorCode.strip()}

    # -- tables -------------------------------------------------------------------------------------------------
    def _open_table(self, table: str, index: int, ds: str | None) -> C.c_void_p:
        h = vp()
        if self._open(self.b.huser, table, index, None, 0, ds, C.byref(h)) != PASSED:
            raise KernelError(f"cannot open {table}" + (f" in {ds}" if ds else ""))
        return h

    def _stamp(self, row, pid: str = "P98220W") -> None:
        t = dt.datetime.now()
        who = self.signed_in()
        row.user, row.jobn, row.pid = who["user"][:10], who["machine"][:10], pid
        row.upmj = JDEDATE(t.year, t.month, t.day)
        self._parse(C.byref(row.upmt), f"{t:%H%M%S}")

    def _insert_row(self, table: str, row, ds: str | None = None) -> None:
        h = self._open_table(table, 0, ds)
        try:
            rc = self._insert(h, table, 0, C.byref(row))
        finally:
            self._close(h)
        if rc != PASSED:
            raise KernelError(f"{table} insert failed (rc {rc})")

    def repo_get(self, obj: str, release: str, datasource: str) -> bytes | None:
        """The PAR of the object's last save in a repository data source (F98780R), or None."""
        h = self._open_table("F98780R", 1, datasource)
        try:
            key, row = KEY1_F98780R(obj, release, ""), F98780R()
            if self._fetch_keyed(h, 1, C.byref(key), 3, C.byref(row), 0) != PASSED:
                return None
            b = row.omrblob
            return C.string_at(b.lpValue, b.lSize) if b.lpValue and b.lSize else b""
        finally:
            self._close(h)

    def table_exists(self, table: str) -> bool:
        """The table opens and selects in the environment's data source."""
        h = vp()
        if self._open(self.b.huser, table, 0, None, 0, None, C.byref(h)) != PASSED:
            return False
        try:
            return self._select_keyed(h, 0, None, 0) == PASSED
        finally:
            self._close(h)

    def create_table(self, table: str) -> int:
        """JDB_CreateTable: the table and its indexes from the local table spec, in the mapped data source."""
        return self._create_table(self.b.huser, table, None, None, None)

    # -- object librarian rows of a new object ------------------------------------------------------------------
    def _fill(self, cls, cols: dict, prefix: str = "SI"):
        row = cls()
        for name, typ in cls._fields_:
            v = cols.get(prefix + name.upper())
            if v is None:
                continue
            if typ is JDEDATE:
                d = int(v or 0)
                if d:
                    day = dt.date(1900 + d // 1000, 1, 1) + dt.timedelta(d % 1000 - 1)
                    setattr(row, name, JDEDATE(day.year, day.month, day.day))
            elif typ is MATH_NUMERIC:
                self._parse(C.byref(getattr(row, name)), v.strip() or "0")
            elif typ is C.c_uint:
                setattr(row, name, int(v or 0))
            elif typ is W:
                setattr(row, name, v[:1] or " ")
            else:
                v = v.rstrip()
                if len(v) >= typ._length_:
                    raise KernelError(f"{cls.__name__}.{name}: {v!r} is too long")
                setattr(row, name, v)
        return row

    def create_ol(self, obj: str, tabs: dict, release: str) -> list[str]:
        """Object librarian rows of a new object from the PAR's rows: F9860, F9862 (functions) and the F9861
        checkout row of this machine in the session's path code, as OMW adds a new object."""
        done = []
        r = self._fill(F9860, tabs["F9860"][0])
        self._stamp(r)
        self._insert_row("F9860", r)
        done.append(f"F9860 {obj} {r.funo}")
        for cols in tabs.get("F9862", []):
            f = self._fill(F9862, cols)
            self._stamp(f, f.pid)
            self._insert_row("F9862", f)
            done.append(f"F9862 {obj}.{f.fctnm}")
        c = F9861()
        self._stamp(c)
        c.obnm, c.mkey, c.jdevers, c.msar, c.stce, c.mrgmod = obj, self.signed_in()["machine"][:15], release, \
            "0", "3", "C"
        c.pathcd, c.dm = self.pathcode[:10], c.upmj
        self._insert_row("F9861", c)
        done.append(f"F9861 {obj} {c.pathcd}")
        return done

    def sync_ol(self, obj: str, tabs: dict) -> dict:
        """Description, column prefix and processing option template of the existing F9860 row from the PAR.
        Returns the changed properties {name: [old, new]}."""
        new = self._fill(F9860, tabs["F9860"][0])
        h = self._open_table("F9860", 1, None)
        try:
            key, row = (W * 11)(*obj), F9860()
            if self._fetch_keyed(h, 1, C.byref(key), 1, C.byref(row), 0) != PASSED:
                return {}
            changed = {p: [getattr(row, p).rstrip(), getattr(new, p).rstrip()] for p in ("pfx", "md", "mid1")
                       if getattr(row, p).rstrip() != getattr(new, p).rstrip()}
            if not changed:
                return {}
            row.pfx, row.md, row.mid1 = new.pfx, new.md, new.mid1
            self._stamp(row)
            rc = self._update(h, "F9860", 0, 1, C.byref(key), 1, C.byref(row))
            if rc != PASSED:
                raise KernelError(f"F9860 update of {obj} failed (rc {rc})")
            return changed
        finally:
            self._close(h)

    def import_par(self, project: str, obj: str, otype: str, release: str, par: bytes) -> int:
        """OMW import of a PAR: the PAR goes into the user's F98780US row, then ptiOMWImportObjectToProject
        writes the local specs from it (and removes the row)."""
        user = self.signed_in()["user"][:10]
        h = self._open_table("F98780US", 1, None)
        try:
            key, old = KEY1_F98780R(obj, release, user), F98780R()
            if self._fetch_keyed(h, 1, C.byref(key), 3, C.byref(old), 0) == PASSED:
                raise KernelError(f"F98780US already holds {obj}/{release}/{user} (a pending import or export)")
            buf = C.create_string_buffer(par, len(par))
            row = F98780R(obj, release, user, otype)
            row.omrblob = BLOB(C.cast(buf, vp), len(par), 0, len(par))
            row.user, row.pid, row.mkey = user, "OMW", self.signed_in()["machine"][:15]
            self._utime_now(C.byref(row.utime))
            rc = self._insert(h, "F98780US", 0, C.byref(row))
            if rc != PASSED:
                raise KernelError(f"F98780US insert failed (rc {rc})")
        finally:
            self._close(h)
        return self.pti("ptiOMWImportObjectToProject", project, obj, otype, release)

    # -- versions -----------------------------------------------------------------------------------------------
    def _spec(self):
        f = self.b.fn
        return {
            "open_local": f("jdeSpecOpenLocal", i, [C.POINTER(vp), vp, i]),
            "open_repo": f("jdeSpecOpenRepository", i, [C.POINTER(vp), C.c_wchar_p, i]),
            "open_file": f("jdeSpecOpenFile", i, [vp, C.POINTER(vp), i]),
            "open_central": f("jdeSpecOpenCentralIndexed", i, [C.POINTER(vp), vp, i, C.c_uint, C.c_wchar_p]),
            "select_keyed": f("jdeSpecSelectKeyed", i, [vp, vp, C.c_uint, i]),
            "select_all": f("jdeSpecSelectAll", i, [vp]),
            "fetch": f("jdeSpecFetch", i, [vp, C.POINTER(SPECDATA)]),
            "insert": f("jdeSpecInsert", i, [vp, C.POINTER(SPECDATA)]),
            "delete": f("jdeSpecDelete", i, [vp, vp, i]),
            "free": f("jdeSpecFreeData", i, [C.POINTER(SPECDATA)]),
            "commit": f("jdeSpecCommitEREvent", i, [vp]),
            "close": f("jdeSpecClose", i, [vp]),
            "close_repo": f("jdeSpecCloseRepository", i, [vp]),
        }

    def _local_records(self, sp, h, key, nkeys: int) -> list[bytes]:
        out = []
        if sp["select_keyed"](h, C.byref(key), C.sizeof(key), nkeys) == SPEC_PASSED:
            while True:
                d = SPECDATA()
                if sp["fetch"](h, C.byref(d)) != SPEC_PASSED:
                    break
                out.append(C.string_at(d.pSpecData, d.DataLen))
                sp["free"](C.byref(d))
        return out

    def version_exists(self, report: str, version: str) -> bool:
        h = self._open_table("F983051", 1, None)
        try:
            return self._fetch_keyed(h, 1, C.byref(KEY1_F983051(report, version)), 2,
                                     C.byref(F983051()), 0) == PASSED
        finally:
            self._close(h)

    def create_version(self, src: str, sver: str, dst: str, dver: str, desc: str, no_po: bool = False,
                       po_template: str = "") -> str:
        """New version dst|dver as a copy of src|sver: the F983051 row and, for a batch version, the local
        RDASPEC / RDATEXT version records with the names replaced. Returns UBEVER or APPLVER."""
        h = self._open_table("F983051", 1, None)
        try:
            row = F983051()
            if self._fetch_keyed(h, 1, C.byref(KEY1_F983051(dst, dver)), 2, C.byref(F983051()), 0) == PASSED:
                raise KernelError(f"version {dst}|{dver} already exists")
            if self._fetch_keyed(h, 1, C.byref(KEY1_F983051(src, sver)), 2, C.byref(row), 0) != PASSED:
                raise KernelError(f"source version {src}|{sver} not found")
            interactive = row.vlistmode == 1
            if not interactive:
                self._copy_version_records(src, sver, dst, dver)
            row.pid, row.vers, row.jd = dst, dver, desc[:50]
            today = dt.date.today()
            row.vcd = row.ved = row.chkoutdat = JDEDATE(today.year, today.month, today.day)
            if no_po or po_template:
                row.dstnm, row.proptmid, row.poid, row.podata = po_template, 0, 0, BLOB()
            rc = self._insert(h, "F983051", 0, C.byref(row))
            if rc != PASSED:
                raise KernelError(f"F983051 insert {dst}|{dver} failed (rc {rc})")
            return "APPLVER" if interactive else "UBEVER"
        finally:
            self._close(h)

    def version_po(self, report: str, version: str):
        """(processing option template, PODATA text) of a version, or None when it is not in F983051."""
        h = self._open_table("F983051", 1, None)
        try:
            row = F983051()
            if self._fetch_keyed(h, 1, C.byref(KEY1_F983051(report, version)), 2, C.byref(row), 0) != PASSED:
                return None
            b = row.podata
            text = C.wstring_at(b.lpValue, b.lSize // 2) if b.lpValue and b.lSize else ""
            return row.dstnm.strip(), text
        finally:
            self._close(h)

    def put_version_po(self, report: str, version: str, template: str, text: str) -> None:
        """Write the version's processing option template (DSTNM) and PODATA text. The blob buffer belongs to
        the table request (JDB_SetBLOBSize), as the version applications write it; the row is read back."""
        set_size = self.b.fn("JDB_SetBLOBSize", vp, [vp, DBREF, C.c_uint32])
        h = self._open_table("F983051", 1, None)
        try:
            key, row = KEY1_F983051(report, version), F983051()
            if self._fetch_keyed(h, 1, C.byref(key), 2, C.byref(row), 0) != PASSED:
                raise KernelError(f"version {report}|{version} not found")
            nbytes = len(text) * 2
            p = set_size(h, DBREF("F983051", 0, "PODATA"), nbytes)
            if not p:
                raise KernelError("JDB_SetBLOBSize failed")
            C.memmove(p, (W * len(text))(*text), nbytes)
            row.dstnm = template
            row.podata.lpValue = p
            row.podata.lSize = row.podata.lCharSize = nbytes
            row.podata.lMaxSize = 0
            rc = self._update(h, "F983051", 0, 1, C.byref(key), 2, C.byref(row))
            if rc != PASSED:
                raise KernelError(f"F983051 update of {report}|{version} failed (rc {rc})")
        finally:
            self._close(h)
        back = self.version_po(report, version)
        if back is None or back[0] != template or back[1].rstrip("\0") != text.rstrip("\0"):
            raise KernelError(f"the processing options of {report}|{version} read back differently")

    def _copy_version_records(self, src: str, sver: str, dst: str, dver: str) -> None:
        sp = self._spec()
        names = {k: (v.encode("utf-16-le") + b"\0" * VERSION_NAME_BYTES)[:VERSION_NAME_BYTES]
                 for k, v in (("src", src), ("sver", sver), ("dst", dst), ("dver", dver))}
        for t in ("RDASPEC", "RDATEXT"):
            hs = vp()
            if sp["open_local"](C.byref(hs), self.b.huser, SPEC_TYPES[t]) != SPEC_PASSED:
                raise KernelError(f"jdeSpecOpenLocal {t} failed")
            try:
                recs = []
                for raw in self._local_records(sp, hs, KEY_NAMES(src, sver), 2):
                    b = bytearray(raw)
                    if b[8:30] != names["src"] or b[30:52] != names["sver"]:
                        raise KernelError(f"unexpected {t} record layout for {src}|{sver}")
                    b[8:30], b[30:52] = names["dst"], names["dver"]
                    recs.append(b)
                if self._local_records(sp, hs, KEY_NAMES(dst, dver), 2):
                    raise KernelError(f"local {t} already holds {dst}|{dver} records")
                for b in recs:
                    buf = (C.c_char * len(b)).from_buffer(b)
                    rc = sp["insert"](hs, C.byref(SPECDATA(len(b), 0, C.cast(buf, vp), None, None)))
                    if rc != SPEC_PASSED:
                        raise KernelError(f"jdeSpecInsert local {t} -> {rc}")
            finally:
                sp["close"](hs)

    def put_version_specs(self, report: str, version: str, zip_path: Path, keys: list, backup) -> int:
        """Replace the version's local override records of the given keys by the RDASPEC records of the zip.
        backup(bytes) receives the old records (4-byte length + record, repeated). Returns records inserted."""
        sp = self._spec()
        hl = vp()
        if sp["open_local"](C.byref(hl), self.b.huser, SPEC_TYPES["RDASPEC"]) != SPEC_PASSED:
            raise KernelError("jdeSpecOpenLocal RDASPEC failed")
        try:
            old = self._local_records(sp, hl, KEY_NAMES(report, version), 2)
            if not any(int.from_bytes(b[52:56], "little") == 1 for b in old):
                raise KernelError(f"version {report}|{version} has no local version header record "
                                  "(create it with jde_omw_version_create first)")
            backup(b"".join(len(b).to_bytes(4, "little") + b for b in old))
            for key in keys:
                rc = sp["delete"](hl, C.byref(KEY_RDA(report, version, *key)), 2 + len(key))
                if rc != SPEC_PASSED and rc not in SPEC_MISSING:
                    raise KernelError(f"jdeSpecDelete local RDASPEC {report}|{version} {key} -> {rc}")
            hr, hs, n = vp(), vp(), 0
            if sp["open_repo"](C.byref(hr), str(zip_path), 0) != SPEC_PASSED:
                raise KernelError("jdeSpecOpenRepository failed for the version specs zip")
            try:
                if sp["open_file"](hr, C.byref(hs), SPEC_TYPES["RDASPEC"]) != SPEC_PASSED or \
                        sp["select_all"](hs) != SPEC_PASSED:
                    raise KernelError("cannot read RDASPEC from the version specs zip")
                try:
                    while True:
                        d = SPECDATA()
                        if sp["fetch"](hs, C.byref(d)) != SPEC_PASSED:
                            break
                        rc = sp["insert"](hl, C.byref(d))
                        sp["free"](C.byref(d))
                        if rc != SPEC_PASSED:
                            raise KernelError(f"jdeSpecInsert local RDASPEC record {n + 1} -> {rc}")
                        n += 1
                finally:
                    sp["close"](hs)
            finally:
                sp["close_repo"](hr)
            return n
        finally:
            sp["close"](hl)

    # -- save location spec tables ------------------------------------------------------------------------------
    def stage_specs(self, zip_path: Path, pathcode: str, order: list, deletes: dict, by_type: dict,
                    want: dict) -> dict:
        """Replace the object's records in the spec tables of the save location path code by the records of
        the specs zip. Per type: delete the keys, insert every record of the zip; the inserted count must equal
        the zip's count, else it stops (the local specs are not touched). Returns {type: [deleted keys,
        inserted]}."""
        sp = self._spec()
        done = {}
        hr = vp()
        if sp["open_repo"](C.byref(hr), str(zip_path), 0) != SPEC_PASSED:
            raise KernelError("jdeSpecOpenRepository failed for the PAR's specs.zip")
        try:
            for t in order:
                hd = vp()
                rc = sp["open_central"](C.byref(hd), self.b.huser, SPEC_TYPES[t], 1, pathcode)
                if rc != SPEC_PASSED:
                    raise KernelError(f"jdeSpecOpenCentralIndexed {t} {pathcode} -> {rc}")
                try:
                    nd = 0
                    for k in sorted(deletes.get(t, ())):
                        if t == "GBRLINK":
                            key, n = KEY1_GBRLINK(k[0], k[1], k[2]), 3
                        elif t == "GBRSPEC":
                            key, n = KEY1_GBRSPEC(k[0]), 1
                        else:
                            key, n = KEY_NAMES(*k), len(k)
                        rc = sp["delete"](hd, C.byref(key), n)
                        if rc != SPEC_PASSED and rc not in SPEC_MISSING:
                            raise KernelError(f"jdeSpecDelete {t} {k} -> {rc}")
                        nd += 1
                    ni = 0
                    if t in by_type:
                        hs = vp()
                        if sp["open_file"](hr, C.byref(hs), SPEC_TYPES[t]) != SPEC_PASSED or \
                                sp["select_all"](hs) != SPEC_PASSED:
                            raise KernelError(f"cannot read {t} from the PAR's specs.zip")
                        try:
                            while True:
                                d = SPECDATA()
                                rc = sp["fetch"](hs, C.byref(d))
                                if rc != SPEC_PASSED:
                                    break
                                rc = sp["insert"](hd, C.byref(d))
                                sp["free"](C.byref(d))
                                if rc != SPEC_PASSED:
                                    raise KernelError(f"jdeSpecInsert {t} record {ni + 1} -> {rc}")
                                ni += 1
                        finally:
                            sp["close"](hs)
                        expected = sum(want.get(t, {}).values())
                        if ni != expected:
                            raise KernelError(f"{pathcode} {t}: {ni} of the PAR's {expected} records inserted")
                        if t == "GBRSPEC":
                            rc = sp["commit"](hd)
                            if rc != SPEC_PASSED:
                                raise KernelError(f"jdeSpecCommitEREvent -> {rc}")
                    done[t] = [nd, ni]
                finally:
                    sp["close"](hd)
        finally:
            sp["close_repo"](hr)
        return done

    # -- local data dictionary cache ----------------------------------------------------------------------------
    def purge_dd_cache(self, alias: str) -> list[str]:
        """Delete the item from the local DD spec caches (DDDICT, DDTEXT) so the client reads the new rows."""
        sp = self._spec()
        out = []
        for name in ("DDDICT", "DDTEXT"):
            h = vp()
            if sp["open_local"](C.byref(h), self.b.huser, SPEC_TYPES[name]) != SPEC_PASSED:
                out.append(f"{name}: not opened")
                continue
            try:
                rc = sp["delete"](h, C.byref(KEY_NAMES(alias)), 1)
                out.append(f"{name}: cleared" if rc == SPEC_PASSED or rc in SPEC_MISSING else f"{name}: rc {rc}")
            finally:
                sp["close"](h)
        return out
