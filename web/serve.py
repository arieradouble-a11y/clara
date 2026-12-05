#!/usr/bin/env python3
"""Zero-dependency dev server for the Clara reference UI.

Serves web/index.html and handles all Clara endpoints by delegating directly to
`clara.service.ClaraService` — no third-party web framework, just stock Python.

    py web/serve.py                 # http://localhost:8000
    py web/serve.py --port 9000

The "Check a rewrite" mode (/verify) needs no LLM and works fully offline.
"Simplify" uses whatever provider is set (default 'mock' echoes the text).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # make 'clara' importable

from clara.i18n import ui_strings  # noqa: E402
from clara.service import PROTECTED_PATHS, ClaraService, ServiceError  # noqa: E402

INDEX = Path(__file__).resolve().parent / "index.html"
_svc = ClaraService()
_reviews = _svc.reviews
_auth = _svc.auth
_MAX_BODY_BYTES = 15 * 1024 * 1024

_STATELESS_ROUTES = {
    "/simplify": _svc.simplify,
    "/simplify_structured": _svc.simplify_structured,
    "/verify": _svc.verify,
    "/guard": _svc.guard,
    "/redact": _svc.redact,
    "/action-plan": _svc.action_plan,
    "/relations": _svc.relations,
    "/easyread": _svc.easyread,
    "/ask": _svc.ask,
    "/pictograms/search": _svc.pictogram_search,
    "/semantic": _svc.semantic,
    "/ingest": _svc.ingest,
    "/document": _svc.document,
}

_AUTH_ROUTES = {
    "/reviews/create": _svc.reviews_create,
    "/reviews/list": _svc.reviews_list,
    "/reviews/get": _svc.reviews_get,
    "/reviews/comment": _svc.reviews_comment,
    "/reviews/status": _svc.reviews_status,
    "/reviews/assign": _svc.reviews_assign,
    "/reviews/revision": _svc.reviews_revision,
}


class Handler(BaseHTTPRequestHandler):
    def _send_json(self, obj, status=200, headers: dict[str, str] | None = None):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, body: bytes, content_type: str, filename: str):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict:
        n = int(self.headers.get("Content-Length", 0))
        if n < 0:
            raise ServiceError(400, "Invalid Content-Length")
        if n > _MAX_BODY_BYTES:
            raise ServiceError(413, f"Request body exceeds {_MAX_BODY_BYTES} bytes.")
        return json.loads(self.rfile.read(n).decode("utf-8")) if n else {}

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html", "/plan"):
            body = (INDEX.with_name("plan.html") if path == "/plan" else INDEX).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif path == "/health":
            self._send_json({"status": "ok"})
        elif path == "/i18n":
            self._send_json(ui_strings())
        elif path == "/board":
            q = parse_qs(urlparse(self.path).query)
            self._send_json(_svc.board(
                lang=q["lang"][0] if q.get("lang") else "en",
                symbols=q["symbols"][0] if q.get("symbols") else None,
            ))
        elif path == "/auth/status":
            self._send_json(_svc.auth_status(self.headers.get("Authorization")))
        else:
            self._send_json({"error": "not found"}, 404)

    def do_POST(self):
        auth_hdr = self.headers.get("Authorization")
        try:
            if self.path in PROTECTED_PATHS:
                client_ip = self.client_address[0] if self.client_address else "unknown"
                _svc.check_api_access(
                    client_ip=client_ip,
                    authorization=auth_hdr,
                    x_api_key=self.headers.get("X-API-Key"),
                )
            data = self._read_json()
            if self.path in _STATELESS_ROUTES:
                self._send_json(_STATELESS_ROUTES[self.path](data))
            elif self.path in _AUTH_ROUTES:
                self._send_json(_AUTH_ROUTES[self.path](data, auth_hdr))
            elif self.path == "/auth/register":
                self._send_json(_svc.auth_register(data.get("username", ""), data.get("password", "")))
            elif self.path == "/auth/login":
                self._send_json(_svc.auth_login(data.get("username", ""), data.get("password", "")))
            elif self.path == "/auth/users":
                self._send_json(_svc.auth_users(auth_hdr))
            elif self.path == "/auth/logout":
                self._send_json(_svc.auth_logout(auth_hdr))
            elif self.path == "/export":
                out = _svc.export(data)
                self._send_bytes(out.body, out.content_type, out.filename)
            else:
                self._send_json({"error": "not found"}, 404)
        except ServiceError as e:
            self._send_json({"error": e.message}, e.status, headers=e.headers)
        except Exception as e:  # keep the dev server up; surface the message to the UI
            self._send_json({"error": f"{type(e).__name__}: {e}"}, 400)

    def log_message(self, *args):  # quieter console
        pass


def main(argv=None):
    ap = argparse.ArgumentParser()
    # Honour $PORT so hosting platforms (Render, Fly, …) can assign one.
    default_port = int(os.environ.get("CLARA_PORT") or os.environ.get("PORT") or 8000)
    ap.add_argument("--port", type=int, default=default_port)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args(argv)
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Clara reference UI on http://{args.host}:{args.port}  (Ctrl+C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
