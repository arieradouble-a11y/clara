"""Shared, framework-agnostic HTTP service layer for Clara.

Both the FastAPI production app (`api/main.py`) and the zero-dependency dev
server (`web/serve.py`) delegate to `ClaraService` here so every endpoint,
validation rule, auth check, and error code stays identical in one place.
Stdlib + `clara.*` only — no web-framework imports.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass

from .actions import MAX_TEXT, action_plan, check_relations
from .auth import (
    AuthStore,
    RateLimitedError,
    RateLimiter,
    auth_enabled,
    bearer_token,
    can_approve,
    check_api_key,
    is_admin,
)
from .board import board
from .docview import to_document
from .easyread import ask, easy_read
from .export import document_html, document_pdf
from .guardrail import guard
from .ingest import from_url, ingest_bytes
from .llm import get_check_provider, get_provider
from .pictograms import get_symbol_provider
from .pii import redact
from .pipeline import simplify_structured, simplify_text
from .readability import analyze
from .review import ReviewStore
from .semantic import semantic_check
from .serialize import (
    easyread_dict,
    faithfulness_dict,
    readability_dict,
    result_dict,
    semantic_dict,
    structured_dict,
)
from .structure import block_dict, block_from_dict
from .verify import verify

MAX_B64_CHARS = 15_000_000
APPROVAL_STATUSES = {"approved", "rejected"}
PROTECTED_PATHS = {
    "/simplify",
    "/simplify_structured",
    "/easyread",
    "/ask",
    "/semantic",
    "/ingest",
    "/v1/chat/completions",
}


@dataclass
class ServiceError(Exception):
    """Framework-agnostic HTTP error mapped cleanly by both servers."""
    status: int
    message: str
    headers: dict[str, str] | None = None

    def __str__(self) -> str:
        return self.message


@dataclass
class ExportOutput:
    body: bytes
    content_type: str
    filename: str


class ClaraService:
    """Stateless engine operations + stateful auth/review stores."""

    def __init__(
        self,
        *,
        reviews: ReviewStore | None = None,
        auth: AuthStore | None = None,
        rate_limiter: RateLimiter | None = None,
    ) -> None:
        self.reviews = reviews or ReviewStore()
        self.auth = auth or AuthStore()
        self.rate_limiter = rate_limiter or RateLimiter()

    # --- access control -------------------------------------------------------

    def check_api_access(
        self,
        *,
        client_ip: str = "unknown",
        authorization: str | None = None,
        x_api_key: str | None = None,
    ) -> None:
        if not check_api_key(authorization, x_api_key):
            raise ServiceError(401, "Valid API key required")
        try:
            self.rate_limiter.check(client_ip)
        except RateLimitedError as e:
            raise ServiceError(429, str(e), headers={"Retry-After": str(e.retry_after)}) from e

    def require_user(self, authorization: str | None = None) -> dict | None:
        if not auth_enabled():
            return None
        user = self.auth.user_for_token(bearer_token(authorization))
        if not user:
            raise ServiceError(401, "Authentication required")
        return user

    # --- engine endpoints -----------------------------------------------------

    def simplify(self, data: dict) -> dict:
        provider_name = data.get("provider")
        provider = get_provider(provider_name) if provider_name else None
        res = simplify_text(
            data.get("text", ""),
            level=data.get("level", "plain"),
            provider=provider,
            grade=data.get("grade"),
            lang=data.get("lang", "en"),
        )
        return result_dict(res)

    def simplify_structured(self, data: dict) -> dict:
        provider_name = data.get("provider")
        provider = get_provider(provider_name) if provider_name else None
        blocks = [block_from_dict(b) for b in data.get("blocks", [])]
        res = simplify_structured(
            blocks,
            level=data.get("level", "plain"),
            provider=provider,
            grade=data.get("grade"),
            lang=data.get("lang", "en"),
        )
        return structured_dict(res)

    def verify(self, data: dict) -> dict:
        source, output = data.get("source", ""), data.get("output", "")
        lang = data.get("lang", "en")
        return {
            "faithfulness": faithfulness_dict(verify(source, output, lang=lang)),
            "source_readability": readability_dict(analyze(source, lang)),
            "output_readability": readability_dict(analyze(output, lang)),
        }

    def guard(self, data: dict) -> dict:
        source, output = data.get("source", ""), data.get("output", "")
        lang = data.get("lang", "en")
        strict = bool(data.get("strict", False))
        return guard(source, output, lang=lang, strict=strict).to_dict()

    def redact(self, data: dict) -> dict:
        include_vault = bool(data.get("include_vault", False))
        return redact(data.get("text", "")).to_dict(include_vault=include_vault)

    def action_plan(self, data: dict) -> dict:
        try:
            return action_plan(data.get("text", ""), data.get("lang", "en"))
        except ValueError as e:
            raise ServiceError(400, str(e)) from e

    def relations(self, data: dict) -> dict:
        source, output = data.get("source", ""), data.get("output", "")
        if max(len(source), len(output)) > MAX_TEXT:
            raise ServiceError(400, f"Text exceeds {MAX_TEXT} characters")
        return check_relations(source, output, data.get("lang", "en"))

    def easyread(self, data: dict) -> dict:
        provider_name = data.get("provider")
        provider = get_provider(provider_name) if provider_name else None
        res = easy_read(
            data.get("text", ""),
            provider=provider,
            lang=data.get("lang", "en"),
            symbols=data.get("symbols"),
        )
        return easyread_dict(res)

    def board(self, lang: str = "en", symbols: str | None = None) -> dict:
        return board(lang=lang, symbols=symbols)

    def ask(self, data: dict) -> dict:
        provider_name = data.get("provider")
        provider = get_provider(provider_name) if provider_name else None
        text = data.get("text", "")
        res = ask(text, provider=provider, lang=data.get("lang", "en"), symbols=data.get("symbols"))
        out = easyread_dict(res)
        out["question"] = text
        return out

    def pictogram_search(self, data: dict) -> dict:
        sp = get_symbol_provider(data.get("symbols"))
        hits = sp.search(data.get("keyword", ""), lang=data.get("lang", "en"), limit=int(data.get("limit", 12)))
        return {
            "provider": sp.name,
            "results": [{"id": s.id, "keyword": s.label, "image_url": s.image_url} for s in hits],
        }

    def semantic(self, data: dict) -> dict:
        provider = get_check_provider(data.get("provider"))
        rep = semantic_check(data.get("source", ""), data.get("output", ""),
                             provider=provider, lang=data.get("lang", "en"))
        return semantic_dict(rep)

    def ingest(self, data: dict) -> dict:
        try:
            if data.get("url"):
                res = from_url(data["url"])
            elif data.get("content_b64") is not None:
                b64 = data["content_b64"]
                if not isinstance(b64, str):
                    raise ServiceError(400, "content_b64 must be a base64 string.")
                if len(b64) > MAX_B64_CHARS:
                    raise ServiceError(413, "File payload is too large.")
                res = ingest_bytes(
                    data.get("filename") or "file.txt",
                    base64.b64decode(b64),
                    ocr=data.get("ocr", "auto"),
                )
            else:
                raise ServiceError(400, "Provide a url or a file.")
        except ServiceError:
            raise
        except RuntimeError as e:
            raise ServiceError(501, str(e)) from e
        except Exception as e:
            raise ServiceError(400, f"{type(e).__name__}: {e}") from e
        return {
            "text": res.text,
            "title": res.title,
            "kind": res.kind,
            "ocr_applied": res.ocr_applied,
            "blocks": [block_dict(b) for b in res.blocks],
        }

    def document(self, data: dict) -> dict:
        doc = to_document(
            data.get("text", "") or "",
            title=data.get("title"),
            toc_label=data.get("toc_label", "Contents"),
            code_label=data.get("code_label", "Code"),
        )
        return {
            "html": doc["html"],
            "outline": doc["outline"],
            "blocks": [block_dict(b) for b in doc["blocks"]],
        }

    def export(self, data: dict) -> ExportOutput:
        doc = document_html(
            title=data.get("title", "Plain-language document"),
            lang=data.get("lang", "en"),
            kind=data.get("kind", "text"),
            text=data.get("text"),
            lines=data.get("lines"),
            blocks=data.get("blocks"),
            footer=data.get("footer"),
            embed_images=bool(data.get("embed_images", False)),
            toc=bool(data.get("toc", True)),
            toc_label=data.get("toc_label", "Contents"),
            code_label=data.get("code_label", "Code"),
        )
        if data.get("format") == "pdf":
            try:
                pdf = document_pdf(doc)
            except RuntimeError as e:
                raise ServiceError(501, str(e)) from e
            return ExportOutput(pdf, "application/pdf", "clara.pdf")
        return ExportOutput(doc.encode("utf-8"), "text/html; charset=utf-8", "clara.html")

    # --- auth endpoints -------------------------------------------------------

    def auth_status(self, authorization: str | None = None) -> dict:
        user = self.auth.user_for_token(bearer_token(authorization)) if auth_enabled() else None
        return {"enabled": auth_enabled(), "users": self.auth.count_users(), "user": user}

    def auth_register(self, username: str, password: str) -> dict:
        if not auth_enabled():
            raise ServiceError(400, "Authentication is not enabled.")
        if self.auth.count_users() > 0:
            raise ServiceError(403, "Registration is closed. Ask an admin to add your account.")
        try:
            self.auth.create_user(username, password)
        except ValueError as e:
            raise ServiceError(400, str(e)) from e
        result = self.auth.login(username, password)
        assert result is not None
        return result

    def auth_login(self, username: str, password: str) -> dict:
        if not auth_enabled():
            raise ServiceError(400, "Authentication is not enabled.")
        try:
            result = self.auth.login(username, password)
        except RateLimitedError as e:
            raise ServiceError(429, str(e), headers={"Retry-After": str(e.retry_after)}) from e
        if not result:
            raise ServiceError(401, "Invalid username or password.")
        return result

    def auth_users(self, authorization: str | None = None) -> dict:
        user = self.require_user(authorization)
        if auth_enabled() and not is_admin(user):
            raise ServiceError(403, "Admin only.")
        return {"users": self.auth.list_users()}

    def auth_logout(self, authorization: str | None = None) -> dict:
        self.auth.logout(bearer_token(authorization))
        return {"ok": True}

    # --- review workflow endpoints -------------------------------------------

    def reviews_create(self, data: dict, authorization: str | None = None) -> dict:
        user = self.require_user(authorization)
        try:
            res = self.reviews.create_review(
                title=data.get("title", "Untitled"),
                source=data.get("source", ""),
                output=data.get("output", ""),
                lang=data.get("lang", "en"),
                level=data.get("level", "plain"),
                kind=data.get("kind", "text"),
                meta=data.get("meta"),
                faithful=data.get("faithful"),
                status=data.get("status", "in_review"),
                created_by=user["id"] if user else None,
                created_by_name=user["username"] if user else data.get("created_by_name"),
            )
        except ValueError as e:
            raise ServiceError(400, str(e)) from e
        if not res:
            raise ServiceError(500, "Failed to create review")
        return res

    def reviews_list(self, data: dict, authorization: str | None = None) -> dict:
        self.require_user(authorization)
        return {"reviews": self.reviews.list_reviews(status=data.get("status"))}

    def reviews_get(self, data: dict, authorization: str | None = None) -> dict:
        self.require_user(authorization)
        r = self.reviews.get_review(data.get("id"))
        if not r:
            raise ServiceError(404, "not found")
        return r

    def reviews_comment(self, data: dict, authorization: str | None = None) -> dict:
        user = self.require_user(authorization)
        author = user["username"] if user else data.get("author")
        r = self.reviews.add_comment(data.get("id"), author, data.get("body", ""))
        if not r:
            raise ServiceError(404, "not found")
        return r

    def reviews_status(self, data: dict, authorization: str | None = None) -> dict:
        user = self.require_user(authorization)
        status = data.get("status")
        current = self.reviews.get_review(data.get("id"))
        if not current:
            raise ServiceError(404, "not found")
        if status in APPROVAL_STATUSES and not can_approve(user, current.get("assignee_id")):
            raise ServiceError(403, "Only an admin or the assigned validator can approve or reject.")
        try:
            r = self.reviews.set_status(data.get("id"), status)
        except ValueError as e:
            raise ServiceError(400, str(e)) from e
        if not r:
            raise ServiceError(404, "not found")
        return r

    def reviews_assign(self, data: dict, authorization: str | None = None) -> dict:
        user = self.require_user(authorization)
        if auth_enabled() and not is_admin(user):
            raise ServiceError(403, "Only an admin can assign reviews.")
        r = self.reviews.assign_review(data.get("id"), data.get("assignee_id"), data.get("assignee_name"))
        if not r:
            raise ServiceError(404, "not found")
        return r

    def reviews_revision(self, data: dict, authorization: str | None = None) -> dict:
        self.require_user(authorization)
        r = self.reviews.add_revision(
            data.get("id"),
            data.get("output", ""),
            note=data.get("note"),
            faithful=data.get("faithful"),
        )
        if not r:
            raise ServiceError(404, "not found")
        return r
