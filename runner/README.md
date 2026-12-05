# Runner

Runs on the developer's Windows fat client, in the developer's own session. It attaches to the signed-in E1
session through the documented JDB API and exposes read tools over MCP. Standard library only.

## Requirements

* Windows, E1 fat client on Tools 9.2.26.x, signed in.
* 64-bit Python 3.10+ (`python -c "import struct; print(struct.calcsize('P') * 8)"` prints `64`).

## Tools (phase 1, read-only)

| Tool | Use |
|---|---|
| `jde_probe` | Check the client, the session and the Tools release |
| `jde_table_columns` | Column layout of a table |
| `jde_count`, `jde_query` | Count or read rows of a table or business view |
| `jde_dd_item`, `jde_udc` | Data dictionary items; user defined codes |
| `jde_object`, `jde_project` | Object librarian entries and versions; OMW projects |
| `jde_where_used` | Cross reference lookups |
| `jde_job_status` | Result of a call that outlived its wait |
| `jde_settings` | The active profile and policy (no secrets) |

Filters: `ALIAS<op>value` with `= != < <= > >=`, `ALIAS IN a|b`, `ALIAS NOT IN a|b`, `ALIAS BETWEEN lo|hi`,
`ALIAS NOT BETWEEN lo|hi`, `ALIAS LIKE %text%`. Filters are ANDed; a bare `OR` starts a new group. Business view
columns are named `TABLE.ALIAS`. Dates as `YYYY-MM-DD` or `MM/DD/YYYY`.

## Tests

```
cd runner
python -m unittest discover -s tests -t .
```

The tests use the `fake` backend and run on any OS.
