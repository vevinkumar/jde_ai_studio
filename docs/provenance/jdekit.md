# Provenance: jdekit

jdekit reads and writes files only; it calls no JDE function. Every format below is taken from Oracle
documentation, shipped client headers, or the customer's own OMW exports and spec exports of their own objects.

## Formats

| Format / structure | Used in | Source |
|---|---|---|
| PAR container: zip with `manifest.xml` (UTF-16), `F9860.xml`, `F9861.xml`, `F9862.xml`, `F9863.xml`, nested `specs.zip`, `include/`, `include64/`, `source/`, `source64/` | `par.py`, all generators | Customer's own OMW PAR exports (Object Management Workbench: Save / Export) |
| `manifest.xml` attributes (`name`, `release`, `type`, `hosttype`, `filelist`, `omwObject`) | `par.py` | Customer's own OMW PAR exports |
| Object librarian rows F9860, F9861, F9862, F9863 as `<table><row><col>` XML; F9860 fixed-width values | `par.py`, `builders/*` | Customer's own OMW PAR exports; column meanings: Oracle JD Edwards Object Management Workbench guide and the table headers `include64/f9860.h`, `f9861.h`, `f9862.h` |
| zip entry comment of `GBRSPEC/*.xml` = event rule record count | `par.py`, `validate.py` | Customer's own OMW PAR exports (comment equals the F98741 EVSEQ value of the object's own rows) |
| Report specs `RDASPEC/` (RDAReport, RDASection, RDAObject, RDAJoin, RDASort, RDASelect, RDADest, RDAMap), `RDATEXT/` | `builders/ube.py`, `read.py`, `validate.py` | Customer's own report PAR exports and spec exports (F98761 / F98760 rows of their own reports) |
| Event rule specs `GBRLINK/`, `GBRSPEC/` (GBRVAR, GBRCOMMENT, GBRASSIGN, GBRCRIT, GBRElse, GBREndIf, GBREndWhile, GBRBF, GBRFileIOOp, GBRSLBF, GBRRI, GBRFI) and operands (DSOBJ*) | `er.py`, `read.py`, `validate.py` | Customer's own PAR exports and spec exports (F98740 / F98741 rows); statement semantics: Oracle JD Edwards Development Tools: Event Rules guide |
| System function ids, system variable / constant / system value ids and argument values (`data/er_catalog.json`) | `er.py`, `read.py` | Tallied from the customer's own spec exports of their applications and reports (no customer object names kept); names as in Oracle JD Edwards Development Tools: Event Rules guide (system functions) |
| Expression Manager operations (`DSOBJExpression`, `DSOBJOperationHeader`) | `er.py` | Customer's own spec exports; function list: Oracle Event Rules guide (Expression Manager) |
| Event ids (report section events, form / control events, table events) | `events.py` | Customer's own spec exports (GBRLINK EventID); event names: Oracle Event Rules guide; control event macros: shipped header `jdedefn.h` |
| Table Design rows `DDTABL/`, `DDCLMN/`, `DDKEYH/`, `DDKEYD/` (F98710-F98713) | `builders/table.py`, `layouts.py` | Customer's own table PAR exports; table headers `include64/f98710.h` ... `f98713.h` |
| Generated table header `include/<table>.h` (row struct, index key structs, ID macros) | `builders/table.py`, `layouts.py` | Customer's own table PAR exports and the generated headers in their path code `include64/` |
| Business view spec `BUSVIEW/` (BSVW, Bob_Table, Bob_Column, Bob_Join) and header `BV<view>.h` | `builders/view.py`, `layouts.py` | Customer's own business view PAR exports and spec exports (F98720 rows) |
| Data structure spec `DSTMPL/` (DSTemplate, DSTemplateDetail; TemplateType PO, BSFN, MEDIA_OBJECT, RDA) and processing option texts `POTEXT/` (F98306) | `builders/dstr.py`, `layouts.py` | Customer's own data structure PAR exports and spec exports (F98743 / F98306 rows) |
| Data structure typedef block of a business function header | `builders/dstr.py` | Shipped business function headers (`include64/b*.h`) and the Data Structure design tool's "Create Typedef" output |
| C business function source / header layout | `builders/bsfn.py` | OMW source templates shipped in the path code (`work/B98SRC.TPL`, `B98HDR.TPL`, `B98BSFN.TPL`, `B98PROTO.TPL`); `jde.h`; Oracle JD Edwards Development Tools: APIs and Business Functions guide |
| Business function spec `BUSFUNC/` (BSFN element) | `builders/bsfn.py`, `builders/ner.py` | Customer's own BSFN / NER PAR exports (F98762 rows) |
| Table event rule links (`ProductType="TER"`, `GBRLINK/4.<table>...0.<event>.xml`) | `builders/ter.py` | Customer's own spec exports of table event rules (F98740 PRDTYP 4) |
| Application specs `FDASPEC/`, `FDATEXT/`, `SVRHDR/`, `SVRDTL/` (read and checked only) | `read.py`, `validate.py` | Customer's own application PAR exports |
| Spec export layout (specs.zip + `export.json` + minimal manifest) | `layouts.py` | The runner's `jde_spec_export` (this product) |
| Julian date `CYYDDD` | `par.py` | Oracle JD Edwards data dictionary documentation (date format) |
| OMW project naming convention | `naming.py` | Customer's own development standard; project id length from `include64/f98220.h` |
| Data dictionary data types (EVDT ids) | `datatypes.py`, `lookup.py` | Shipped header `jdekdcl.h` / data dictionary documentation; F9210 rows read by the runner |

## Not used

No kernel, OMW or PTI function is called from jdekit. Compilation (BusBuild), restore and check-in are done by
the runner or the developer.
