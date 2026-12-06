"""Build business functions and table event rules on this client: C generation for NER and TER, compile, link.

EXTENDED FEATURE "busbuild" (policy: extended_features; see docs/provenance/runner-compile.md):

* NER / TER C generation: CompilER.dll exports jdeSetupCERforBB_V2, jdeCreateCFromERinBB and
  jdeCleanupCERforBB, the calls BusBuild makes before compiling an NER or table event rules.
* Link: Busbuild.exe -F<path code dir> reads <path code dir>\\work\\cmdfile.txt ("GL" then one <DLL>:<member>
  line per member) and relinks the DLL from the members' objects in obj64. BusBuild does not exit after a command
  file build; its Build Output pane is read with Windows UI Automation and BusBuild is ended when the build is
  done.

The compile itself is the Microsoft C compiler (cl) with the flags BusBuild uses for 64-bit business functions.
Fallback when this interface is switched off: the developer builds in BusBuild, or UI Automation of BusBuild's
own window (documented user actions) - not implemented.
"""
from __future__ import annotations

import datetime as dt
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

NAME = re.compile(r"[A-Z0-9_]{1,10}")
DEFAULT_CFLAGS = ('/Gz /Zp8 /Zi /W4 /MD /D "NDEBUG" /D "WIN32" /D "_WINDOWS" /D "UNICODE" /D "_UNICODE" '
                  '/D "USESPECIALGPA4BB" /D "USETABLEHEADERFROMINCLUDEA" /nologo /c')
SYSTEM_INCLUDES = ("include", "includev", r"include\workflow", r"include\jdesaw", r"include\connector",
                   r"include\metadata", r"include\xml")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
KEEP_BACKUPS = 3

# Reads BusBuild's windows: window titles, static texts and the Build Output document. Only Document and Text
# elements are searched (a walk of every element takes minutes on a busy machine).
UIA_SCRIPT = r"""
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$A = [Windows.Automation.AutomationElement]
$T = [Windows.Automation.ControlType]
$byPid = New-Object Windows.Automation.PropertyCondition($A::ProcessIdProperty, [int]$args[0])
$want = New-Object Windows.Automation.OrCondition(
  (New-Object Windows.Automation.PropertyCondition($A::ControlTypeProperty, $T::Document)),
  (New-Object Windows.Automation.PropertyCondition($A::ControlTypeProperty, $T::Text)))
foreach ($w in $A::RootElement.FindAll([Windows.Automation.TreeScope]::Children, $byPid)) {
  "== window: $($w.Current.Name)"
  foreach ($e in $w.FindAll([Windows.Automation.TreeScope]::Descendants, $want)) {
    if ($e.Current.ControlType.ProgrammaticName -eq 'ControlType.Document') {
      "-- output:"; $e.GetCurrentPattern([Windows.Automation.TextPattern]::Pattern).DocumentRange.GetText(200000)
    } elseif ($e.Current.Name) { "text | $($e.Current.Name)" }
  }
}
"""


class CompileError(Exception):
    pass


# -- names and libraries ------------------------------------------------------------------------------------------
def trigger_library(table: str) -> str:
    """The table event rule DLL of a table: F0-F1 JDBTRG1, F2-F4 JDBTRG2, F5-F8 JDBTRG3, F9 JDBTRG4."""
    m = re.fullmatch(r"F(\d)\w*", table.upper())
    if not m:
        raise CompileError(f"{table} is not a table name")
    return "JDBTRG" + "1122233334"[int(m.group(1))]


def kind_of(funo: str, srclng: str) -> str:
    funo, srclng = funo.strip().upper(), srclng.strip().upper()
    if funo == "TBLE":
        return "ter"
    if funo == "BSFN":
        return "ner" if srclng == "NER" else "c"
    raise CompileError(f"object type {funo or 'unknown'} is not built with BusBuild")


def resolve_dll(members: dict) -> str:
    """members {name: {"kind", "dll"}} -> the one DLL they all link into."""
    dlls = {}
    for name, m in members.items():
        dll = trigger_library(name) if m["kind"] == "ter" else (m.get("dll") or "").strip().upper()
        if not dll:
            raise CompileError(f"{name} has no business function library (F9860 SIPARDLL)")
        dlls[name] = dll
    if len(set(dlls.values())) != 1:
        raise CompileError("members are in different libraries; build them separately: "
                           + ", ".join(f"{n} {d}" for n, d in dlls.items()))
    dll = next(iter(dlls.values()))
    if not NAME.fullmatch(dll):
        raise CompileError(f"bad library name {dll!r}")
    return dll


# -- C generation (runs in the prepare process, with the kernel session) --------------------------------------------
def generate_c(backend, pathcode_dir: Path, member: str, kind: str, description: str) -> list[str]:
    """Generate source64\\<member>.c and include64\\<member>.h (TER: .hxx) from the event rules. Windows only."""
    import ctypes as C
    vp = C.c_void_p
    bin_dir = backend.system_bin
    path = os.path.join(bin_dir, "CompilER.dll")
    if not os.path.exists(path):
        raise CompileError(f"CompilER.dll not found in {bin_dir}")
    cer = C.WinDLL(path)
    setup, create, cleanup = cer.jdeSetupCERforBB_V2, cer.jdeCreateCFromERinBB, cer.jdeCleanupCERforBB
    setup.restype, setup.argtypes = vp, [vp, C.c_wchar_p, C.c_wchar_p, C.c_int, C.c_ushort, C.c_int]
    create.restype, create.argtypes = C.c_int, [vp, C.c_wchar_p, C.c_wchar_p, C.c_wchar_p]
    cleanup.argtypes = [C.POINTER(vp)]
    start = time.time()
    h = vp(setup(backend.huser, str(pathcode_dir / "spec"), str(pathcode_dir), 0, 64, 0))
    if not h.value:
        raise CompileError("the event rule compiler could not start (jdeSetupCERforBB_V2)")
    try:
        rc = create(h, "TBLE" if kind == "ter" else "BSFN", member, description[:60] or member)
    finally:
        cleanup(C.byref(h))
    files = [pathcode_dir / "source64" / f"{member.lower()}.c",
             pathcode_dir / "include64" / f"{member.lower()}.{'hxx' if kind == 'ter' else 'h'}"]
    stale = [str(f) for f in files if not f.exists() or f.stat().st_mtime < start - 1]
    if rc != 1 or stale:
        raise CompileError(f"C generation failed for {member} (rc {rc}; not written: {', '.join(stale) or 'none'})")
    return [str(f) for f in files]


# -- compile and link (no kernel session in this process) ----------------------------------------------------------
def write_cmdfile(path: Path, dll: str, members: list[str]) -> None:
    """ANSI, CRLF: BusBuild reads it with a byte-oriented reader (UTF-16 is misread)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(("GL\r\n" + "".join(f"{dll}:{m}\r\n" for m in members)).encode("ascii"))


def classify(text: str) -> str | None:
    """success / error / dialog from BusBuild's window text, None while it builds."""
    if "-- output:" in text and re.search(r"Built successfully|\d+\s+error\(s\)", text):
        m = re.search(r"(\d+)\s+error\(s\)", text)
        return "success" if "Built successfully" in text and (not m or m.group(1) == "0") else "error"
    windows = re.findall(r"^== window: (.*)$", text, re.M)
    if any(not w.startswith(("BusBuild", "Function Builder")) for w in windows):
        return "dialog"                                  # a message box stops the build
    return None


def output_of(text: str) -> str:
    out = text.split("-- output:", 1)[-1].strip() if "-- output:" in text else text.strip()
    return out[-4000:]


def prune_backups(folder: Path, dll: str, keep: int = KEEP_BACKUPS) -> list[str]:
    pattern = re.compile(rf"{re.escape(dll)}\.dll\.\d{{14}}\.bak", re.I)
    baks = sorted((p for p in folder.glob(f"{dll}.dll.*.bak") if pattern.fullmatch(p.name)),
                  key=lambda p: p.name[-18:], reverse=True)
    for p in baks[keep:]:
        p.unlink(missing_ok=True)
    return [str(p) for p in baks[keep:]]


class Toolchain:
    """cl and BusBuild on this client. Settings from the profile's "compile" section."""

    def __init__(self, system_dir: Path, pathcode_dir: Path, vcvars: str, cflags: str = DEFAULT_CFLAGS,
                 backup_dir: Path | None = None, timeout: float = 600, read_timeout: float = 180):
        self.system_dir, self.pathcode_dir = system_dir, pathcode_dir
        self.vcvars, self.cflags = vcvars, cflags
        self.backup_dir = backup_dir or pathcode_dir / "work"
        self.timeout, self.read_timeout = timeout, read_timeout

    def compile(self, member: str) -> str:
        p = self.pathcode_dir
        src = next((s for s in (p / "source64" / f"{member}.c", p / "source" / f"{member}.c") if s.exists()), None)
        if src is None:
            raise CompileError(f"source not found: {p / 'source64' / (member + '.c')}")
        if not Path(self.vcvars).exists():
            raise CompileError(f"vcvars64.bat not found at {self.vcvars} (profile compile.vcvars)")
        obj = p / "obj64" / f"{member}.obj"
        obj.parent.mkdir(parents=True, exist_ok=True)
        incs = " ".join(f'/I "{d}"' for d in [p / "include64", *(self.system_dir / i for i in SYSTEM_INCLUDES)])
        script = (f'@call "{self.vcvars}" >nul\r\n'
                  f'cl {self.cflags} {incs} "{src}" /Fo"{obj}" /Fd"{p / "obj64" / member}.pdb"\r\n')
        bat = self.backup_dir / f"cl_{member}.cmd"
        bat.parent.mkdir(parents=True, exist_ok=True)
        bat.write_bytes(script.encode("mbcs" if os.name == "nt" else "utf-8"))
        r = subprocess.run(["cmd", "/d", "/c", str(bat)], capture_output=True, text=True, errors="replace",
                           timeout=self.timeout, creationflags=NO_WINDOW)
        out = (r.stdout + r.stderr).strip()
        bat.unlink(missing_ok=True)
        if r.returncode != 0:
            raise CompileError(f"compile failed for {member} (rc {r.returncode}):\n{out[-4000:]}")
        return out[-2000:]

    def _read_windows(self, pid: int) -> str | None:
        ps1 = self.backup_dir / "busbuild_read.ps1"
        ps1.write_text(UIA_SCRIPT, encoding="ascii")
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                                str(ps1), str(pid)], capture_output=True, text=True, errors="replace",
                               timeout=self.read_timeout, creationflags=NO_WINDOW)
        except subprocess.TimeoutExpired:
            return None
        return r.stdout

    def link(self, dll: str, members: list[str]) -> dict:
        p = self.pathcode_dir
        missing = [m for m in members if not (p / "obj64" / f"{m}.obj").exists()]
        if missing:
            raise CompileError(f"no object file in obj64 for {', '.join(missing)}; compile first")
        target = p / "bin64" / f"{dll}.dll"
        result = {"dll": str(target), "backup": None, "pruned": []}
        if target.exists():
            self.backup_dir.mkdir(parents=True, exist_ok=True)
            bak = self.backup_dir / f"{dll}.dll.{dt.datetime.now():%Y%m%d%H%M%S}.bak"
            shutil.copy2(target, bak)
            result["backup"], result["pruned"] = str(bak), prune_backups(self.backup_dir, dll)
        before = target.stat().st_mtime if target.exists() else 0.0

        def state():
            return (target.stat().st_mtime, target.stat().st_size) if target.exists() else (0.0, 0)

        cmdfile = p / "work" / "cmdfile.txt"
        old = cmdfile.read_bytes() if cmdfile.exists() else None
        write_cmdfile(cmdfile, dll, members)
        exe = self.system_dir / "bin64" / "Busbuild.exe"
        if not exe.exists():
            raise CompileError(f"Busbuild.exe not found in {exe.parent}")
        # an exact command line: -F<path> with no space after it, or BusBuild looks for "<path> \work\cmdfile.txt"
        proc = subprocess.Popen(f'"{exe}" -F{p}', cwd=str(exe.parent))
        text, status, slow_reads, last = "", "timeout", 0, None
        try:
            deadline = time.time() + self.timeout
            while time.time() < deadline:
                time.sleep(5)
                if proc.poll() is not None:
                    status = f"BusBuild exited (rc {proc.returncode})"
                    break
                got = self._read_windows(proc.pid)
                if got is None:
                    slow_reads += 1
                else:
                    text = got
                    status = classify(text) or status
                    if status in ("success", "error", "dialog"):
                        break
                now = state()
                if got is None and now[0] > before and now == last:   # relinked and unchanged for one poll
                    status = "success (library relinked; build output not read)"
                    break
                last = now
        finally:
            if proc.poll() is None:
                proc.kill()
            if old is None:
                cmdfile.unlink(missing_ok=True)
            else:
                cmdfile.write_bytes(old)
        result.update({"status": status, "relinked": target.exists() and target.stat().st_mtime > before,
                       "output": output_of(text), "slow_reads": slow_reads})
        if status == "dialog":
            result["hint"] = ("BusBuild showed a message box (for example a missing object); open BusBuild in the "
                              "client to see it")
        if not result["relinked"] and "LNK1104" in text:
            result["hint"] = (f"{dll}.dll is in use: close the client's applications or tools that loaded it, "
                              "then build again")
        return result
