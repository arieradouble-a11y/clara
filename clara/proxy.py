"""OpenAI-compatible accessibility proxy — Clara between a person and any LLM.

LLMs are rapidly becoming how people get information, and raw model output is a
wall of text many readers can't use. This module lets any OpenAI-compatible chat
client point at Clara instead of the vendor: the conversation is forwarded to
the configured upstream provider, and the answer passes through the Clara
pipeline before the person sees it — simplified to the chosen reading level and
checked by the deterministic faithfulness layer, so a simplification that drops
a number or a date is flagged, never silent.

    chat client → POST /v1/chat/completions
                → upstream provider answers (full conversation)
                → simplify(answer) → verify(answer, simplified)
                → OpenAI-format response (+ `clara` extension block)

Configuration (env), overridable per request:
    CLARA_PROVIDER        upstream provider (also the default simplifier)
    CLARA_PROXY_LEVEL     plain | easy_read | grade      (default plain)
    CLARA_PROXY_GRADE     target grade for level=grade   (default 5)
    CLARA_PROXY_LANG      language pack for verification (default en)
    CLARA_PROXY_ANNOTATE  append a plain-language warning when facts were
                          lost (default on; "0" to disable)
    CLARA_PROXY_DELIVERY  raw | sentence | block | complete  (default complete)

Per request: the model name picks the level (`clara-plain`, `clara-easy-read`,
`clara-grade-7`; any other name keeps the env default), and an optional `clara`
object in the request body overrides level/grade/lang/annotate — or carries a
full accessibility profile (`clara.profile`, see docs/accessibility-profile.md).
A standing profile file can be set once with CLARA_PROFILE=/path/to/profile.json.

`clara-document` is deliberately different: it does not rewrite at all. The
answer is passed through untouched and a navigable article — real headings, a
table of contents, stable anchors — rides along in `clara.document`. That shape
is the intervention with the strongest evidence behind it for screen-reader and
magnifier users, it costs one model call instead of two, and because no word
changes there is nothing that could be lost. `clara.rewritten` is false there,
so a client never mistakes a vacuous "faithful" for a check that passed.

`clara.delivery` (see clara/delivery.py) decides where a `stream: true` response
may be cut: whole blocks, whole sentences, or not until the end. It buys shape,
not speed — the pipeline must hold the whole answer before it can verify it, so
nothing here reaches the reader sooner. That is also why `raw` degrades to a
single frame instead of pretending to stream text it already has.

Honest costs: two model calls per turn (answer + simplify), one for
`clara-document` — the faithfulness check itself is deterministic and free. True
token streaming is impossible (the pipeline needs the whole answer), so
`stream: true` is emulated. The proxy ignores incoming Authorization and uses
its own upstream keys; add your own auth in front before exposing it publicly.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import time
from collections.abc import Iterator
from dataclasses import dataclass

from .delivery import COMPLETE, DEFAULT_POLICY, POLICIES, RAW, plan
from .docview import to_document
from .i18n import ui_string
from .llm import get_provider
from .llm.base import LLMProvider
from .profile import load_env_profile, proxy_options, reading_notes, render_instructions, validate_profile
from .serialize import faithfulness_dict
from .simplify import simplify
from .verify import FaithfulnessReport, verify

_MODEL_GRADE = re.compile(r"^clara-grade-(\d{1,2})$")

# Appended when verification finds lost facts. It must itself be plain language,
# in the reader's language — a warning the reader can't read is no warning.
_FACTS_WARNING = {
    "en": "⚠ Check this answer. Some facts (numbers or dates) may be missing from the simple version.",
    "ru": "⚠ Проверьте этот ответ. В простой версии могли потеряться факты (числа или даты).",
    "es": "⚠ Revisa esta respuesta. En la versión simple pueden faltar datos (números o fechas).",
    "de": "⚠ Prüfen Sie diese Antwort. In der einfachen Fassung können Fakten (Zahlen oder Daten) fehlen.",
    "fr": "⚠ Vérifiez cette réponse. Des faits (nombres ou dates) peuvent manquer dans la version simple.",
}


def parse_model(model: str) -> tuple[str | None, int | None]:
    """(level, grade) encoded in a requested model name, or (None, None).

    `clara-plain` / `clara-easy-read` / `clara-grade-7` select the level, so any
    chat client with a model picker can switch reading levels with no custom UI.
    `clara-document` is the odd one out: it rewrites nothing at all.
    """
    m = (model or "").strip().lower()
    if m in ("clara-document", "clara-doc"):
        # Not a reading level: shape only, no rewrite. See proxy_chat.
        return "document", None
    if m == "clara-plain":
        return "plain", None
    if m in ("clara-easy-read", "clara-easyread"):
        return "easy_read", None
    g = _MODEL_GRADE.match(m)
    if g:
        return "grade", int(g.group(1))
    return None, None


@dataclass
class ProxyResult:
    content: str                    # what the person sees (simplified, maybe + warning)
    original: str                   # the upstream answer, unmodified
    level: str
    grade: int | None
    lang: str
    faithfulness: FaithfulnessReport
    profile_applied: bool = False   # an accessibility profile shaped this answer
    rewritten: bool = True          # False for clara-document: nothing was rewritten
    document: dict | None = None    # {html, outline, blocks} for the document view
    delivery: str = DEFAULT_POLICY  # how the answer may be revealed (clara/delivery.py)


def _inject_system(messages: list[dict], text: str) -> list[dict]:
    """Add profile instructions as a system message — after the client's own
    system setup (its task still stands) but before the conversation."""
    i = 0
    while i < len(messages) and messages[i].get("role") == "system":
        i += 1
    return [*messages[:i], {"role": "system", "content": text}, *messages[i:]]


def proxy_chat(
    messages: list[dict],
    *,
    model: str = "",
    provider: LLMProvider | None = None,
    simplifier: LLMProvider | None = None,
    options: dict | None = None,
    max_tokens: int = 2000,
    temperature: float = 0.2,
) -> ProxyResult:
    """Answer a conversation upstream, then simplify + verify the answer.

    Resolution order for level/grade/lang/annotate: explicit flat `options`
    (the request's `clara` object) > the model name > an inline `clara.profile`
    > the CLARA_PROFILE env profile > CLARA_PROXY_* env > defaults. The model
    name outranks the profile because picking a model is the user's *active*
    choice in the client; the profile is their standing preference.
    """
    options = dict(options or {})
    inline = options.pop("profile", None)
    if inline is not None:
        errors = validate_profile(inline)
        if errors:
            raise ValueError("Invalid accessibility profile: " + "; ".join(errors))
        profile = inline
    else:
        profile = load_env_profile()
    prof = proxy_options(profile) if profile else {}

    m_level, m_grade = parse_model(model)
    level = options.get("level") or m_level or prof.get("level") or os.environ.get("CLARA_PROXY_LEVEL", "plain")
    grade = int(options.get("grade") or m_grade or prof.get("grade") or os.environ.get("CLARA_PROXY_GRADE", "5"))
    lang = options.get("lang") or prof.get("lang") or os.environ.get("CLARA_PROXY_LANG", "en")
    annotate = options.get("annotate")
    if annotate is None:
        annotate = prof.get("annotate")
    if annotate is None:
        annotate = os.environ.get("CLARA_PROXY_ANNOTATE", "1").strip().lower() not in ("0", "false", "off", "no")
    delivery = (options.get("delivery") or prof.get("delivery")
                or os.environ.get("CLARA_PROXY_DELIVERY") or DEFAULT_POLICY)
    if delivery not in POLICIES:
        raise ValueError(f"unknown delivery policy: {delivery!r} (expected one of {POLICIES})")

    provider = provider or get_provider()
    simplifier = simplifier or provider

    extra = ""
    if profile:
        # Split of duties: language + formatting wishes go to the upstream model
        # (the answer's shape); reading-detail constraints go into the verified
        # simplify pass (the text the person actually reads). Reading *level*
        # is already enforced by the pipeline, so it is not injected upstream.
        instructions = render_instructions(profile, include_reading=False)
        if instructions:
            messages = _inject_system(messages, instructions)
        extra = reading_notes(profile)

    answer = provider.chat(messages, max_tokens=max_tokens, temperature=temperature)

    if level == "document":
        # Shape, don't rewrite. The content stays byte-for-byte the model's own
        # answer — still valid markdown for any client — and the navigable
        # article rides along in the extension block for clients that can use it.
        # This is the one mode where nothing *can* be lost, because nothing is
        # changed; `rewritten: False` says so, rather than letting a vacuous
        # "verified" pass be mistaken for a real check.
        doc = to_document(answer,
                          toc_label=ui_string("toc_label", lang, "Contents"),
                          code_label=ui_string("code_label", lang, "Code"))
        return ProxyResult(
            content=answer, original=answer, level=level, grade=None, lang=lang,
            faithfulness=verify(answer, answer, lang),
            profile_applied=profile is not None, rewritten=False,
            document={"html": doc["html"], "outline": doc["outline"]},
            delivery=delivery,
        )

    simplified = simplify(answer, level=level, provider=simplifier, grade=grade, lang=lang, extra=extra)
    fr = verify(answer, simplified, lang)

    content = simplified
    if annotate and not fr.ok:
        content = f"{content}\n\n{_FACTS_WARNING.get(lang, _FACTS_WARNING['en'])}"
    return ProxyResult(
        content=content,
        original=answer,
        level=level,
        grade=grade if level == "grade" else None,
        lang=lang,
        faithfulness=fr,
        profile_applied=profile is not None,
        delivery=delivery,
    )


def _display_model(res: ProxyResult, model: str) -> str:
    return model or "clara-" + res.level.replace("_", "-")


def completion_response(res: ProxyResult, model: str = "") -> dict:
    """An OpenAI chat-completion response, plus a `clara` extension block.

    Standard clients ignore unknown fields; capable clients can render the
    faithfulness report or offer "show the original answer"."""
    return {
        "id": f"chatcmpl-clara-{secrets.token_hex(12)}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": _display_model(res, model),
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": res.content},
            "finish_reason": "stop",
        }],
        # The provider layer doesn't surface token counts; zeros are honest placeholders.
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        "clara": {
            "level": res.level,
            "grade": res.grade,
            "lang": res.lang,
            "profile_applied": res.profile_applied,
            "faithful": res.faithfulness.ok,
            "faithfulness": faithfulness_dict(res.faithfulness),
            "original_content": res.original,
            # False means no rewrite happened, so `faithful` is trivially true
            # and says nothing. Clients must not render it as a check that passed.
            "rewritten": res.rewritten,
            "delivery": res.delivery,
            **({"document": res.document} if res.document else {}),
        },
    }


def stream_events(res: ProxyResult, model: str = "") -> Iterator[str]:
    """Emulated SSE stream for `stream: true` clients.

    True token streaming is impossible here — the pipeline must see the whole
    answer before it can simplify and verify — so the finished text is sent in
    standard chunk frames instead, ending with [DONE]."""
    base = {
        "id": f"chatcmpl-clara-{secrets.token_hex(12)}",
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": _display_model(res, model),
    }

    def frame(delta: dict, finish: str | None = None) -> str:
        payload = {**base, "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
        return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"

    yield frame({"role": "assistant", "content": ""})
    for unit in _stream_units(res):
        yield frame({"content": unit})
    yield frame({}, "stop")
    yield "data: [DONE]\n\n"


def _stream_units(res: ProxyResult) -> list[str]:
    """The answer split where the delivery policy says a cut is safe.

    Note what this is NOT: latency. The pipeline has to hold the whole answer
    before it can simplify and verify it, so no policy here reaches the reader
    sooner. What a policy still buys is the *shape* of the updates — a client
    rendering each frame into a live region announces whole blocks or whole
    sentences instead of one wall of text, and never a half-sentence.

    `raw` has nothing left to mirror: there is no token arrival to imitate once
    the answer is already in hand. It honestly degrades to a single frame —
    slicing the text into fixed-size pieces would be streaming theatre.
    """
    if not res.content or res.delivery in (COMPLETE, RAW):
        return [res.content]
    return plan(res.content, res.delivery, arrival=len(res.content))


def models_response() -> dict:
    """The model list clients fetch to populate their picker — one entry per
    reading level (grade shown at its WCAG-ish default; any clara-grade-N works),
    plus `clara-document`, which reshapes without rewriting."""
    return {
        "object": "list",
        "data": [
            {"id": mid, "object": "model", "created": 1700000000, "owned_by": "clara"}
            for mid in ("clara-plain", "clara-easy-read", "clara-grade-5", "clara-document")
        ],
    }
