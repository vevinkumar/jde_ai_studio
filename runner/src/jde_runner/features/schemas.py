"""Shared argument schema pieces."""
from __future__ import annotations

WAIT = {"type": "number", "minimum": 0, "maximum": 600,
        "description": "Seconds to wait for the result before returning a job id (default from the profile)"}
DS = {"type": "string", "description": "Leave this out. Only set it when the developer names an exact override "
                                       "data source; by default the signed-in environment's own mapping is used"}
WHERE = {"type": "array", "items": {"type": "string"}, "maxItems": 50,
         "description": "Filters, ANDed: 'ALIAS<op>value' (= != < <= > >=), 'ALIAS IN a|b', 'ALIAS NOT IN a|b', "
                        "'ALIAS BETWEEN lo|hi', 'ALIAS NOT BETWEEN lo|hi', 'ALIAS LIKE %text%'. A bare 'OR' "
                        "starts a new group. Business view columns as TABLE.ALIAS. Dates YYYY-MM-DD."}
TABLE = {"type": "string", "description": "Table (e.g. F0101) or business view (e.g. V0101C)"}
COLS = {"type": "array", "items": {"type": "string"}, "maxItems": 200,
        "description": "JDE column aliases such as CO, NAME, CRCD (not English names). Call jde_table_columns first "
                       "if you are not sure of the aliases"}
NAME = {"type": "string", "maxLength": 40}
B64 = {"type": "string", "maxLength": 40_000_000, "description": "File content, base64"}
SHA256 = {"type": "string", "maxLength": 64, "description": "SHA-256 of the decoded file, hex"}


def obj(required: list[str] | None = None, **props) -> dict:
    """Object schema; every tool also accepts wait_seconds."""
    return {"type": "object", "required": required or [], "properties": dict(props, wait_seconds=WAIT)}
