"""Optional HTTP API (production-ish). Install extras first:

    pip install -e ".[api]"
    uvicorn api.main:app --reload

Endpoints:
    GET  /            reference UI (web/index.html)
    POST /simplify    {"text": "...", "level": "plain"}          (uses an LLM provider)
    POST /verify      {"source": "...", "output": "..."}         (no LLM, offline)
    GET  /health

All shared endpoint logic lives in `clara.service.ClaraService` so this FastAPI
app and the zero-dependency dev server (`web/serve.py`) never drift.
"""
from __future__ import annotations

from pathlib import Path

from fastapi import Depends, FastAPI, Header, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel

from clara.i18n import ui_strings
from clara.proxy import completion_response, models_response, proxy_chat, stream_events
from clara.service import ClaraService, ServiceError

app = FastAPI(title="Clara", description="Verified plain-language rewriting.")

_INDEX = Path(__file__).resolve().parent.parent / "web" / "index.html"
_svc = ClaraService()
_reviews = _svc.reviews
_auth = _svc.auth


@app.exception_handler(ServiceError)
def _handle_service_error(_request: Request, exc: ServiceError) -> JSONResponse:
    return JSONResponse({"error": exc.message}, status_code=exc.status, headers=exc.headers)


def require_api_access(
    request: Request,
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
) -> None:
    """Enforce optional CLARA_API_KEY and CLARA_RATE_LIMIT_RPM on LLM/ingest endpoints."""
    client_ip = request.client.host if request.client else "unknown"
    _svc.check_api_access(client_ip=client_ip, authorization=authorization, x_api_key=x_api_key)


class SimplifyRequest(BaseModel):
    text: str
    level: str = "plain"
    grade: int | None = None
    lang: str = "en"
    provider: str | None = None


class StructuredSimplifyRequest(BaseModel):
    blocks: list[dict]
    level: str = "plain"
    grade: int | None = None
    lang: str = "en"
    provider: str | None = None


class VerifyRequest(BaseModel):
    source: str
    output: str
    lang: str = "en"


class GuardRequest(BaseModel):
    source: str
    output: str
    lang: str = "en"
    strict: bool = False


class RedactRequest(BaseModel):
    text: str
    include_vault: bool = False


class ActionPlanRequest(BaseModel):
    text: str
    lang: str = "en"


class EasyReadRequest(BaseModel):
    text: str
    lang: str = "en"
    provider: str | None = None
    symbols: str | None = None


class SymbolSearchRequest(BaseModel):
    keyword: str
    lang: str = "en"
    symbols: str | None = None
    limit: int = 12


class AskRequest(BaseModel):
    text: str
    lang: str = "en"
    provider: str | None = None
    symbols: str | None = None


class SemanticRequest(BaseModel):
    source: str
    output: str
    lang: str = "en"
    provider: str | None = None


class ExportRequest(BaseModel):
    format: str = "html"
    kind: str = "text"
    title: str = "Plain-language document"
    lang: str = "en"
    text: str | None = None
    lines: list[dict] | None = None
    blocks: list[dict] | None = None
    footer: str | None = None
    embed_images: bool = False
    toc: bool = True
    toc_label: str = "Contents"
    code_label: str = "Code"


class DocumentRequest(BaseModel):
    text: str = ""
    title: str | None = None
    toc_label: str = "Contents"
    code_label: str = "Code"


class IngestRequest(BaseModel):
    url: str | None = None
    filename: str | None = None
    content_b64: str | None = None
    ocr: str = "auto"


class Credentials(BaseModel):
    username: str
    password: str


# --- UI & static pages --------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
def index() -> str:
    if _INDEX.exists():
        return _INDEX.read_text(encoding="utf-8")
    return "<h1>Clara</h1><p>Reference UI not found. See web/index.html.</p>"


@app.get("/plan", response_class=HTMLResponse)
def plan_page() -> str:
    return _INDEX.with_name("plan.html").read_text(encoding="utf-8")


# --- Engine endpoints ---------------------------------------------------------

@app.post("/simplify")
def simplify_endpoint(req: SimplifyRequest, _access: None = Depends(require_api_access)) -> dict:
    return _svc.simplify(req.model_dump())


@app.post("/simplify_structured")
def simplify_structured_endpoint(
    req: StructuredSimplifyRequest, _access: None = Depends(require_api_access)
) -> dict:
    return _svc.simplify_structured(req.model_dump())


@app.post("/action-plan")
def action_plan_endpoint(req: ActionPlanRequest) -> dict:
    return _svc.action_plan(req.model_dump())


@app.post("/relations")
def relations_endpoint(req: VerifyRequest) -> dict:
    return _svc.relations(req.model_dump())


@app.post("/verify")
def verify_endpoint(req: VerifyRequest) -> dict:
    return _svc.verify(req.model_dump())


@app.post("/guard")
def guard_endpoint(req: GuardRequest) -> dict:
    return _svc.guard(req.model_dump())


@app.post("/redact")
def redact_endpoint(req: RedactRequest) -> dict:
    return _svc.redact(req.model_dump())


@app.post("/easyread")
def easyread_endpoint(req: EasyReadRequest, _access: None = Depends(require_api_access)) -> dict:
    return _svc.easyread(req.model_dump())


@app.get("/board")
def board_endpoint(lang: str = "en", symbols: str | None = None) -> dict:
    return _svc.board(lang=lang, symbols=symbols)


@app.post("/ask")
def ask_endpoint(req: AskRequest, _access: None = Depends(require_api_access)) -> dict:
    return _svc.ask(req.model_dump())


@app.post("/pictograms/search")
def pictogram_search_endpoint(req: SymbolSearchRequest) -> dict:
    return _svc.pictogram_search(req.model_dump())


@app.post("/semantic")
def semantic_endpoint(req: SemanticRequest, _access: None = Depends(require_api_access)) -> dict:
    return _svc.semantic(req.model_dump())


@app.post("/ingest")
def ingest_endpoint(req: IngestRequest, _access: None = Depends(require_api_access)) -> dict:
    return _svc.ingest(req.model_dump())


@app.post("/document")
def document_endpoint(req: DocumentRequest) -> dict:
    return _svc.document(req.model_dump())


@app.post("/export")
def export_endpoint(req: ExportRequest) -> Response:
    out = _svc.export(req.model_dump())
    return Response(
        out.body,
        media_type=out.content_type,
        headers={"Content-Disposition": f'attachment; filename="{out.filename}"'},
    )


# --- Auth endpoints -----------------------------------------------------------

@app.get("/auth/status")
def auth_status(authorization: str | None = Header(default=None)) -> dict:
    return _svc.auth_status(authorization)


@app.post("/auth/register")
def auth_register(req: Credentials) -> dict:
    return _svc.auth_register(req.username, req.password)


@app.post("/auth/login")
def auth_login(req: Credentials) -> dict:
    return _svc.auth_login(req.username, req.password)


@app.post("/auth/users")
def auth_users(authorization: str | None = Header(default=None)) -> dict:
    return _svc.auth_users(authorization)


@app.post("/auth/logout")
def auth_logout(authorization: str | None = Header(default=None)) -> dict:
    return _svc.auth_logout(authorization)


# --- Review workflow endpoints ------------------------------------------------

@app.post("/reviews/create")
def reviews_create(payload: dict, authorization: str | None = Header(default=None)) -> dict:
    return _svc.reviews_create(payload, authorization)


@app.post("/reviews/list")
def reviews_list(payload: dict, authorization: str | None = Header(default=None)) -> dict:
    return _svc.reviews_list(payload, authorization)


@app.post("/reviews/get")
def reviews_get(payload: dict, authorization: str | None = Header(default=None)) -> dict:
    return _svc.reviews_get(payload, authorization)


@app.post("/reviews/comment")
def reviews_comment(payload: dict, authorization: str | None = Header(default=None)) -> dict:
    return _svc.reviews_comment(payload, authorization)


@app.post("/reviews/status")
def reviews_status(payload: dict, authorization: str | None = Header(default=None)) -> dict:
    return _svc.reviews_status(payload, authorization)


@app.post("/reviews/assign")
def reviews_assign(payload: dict, authorization: str | None = Header(default=None)) -> dict:
    return _svc.reviews_assign(payload, authorization)


@app.post("/reviews/revision")
def reviews_revision(payload: dict, authorization: str | None = Header(default=None)) -> dict:
    return _svc.reviews_revision(payload, authorization)


# --- OpenAI-compatible accessibility proxy (clara-proxy) ----------------------

@app.post("/v1/chat/completions")
def openai_chat_completions(payload: dict, _access: None = Depends(require_api_access)):
    messages = payload.get("messages")
    if not isinstance(messages, list) or not messages:
        return JSONResponse({"error": {"message": "'messages' must be a non-empty list.",
                                       "type": "invalid_request_error"}}, status_code=400)
    mt, temp = payload.get("max_tokens"), payload.get("temperature")
    model = str(payload.get("model") or "")
    try:
        res = proxy_chat(
            messages,
            model=model,
            options=payload.get("clara") or {},
            max_tokens=2000 if mt is None else int(mt),
            temperature=0.2 if temp is None else float(temp),
        )
    except (TypeError, ValueError) as e:
        return JSONResponse({"error": {"message": str(e), "type": "invalid_request_error"}}, status_code=400)
    except RuntimeError as e:
        # e.g. a broken CLARA_PROFILE file — fail loudly, never silently drop
        # someone's accessibility settings.
        return JSONResponse({"error": {"message": str(e), "type": "server_error"}}, status_code=500)
    except Exception as e:
        return JSONResponse({"error": {"message": f"Upstream provider failed: {e}",
                                       "type": "upstream_error"}}, status_code=502)
    if payload.get("stream"):
        return StreamingResponse(stream_events(res, model), media_type="text/event-stream")
    return completion_response(res, model)


@app.get("/v1/models")
def openai_models() -> dict:
    return models_response()


@app.get("/i18n")
def i18n() -> dict:
    return ui_strings()


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}
