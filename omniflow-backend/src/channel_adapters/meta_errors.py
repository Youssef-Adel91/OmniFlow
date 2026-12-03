"""What Meta's Graph API says when it refuses a request, in one structured shape for the logs: HTTP status, error code, subcode, type and fbtrace_id (the id Meta support asks for).
NEVER the access token, a request header or the request body: the free-text message is scrubbed of anything that looks like a token before it is logged."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Final

# 190 = expired / invalid / revoked token, 102 = session invalid, 463 / 467 = expired / invalid session (older sub-codes some endpoints still return)
TOKEN_ERROR_CODES: Final[frozenset[int]] = frozenset({190, 102, 463, 467})
_TOKENISH = re.compile(r"(?i)\bEA[A-Za-z0-9]{12,}\b|bearer\s+[A-Za-z0-9._\-]+|access_token=[^&\s\"']+")


def redact(text: object, limit: int = 300) -> str:
    return _TOKENISH.sub("[redacted]", str(text or ""))[:limit]


@dataclass(frozen=True)
class GraphError:
    status: int
    code: int
    subcode: int
    type: str
    fbtrace_id: str
    message: str

    def is_token_error(self) -> bool:
        return self.code in TOKEN_ERROR_CODES or (self.type == "OAuthException" and self.code in (0, 190, 102))

    def log_fields(self) -> dict[str, Any]:
        return {"http_status": self.status, "error_code": self.code, "error_subcode": self.subcode, "error_type": self.type, "fbtrace_id": self.fbtrace_id, "error_message": self.message}


def _int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def parse_graph_error(response: Any) -> GraphError:
    """From an httpx.Response (anything with .status_code, .json(), .text)."""
    try:
        err = (response.json() or {}).get("error") or {}
        if not isinstance(err, dict):
            err = {}
    except Exception:  # noqa: BLE001
        err = {}
    message = err.get("message") or getattr(response, "text", "") or ""
    return GraphError(status=int(getattr(response, "status_code", 0) or 0), code=_int(err.get("code")), subcode=_int(err.get("error_subcode")), type=str(err.get("type") or ""),
                      fbtrace_id=str(err.get("fbtrace_id") or ""), message=redact(message))


def fields_from_exception(exc: BaseException) -> dict[str, Any]:
    """The same fields from a typed client exception (set by the clients), for the dispatcher's log lines."""
    return {"http_status": getattr(exc, "status_code", 0), "error_code": getattr(exc, "error_code", 0), "error_subcode": getattr(exc, "error_subcode", 0),
            "error_type": getattr(exc, "error_type", ""), "fbtrace_id": getattr(exc, "fbtrace_id", "")}
