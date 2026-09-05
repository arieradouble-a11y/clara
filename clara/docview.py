"""Document view — read an AI answer as a document instead of a chat transcript.

The strongest comparative finding in the accessibility research base is not about
announcements: a chat interface measurably *degrades* blind users' comprehension
against a navigable document — around 40% fewer main topics recalled and roughly
double the error rate — while users subjectively prefer the chat. Satisfaction is
therefore a misleading success metric here, and the highest-value thing to build
is not a better rewriter but a better *shape*: a static article with real
headings, a table of contents, and stable anchors.

Who this helps, and why it is unusually cheap:

  * Blind and braille readers — navigable by heading (~72% of screen-reader users
    navigate by heading; 3.7% primarily by landmark), re-readable, and it does
    not mutate under the cursor.
  * Low-vision and magnifier users, who work at 8x-45x — a static document does
    not move out from under the lens, which is the documented catastrophic
    failure mode of streamed content.
  * Cognitive and intellectual disability — a persistent artifact you can return
    to, rather than a process that relies on memory.
  * People using switch, gaze or head-pointer input — one artifact instead of a
    hundred-turn scroll.

And critically: **it changes no words.** That sidesteps the Deaf community's
verbatim-text objection, the null result of the strongest Easy Read randomised
trial, and the paternalism critique of automatic simplification, all at once.
This module only ever re-shapes; simplification stays a separate, opt-in step.

The Markdown subset is deliberately small and dependency-free. It never drops
text: anything it does not recognise stays in the paragraph verbatim.
"""
from __future__ import annotations

import html as _html
import re

from .structure import CODE, HEADING, LIST_ITEM, PARAGRAPH, QUOTE, Block

_ATX = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})\s*(\S*)\s*$")
_UL = re.compile(r"^\s{0,3}[-*+]\s+(.*)$")
_OL = re.compile(r"^\s{0,3}(\d{1,9})[.)]\s+(.*)$")
_QUOTE_LINE = re.compile(r"^\s{0,3}>\s?(.*)$")
_HR = re.compile(r"^\s{0,3}([-*_])(\s*\1){2,}\s*$")


def parse_markdown(text: str) -> list[Block]:
    """A small CommonMark subset -> blocks. Loses no text.

    Handles ATX headings, fenced code, bullet and numbered lists, blockquotes and
    paragraphs. Anything else is kept as paragraph text exactly as written, so an
    unrecognised construct degrades to prose rather than disappearing.
    """
    blocks: list[Block] = []
    para: list[str] = []
    quote: list[str] = []

    def flush_para() -> None:
        if para:
            blocks.append(Block(PARAGRAPH, " ".join(p.strip() for p in para).strip()))
            para.clear()

    def flush_quote() -> None:
        if quote:
            blocks.append(Block(QUOTE, " ".join(q.strip() for q in quote).strip()))
            quote.clear()

    def flush() -> None:
        flush_para()
        flush_quote()

    lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]

        fence = _FENCE.match(line)
        if fence:
            flush()
            marker, info = fence.group(1)[0], fence.group(2)
            body: list[str] = []
            i += 1
            while i < len(lines):
                close = _FENCE.match(lines[i])
                if close and close.group(1)[0] == marker:
                    i += 1
                    break
                body.append(lines[i])
                i += 1
            # Code keeps its own whitespace; only trailing blank lines go.
            blocks.append(Block(CODE, "\n".join(body).rstrip("\n"), info=info))
            continue

        if not line.strip():
            flush()
            i += 1
            continue

        if _HR.match(line):
            flush()
            i += 1
            continue

        heading = _ATX.match(line)
        if heading:
            flush()
            blocks.append(Block(HEADING, heading.group(2).strip(), level=len(heading.group(1))))
            i += 1
            continue

        q = _QUOTE_LINE.match(line)
        if q:
            flush_para()
            quote.append(q.group(1))
            i += 1
            continue
        flush_quote()

        ul = _UL.match(line)
        if ul:
            flush_para()
            blocks.append(Block(LIST_ITEM, ul.group(1).strip(), ordered=False))
            i += 1
            continue

        ol = _OL.match(line)
        if ol:
            flush_para()
            blocks.append(Block(LIST_ITEM, ol.group(2).strip(), ordered=True))
            i += 1
            continue

        para.append(line)
        i += 1

    flush()
    return [b for b in blocks if b.type == CODE or b.text.strip()]


# --- inline markup ------------------------------------------------------------
# Escape first, then re-introduce a tiny set of tags. Converting **bold** to
# <strong> is not decoration: screen readers silently drop asterisks, backticks
# and brackets, so leaving raw markers in makes the text *less* intelligible.

_CODE_SPAN = re.compile(r"`([^`]+)`")
_IMAGE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)\)")
_LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
_BOLD = re.compile(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1", re.DOTALL)
_ITALIC = re.compile(r"(?<![*\w])\*(?=\S)([^*]+?)(?<=\S)\*(?![*\w])")
_SENTINEL = re.compile(r"\x00(\d+)\x00")

_HAS_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.\-]*:")
_ALLOWED_SCHEME = re.compile(r"^(?:https?|mailto|tel):", re.IGNORECASE)


def _safe_url(href: str) -> bool:
    """Relative paths and fragments are fine; an explicit scheme must be a known
    safe one. `javascript:` and `data:` are the reason this exists — and the URL
    is normalised first, since "java\\nscript&#58;alert(1)" is the same attack
    wearing a coat."""
    norm = re.sub(r"[\x00-\x20\x7f]", "", _html.unescape(href or ""))
    if not norm:
        return False
    if _HAS_SCHEME.match(norm):
        return bool(_ALLOWED_SCHEME.match(norm))
    return True


def _inline(text: str) -> str:
    out = _html.escape(text or "", quote=True)
    spans: list[str] = []   # rendered HTML, substituted back at the end
    plain: list[str] = []   # the same thing as bare text, for use inside attributes

    def stash(markup: str, text_only: str) -> str:
        spans.append(markup)
        plain.append(text_only)
        return f"\x00{len(spans) - 1}\x00"

    def flatten(s: str) -> str:
        return _SENTINEL.sub(lambda m: plain[int(m.group(1))], s)

    # Code spans first, so their contents are not re-parsed as emphasis.
    out = _CODE_SPAN.sub(lambda m: stash(f"<code>{m.group(1)}</code>", m.group(1)), out)

    def image(m: re.Match) -> str:
        alt, src = flatten(m.group(1)), _html.unescape(m.group(2))
        if not _safe_url(src):
            return flatten(m.group(1)) or m.group(0)
        # An empty alt in the source is the author's "decorative"; we do not
        # invent a description, and we never fall back to the filename.
        return stash(f'<img src="{_html.escape(src, quote=True)}" alt="{alt}">', alt)

    # Images before links: a badge is usually [![alt](img)](target), and the link
    # pattern alone would swallow the "![alt" and emit nonsense.
    out = _IMAGE.sub(image, out)

    def link(m: re.Match) -> str:
        href = _html.unescape(m.group(2))
        if not _safe_url(href):
            return m.group(0)          # unknown scheme stays literal text, not a link
        return f'<a href="{_html.escape(href, quote=True)}">{m.group(1)}</a>'

    out = _LINK.sub(link, out)
    out = _BOLD.sub(lambda m: f"<strong>{m.group(2)}</strong>", out)
    out = _ITALIC.sub(lambda m: f"<em>{m.group(1)}</em>", out)
    return _SENTINEL.sub(lambda m: spans[int(m.group(1))], out)


# --- outline ------------------------------------------------------------------

def _slug(text: str, used: set[str]) -> str:
    base = "-".join("".join(c if c.isalnum() else " " for c in text.lower()).split()) or "section"
    slug, n = base, 2
    while slug in used:
        slug, n = f"{base}-{n}", n + 1
    used.add(slug)
    return slug


def outline(blocks: list[Block]) -> list[dict]:
    """Headings with stable anchor ids, for a table of contents."""
    used: set[str] = set()
    return [
        {"level": b.level or 1, "text": b.text, "id": _slug(b.text, used)}
        for b in blocks
        if b.type == HEADING and b.text.strip()
    ]


# --- rendering ----------------------------------------------------------------

def article_html(blocks: list[Block], *, title: str | None = None, toc: bool = True,
                 toc_label: str = "Contents", code_label: str = "Code") -> str:
    """Blocks -> a navigable <article>. No live regions, nothing that mutates.

    Markdown heading level N becomes h(N+1): the document title owns the single
    <h1>, so the answer's own headings nest correctly underneath it and the
    outline a screen reader announces matches the one the author wrote.
    """
    heads = outline(blocks)
    heading_blocks = [b for b in blocks if b.type == HEADING and b.text.strip()]
    ids = {id(b): h["id"] for b, h in zip(heading_blocks, heads, strict=True)}

    parts: list[str] = ['<article class="clara-doc">']
    if title:
        parts.append(f"<h1>{_inline(title)}</h1>")
    # A table of contents for a single heading is noise, not navigation.
    if toc and len(heads) >= 2:
        parts.append(f'<nav class="clara-toc" aria-label="{_html.escape(toc_label, quote=True)}">')
        parts.append(f"<h2>{_html.escape(toc_label)}</h2>")
        parts.append("<ol>")
        for h in heads:
            parts.append(
                f'<li data-level="{h["level"]}"><a href="#{h["id"]}">{_inline(h["text"])}</a></li>'
            )
        parts.append("</ol>")
        parts.append("</nav>")

    list_open: str | None = None

    def close_list() -> None:
        nonlocal list_open
        if list_open:
            parts.append(f"</{list_open}>")
            list_open = None

    for b in blocks:
        if b.type == LIST_ITEM:
            want = "ol" if b.ordered else "ul"
            if list_open != want:
                close_list()
                parts.append(f"<{want}>")
                list_open = want
            parts.append(f"<li>{_inline(b.text)}</li>")
            continue
        close_list()
        if b.type == HEADING:
            tag = f"h{min(6, (b.level or 1) + 1)}"
            # tabindex="-1" is not decoration: in several browser/screen-reader
            # combinations following an in-page link moves the virtual cursor but
            # NOT keyboard focus, so the next Tab jumps back to the top of the
            # page. Making the target focusable is the standard fix.
            parts.append(
                f'<{tag} id="{ids.get(id(b), "")}" tabindex="-1">{_inline(b.text)}</{tag}>'
            )
        elif b.type == CODE:
            # A real <figure> with a caption: unlabelled code read aloud is a wall
            # of symbols with no way to know what it is or to skip past it. The
            # <pre> is focusable so a keyboard user can scroll it (SC 1.4.10 lets
            # code keep a scroll container, but it has to be reachable).
            # Translatable: a Russian screen reader hitting a hardcoded English
            # "Code" mispronounces it, and it is a label, not content.
            label = f"{code_label} ({b.info})" if b.info else code_label
            cls = f' class="language-{_html.escape(b.info, quote=True)}"' if b.info else ""
            parts.append(
                f'<figure class="clara-code"><figcaption>{_html.escape(label)}</figcaption>'
                f'<pre tabindex="0"><code{cls}>{_html.escape(b.text)}</code></pre></figure>'
            )
        elif b.type == QUOTE:
            parts.append(f"<blockquote><p>{_inline(b.text)}</p></blockquote>")
        else:
            parts.append(f"<p>{_inline(b.text)}</p>")
    close_list()
    parts.append("</article>")
    return "\n".join(parts)


def to_document(text: str, *, title: str | None = None, toc_label: str = "Contents",
                code_label: str = "Code") -> dict:
    """Markdown answer -> {html, outline, blocks}: the whole doc-view transform."""
    blocks = parse_markdown(text)
    return {
        "html": article_html(blocks, title=title, toc_label=toc_label, code_label=code_label),
        "outline": outline(blocks),
        "blocks": blocks,
    }
