# Provenance: jdekit applications and versions (jdekit-appl)

Modules `jdekit/src/jdekit/builders/appl.py`, `appl_patch.py`, `appl_clone.py`, `version.py`. They read and write
files only and call no JDE function. Formats already listed in [jdekit.md](jdekit.md) (PAR container, manifest,
F9860 / F9861 rows, `GBRLINK` / `GBRSPEC`, operands, system function catalog, `DSTMPL`, `RDASPEC`) are not
repeated.

| Format / structure / value | Used in | Source |
|---|---|---|
| Application spec records `FDASPEC/<app>.<record>.<form>.<k>.<k>.<k>.xml`: FDAApplication (1), FDAForm (2), controls (3), FDAColumn (5), FDADSTemplateExtension (8), FDAHyperItem (9), FDATabPage (13), FDATabPageChild (14), FDASubForm (17) | `appl.py`, `appl_patch.py`, `appl_clone.py` | Customer's own application PAR exports (F98750 rows of their own applications); record numbers and attribute names: shipped header `system/include/metadata/fdaspec.h` |
| Control records `FDAHyperButtonControl`, `FDAEditControl`, `FDACheckBoxControl`, `FDARadioButtonControl`, `FDAControl` (STATIC, GROUPBOX, TAB, PUSHBUTTON, COMBOBOX, TEXTVAR), `FDAGridControl` (incl. `ControlType="PC"`), `FDASubFormProxy` (incl. `SUBFORMPROXYALIAS`) and their attribute values (WinStyleFlag, StandardFlags, CGStyle, WindowItemId, coordinates) | `appl.py`, `appl_patch.py` | Customer's own application PAR exports built with Form Design Aid |
| Form type names (`FIND_BROWSE`, `SEARCH_SELECT`, `HEADERLESS_DETAIL`, `HEADER_DETAIL`, `FIX_INSPECT`, `MESSAGE_FORM`, `POWER_BROWSE`, `POWER_EDIT`, `PARENT_CHILD_BROWSE`) and F9865 form type codes (BR, SS, LD, HD, FI, MB, PB, PE, PC, RB, RE) | `appl.py` | Oracle JD Edwards Development Tools: Form Design Aid guide (form types); customer's own PAR exports (F9865 rows) |
| Form style bits (`FORMSTYLE`: no update / fetch header / detail, end on add, media object bits) | `appl.py` | Shipped header `jdekdcl.h` |
| Grid style and option bits (`GCS_*` window style, grid CGStyle, tree options), check box / combo / icon cell styles (`CGO_GCSCHECKBOX`, `CGO_GCCOMBOBOX`, `CGO_GCICONDISPLAY`) | `appl.py` | Shipped header `jdedecl.h` |
| Data dictionary override flags on controls and columns (`DD_NO_*`), tree column flags (`COLUMN_BELONGS_TO_TREE`, `COLUMN_TREE_HIDEINGRID`) | `appl.py` | Shipped headers `jdedefn.h`, `jdekdfn.h` |
| Subform state flags (reusable 0x20, edit 0x40) | `appl.py` | Shipped header `fdaspec.h` |
| Form / control / grid / tree event ids (GBRLINK EventID with `ProductType="FDA"`) | `appl.py`, `appl_patch.py` via `events.py` | Shipped header `jdedefn.h` (`WM_JDE*`, `GCN_*`, `PCN_*`, `TCN_*`); customer's own spec exports; names: Oracle Event Rules guide |
| Push button automatic behaviours (`PUSHB_*`) | `appl.py` | Customer's own application PAR exports; Oracle Form Design Aid guide (push button behaviours) |
| Standard hyper item command ids (Select / OK 1, Close / Cancel 2, Add 950, Copy 951, Delete 952, Find 953, File menu 200) | `appl.py`, `appl_patch.py` | Customer's own application PAR exports |
| Form interconnect data structure (`DSTMPL` TemplateType FORM / SUBFORM, `LengthInVersData`) and its mapping record (event 272, subform mapping event 32771) | `appl.py`, `appl_patch.py` | Customer's own application PAR exports |
| Call Form statement `GBRFI` with `ERPARAM` | `appl.py`, `appl_patch.py` | Customer's own spec exports (F98741); Oracle Event Rules guide (form interconnections) |
| Application headers `SVRHDR` (`ProcessingOptionTemplateName`) and `SVRDTL` (`IsEntryPoint`, `FormInterconnectTemplateName`) | `appl.py` | Customer's own application PAR exports |
| Text records `FDATEXT/<app>.<TextId>.  .xml` | `appl.py`, `appl_patch.py`, `appl_clone.py` | Customer's own application PAR exports |
| Form rows F9865 (`SW*` columns) in `F9865.xml` | `appl.py`, `appl_clone.py` | Customer's own application PAR exports; column meanings: table header `include64/f9865.h` |
| F9860 values of an application (`SIFUNO APPL`, `SIANSIF W`, `SIPID P98220W`, `SIMID1` = PO template) | `appl.py` | Customer's own application PAR exports; `include64/f9860.h` |
| Version override records `RDASPEC/<R>.<V>.6.*` (RDASort) and `.7.*` (RDASelect, `CRE_HEADER` / `CRE_NODE`) | `version.py` | Customer's own report and version spec exports (F98761 rows of their own versions); Oracle Report Design Aid guide (version data selection / sequencing) |
| Processing option blob F983051 `PODATA` (`values \0 format|template|ids \0\0`, UTF-16) and `DSTNM` | `version.py` | The customer's own F983051 rows; column meanings: table header `include64/f983051.h` |
| Version specs zip member `PODATA/<OBJ>.<VER>.json` | `version.py` | This product (format defined here, see docs/jdekit-appl.md) |
| Version naming (`XJDE*` / `ZJDE*` reserved for shipped versions) | `version.py` | Oracle JD Edwards Batch Versions guide |
