# Provenance: compile and link (runner-compile)

External functions, programs and formats used by `runner/src/jde_runner/kernel/compile.py`,
`runner/src/jde_runner/features/compile.py` and `runner/src/jde_runner/compile_prep.py` (tool `jde_compile`).

**Status: extended feature, pending pre-release review.** The tool is off unless the policy's
`extended_features` lists `busbuild`; when it is off, the tool is neither offered nor run.

## Why it exists

Oracle documents building business functions only as interactive actions: Build in OMW, or the BusBuild window.
Without this tool every C business function, NER and table event rule change waits for the developer to build it.

## C generation for NER and table event rules (`CompilER.dll`)

| Function | Used for | Source |
|---|---|---|
| `jdeSetupCERforBB_V2(hUser, <path code>\spec, <path code>, 0, 64, 0)` | Start the event rule compiler for the path code, 64-bit, source and header | Named export of `CompilER.dll`; arguments from analyzing how BusBuild calls it |
| `jdeCreateCFromERinBB(handle, "BSFN" or "TBLE", member, description)` | Write `source64\<member>.c` and `include64\<member>.h` (`.hxx` for table event rules); 1 = success | Named export of `CompilER.dll`; analyzing BusBuild |
| `jdeCleanupCERforBB(&handle)` | End the compiler | Named export of `CompilER.dll` |
| `JDB_InitEnv`, `JDB_InitUser`, `JDB_FreeUser`, `JDB_FreeEnv` | Session handle for the compiler (separate process) | JDB API reference |

## Compile

| Program / setting | Used for | Source |
|---|---|---|
| `vcvars64.bat`, `cl.exe` | Compile `source64\<member>.c` to `obj64\<member>.obj` | Microsoft C/C++ compiler documentation |
| Flags `/Gz /Zp8 /Zi /W4 /MD /D NDEBUG /D WIN32 /D _WINDOWS /D UNICODE /D _UNICODE /D USESPECIALGPA4BB /D USETABLEHEADERFROMINCLUDEA /nologo /c` | The flags BusBuild uses for 64-bit business functions | Customer's own build files (`obj64\<library>.mak` written by BusBuild); overridable in the profile |
| Include folders `<path code>\include64`, `system\include`, `includev`, `include\workflow`, `include\jdesaw`, `include\connector`, `include\metadata`, `include\xml` | Headers | Shipped client folders |

## Link (`Busbuild.exe`)

| Interface | Used for | Source |
|---|---|---|
| `Busbuild.exe -F<path code dir>` (exact command line, no space after the path) | Start BusBuild on a command file | Analyzing and process monitoring of BusBuild |
| `<path code dir>\work\cmdfile.txt`: ANSI, CRLF; `GL`, then one `<library>:<member>` line per member | Relink the library from the members' object files (`obj64`); GL does not compile | Analyzing and process monitoring of BusBuild |
| Table event rule libraries `JDBTRG1`-`JDBTRG4` by the table's first digit (F0-F1, F2-F4, F5-F8, F9) | The library of a table's event rules | Customer's own object librarian (F9860) and path code `bin64` folder |
| F9860 `SIPARDLL`, `SIFUNO`, `SISRCLNG`, `SIMD` | Library, object type, NER or C, description | JDB API reference; shipped header `f9860.h`; customer's own data |

BusBuild does not exit after a command-file build. Its windows are read with Windows UI Automation
(`System.Windows.Automation`: `AutomationElement.FindAll`, `PropertyCondition` on process id and control type,
`TextPattern.DocumentRange.GetText`; Microsoft .NET documentation), the result is taken from the Build Output text
("Built successfully", "n error(s)") or from a message box, and BusBuild is ended. The library is copied to the
runner's work folder before the link (newest three copies kept).

## Fallback: UI Automation of BusBuild (not implemented)

If the pre-release review rules out the command-file mode and `CompilER.dll`, the same result can come from
documented user actions only: the runner starts BusBuild normally and drives its window with Windows UI Automation as a developer
would (open the business function, choose Build; for NER and table event rules the Build in OMW Design), reading
the Build Output pane as above. It is slower and depends on window layouts, which can change with a tools release.
Until then, the developer builds in BusBuild when `busbuild` is switched off.

## Removing it

Delete `kernel/compile.py`, `features/compile.py`, `compile_prep.py`, `"compile"` in `features.FEATURE_MODULES`
and `busbuild` in `config.EXTENDED_FEATURES`. The Studio then asks the developer to build in BusBuild.
