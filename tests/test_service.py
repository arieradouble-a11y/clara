"""Cross-server parity tests ensuring FastAPI (`api/main.py`) and the reference
server (`web/serve.py`) behave identically through `clara.service.ClaraService`."""
from __future__ import annotations

import json
import threading
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest


@pytest.fixture(params=["fastapi", "reference"])
def server_call(request):
    if request.param == "fastapi":
        fastapi = pytest.importorskip("fastapi")
        _ = fastapi
        from fastapi.testclient import TestClient

        from api.main import app

        with TestClient(app) as client:
            def call(path: str, payload: dict | None = None, headers: dict | None = None):
                hdrs = headers or {}
                r = client.get(path, headers=hdrs) if payload is None else client.post(path, json=payload, headers=hdrs)
                ctype = r.headers.get("content-type", "")
                body = r.json() if "application/json" in ctype else r.text
                return r.status_code, body, dict(r.headers)
            yield call
    else:
        from web.serve import Handler

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def call(path: str, payload: dict | None = None, headers: dict | None = None):
            hdrs = {"Content-Type": "application/json", **(headers or {})}
            req = Request(
                f"http://127.0.0.1:{server.server_port}{path}",
                data=None if payload is None else json.dumps(payload).encode("utf-8"),
                headers=hdrs,
            )
            try:
                with urlopen(req, timeout=10) as resp:
                    ctype = resp.headers.get("Content-Type", "")
                    raw = resp.read().decode("utf-8")
                    body = json.loads(raw) if "application/json" in ctype else raw
                    return resp.status, body, dict(resp.headers)
            except HTTPError as e:
                raw = e.read().decode("utf-8")
                return e.code, json.loads(raw), dict(e.headers)

        try:
            yield call
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


def test_api_key_enforced_identically_on_both_servers(server_call, monkeypatch):
    monkeypatch.setenv("CLARA_PROVIDER", "mock")
    monkeypatch.setenv("CLARA_API_KEY", "test-secret-key")

    status, body, _ = server_call("/simplify", {"text": "Pay 500 dollars."})
    assert status == 401 and "error" in body

    # /verify is offline and does not require the LLM API key.
    status, body, _ = server_call("/verify", {"source": "Pay 500.", "output": "Pay 500."})
    assert status == 200 and body["faithfulness"]["ok"] is True

    # Valid key via X-API-Key or Bearer succeeds.
    status, body, _ = server_call("/simplify", {"text": "Pay 500 dollars."}, headers={"X-API-Key": "test-secret-key"})
    assert status == 200 and body["simplified"] == "Pay 500 dollars."

    status, body, _ = server_call(
        "/simplify", {"text": "Pay 500 dollars."}, headers={"Authorization": "Bearer test-secret-key"}
    )
    assert status == 200


def test_ingest_ssrf_blocked_on_both_servers(server_call, monkeypatch):
    monkeypatch.delenv("CLARA_API_KEY", raising=False)
    for bad in ("file:///etc/passwd", "http://127.0.0.1:8000/health"):
        status, body, _ = server_call("/ingest", {"url": bad})
        assert status == 400 and "error" in body


def test_consistent_error_shape_and_document_export(server_call, monkeypatch):
    monkeypatch.delenv("CLARA_API_KEY", raising=False)
    status, body, _ = server_call("/action-plan", {"text": ""})
    assert status == 400 and "error" in body

    status, body, _ = server_call("/document", {"text": "# Heading\n\nBody text."})
    assert status == 200 and "<article" in body["html"]

    status, html, _ = server_call("/export", {"kind": "text", "text": "Hello", "title": "Doc"})
    assert status == 200 and "<h1>Doc</h1>" in html

    status, g, _ = server_call(
        "/guard",
        {"source": "Give 5 mg.", "output": "Give 5 ml.", "lang": "en"},
    )
    assert status == 200 and g["verdict"] == "fail" and g["action"] == "block"
    assert any(f["code"] == "unit_mismatch" for f in g["findings"])
