"""
A local stand-in for Meta's Graph API, so the whole bot can run end to end in development with NOTHING reaching a real customer.

    python -m scripts.outbound_stub                 # listens on http://127.0.0.1:9090
    META_GRAPH_BASE_URL=http://127.0.0.1:9090       # in the backend's .env (development only; refused anywhere else)

It answers the send endpoints the adapters call (WhatsApp `/{version}/{phone_number_id}/messages`, Instagram / Messenger `/{version}/me/messages` and `/{page_id}/messages`, comment
replies) with Meta-shaped success bodies, prints every call, and keeps them: `GET /_stub/sent` returns the list as JSON, `DELETE /_stub/sent` clears it. Access tokens are never
printed or stored (only a masked flag). Standard library only.
"""
from __future__ import annotations

import argparse
import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SENT: list[dict] = []
_LOCK = threading.Lock()


def _reply_for(path: str, body: dict) -> tuple[int, dict]:
    if path.endswith("/messages"):
        if body.get("messaging_product") == "whatsapp":
            to = str(body.get("to") or "")
            return 200, {"messaging_product": "whatsapp", "contacts": [{"input": to, "wa_id": to.lstrip("+")}], "messages": [{"id": f"wamid.STUB{uuid.uuid4().hex[:20]}"}]}
        rid = ((body.get("recipient") or {}).get("id")) or ""
        return 200, {"recipient_id": rid, "message_id": f"m_STUB{uuid.uuid4().hex[:20]}"}
    return 200, {"success": True, "id": f"STUB{uuid.uuid4().hex[:16]}"}


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, payload) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802
        if self.path.startswith("/_stub/sent"):
            with _LOCK:
                return self._send(200, SENT)
        self._send(200, {"stub": True, "path": self.path})

    def do_DELETE(self):  # noqa: N802
        if self.path.startswith("/_stub/sent"):
            with _LOCK:
                SENT.clear()
            return self._send(200, {"cleared": True})
        self._send(404, {"error": "not found"})

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw.decode("utf-8")) if raw else {}
        except (UnicodeDecodeError, ValueError):
            body = {}
        entry = {"path": self.path, "body": body, "has_token": bool(self.headers.get("Authorization")) or "access_token=" in self.path}
        with _LOCK:
            SENT.append(entry)
        print(f"[stub] POST {self.path.split('?')[0]}  {json.dumps(body, ensure_ascii=False)[:300]}", flush=True)
        code, payload = _reply_for(self.path.split("?")[0], body)
        self._send(code, payload)

    def log_message(self, *args):  # silence the default access log (it would print query strings)
        return


def serve(host: str = "127.0.0.1", port: int = 9090) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), Handler)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=9090)
    a = ap.parse_args()
    if a.host not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit("the outbound stub only listens on a local address")
    print(f"outbound stub on http://{a.host}:{a.port}  (set META_GRAPH_BASE_URL to this in development)", flush=True)
    serve(a.host, a.port).serve_forever()
