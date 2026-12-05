"""Accessible document export — closing the loop from a hard document to one a
person can actually read.

Two outputs:
  - Semantic accessible HTML: pure Python, no dependencies, always available.
    Correct language attribute, a single <h1>, real paragraphs, and for Easy
    Read an ordered list of picture+text rows with alt text. Good contrast and
    generous spacing. Browsers produce a tagged PDF when you print this.
  - Tagged PDF (PDF/UA-1) via WeasyPrint (optional `[pdf]` extra). If WeasyPrint
    (or its system libraries) isn't available, it raises a clear message rather
    than a broken file — the HTML remains the reliable path.
"""
from __future__ import annotations

import html as _html
import re
from urllib.parse import urlparse

_CSS = (
    ":root{--fg:#1a1a1a;--bg:#fff;--muted:#555;--line:#ddd;--code-bg:#f4f5f7}"
    "@media(prefers-color-scheme:dark){:root{--fg:#ededed;--bg:#161616;--muted:#aaa;--line:#333;"
    "--code-bg:#1f1f1f}}"
    "*{box-sizing:border-box}"
    "body{margin:0;background:var(--bg);color:var(--fg);"
    "font:1.15rem/1.6 system-ui,-apple-system,'Segoe UI',Roboto,sans-serif}"
    "main{max-width:40em;margin:0 auto;padding:2rem 1.25rem 4rem}"
    "h1{font-size:1.6rem;line-height:1.25;margin:0 0 1.25rem}"
    "h2{font-size:1.35rem;line-height:1.3;margin:2rem 0 .75rem}"
    "h3{font-size:1.15rem;line-height:1.3;margin:1.5rem 0 .5rem}"
    "p{margin:0 0 1rem}"
    "ul,ol{margin:0 0 1rem;padding-left:1.5rem}"
    "li{margin:0 0 .5rem}"
    "ol.easyread{list-style:none;margin:0;padding:0}"
    "ol.easyread li{display:flex;gap:1rem;align-items:center;padding:.75rem;"
    "border:1px solid var(--line);border-radius:12px;margin:0 0 .75rem}"
    "ol.easyread img{width:84px;height:84px;object-fit:contain;flex:none;background:#fff;"
    "border:1px solid var(--line);border-radius:10px}"
    "ol.easyread .txt{font-size:1.35rem}"
    "footer{margin-top:2rem;color:var(--muted);font-size:.85rem;"
    "border-top:1px solid var(--line);padding-top:1rem}"
    # --- document view -------------------------------------------------------
    # Browser defaults make h4-h6 *smaller* than body text, which is exactly
    # backwards for a low-vision reader; a deep heading is still a heading.
    "h4,h5,h6{font-size:1.05rem;line-height:1.3;margin:1.25rem 0 .5rem}"
    "img{max-width:100%;height:auto}"
    "blockquote{margin:0 0 1rem;padding:.25rem 0 .25rem 1rem;border-left:4px solid var(--line)}"
    ".clara-toc{border:1px solid var(--line);border-radius:12px;"
    "padding:1rem 1.25rem;margin:0 0 2rem}"
    ".clara-toc h2{font-size:1.1rem;margin:0 0 .5rem}"
    ".clara-toc ol{margin:0;padding-left:1.5rem}"
    ".clara-toc li[data-level='3']{margin-left:1rem}"
    ".clara-toc li[data-level='4'],.clara-toc li[data-level='5'],"
    ".clara-toc li[data-level='6']{margin-left:2rem}"
    # Land the reader below the viewport edge, and make it visible where they
    # landed — a jump with no visible change is disorienting at high zoom.
    ".clara-doc :target{scroll-margin-top:1rem;outline:3px solid currentColor;"
    "outline-offset:6px;border-radius:4px}"
    ".clara-doc [tabindex='-1']:focus{outline:3px solid currentColor;outline-offset:6px}"
    ".clara-code{margin:0 0 1.25rem}"
    ".clara-code figcaption{font-size:.85rem;color:var(--muted);margin:0 0 .35rem}"
    # A 1px --line border alone is ~1.2:1 against the page; the tint is what
    # actually delimits the block, and the figcaption is what names it.
    ".clara-code pre{margin:0;padding:.75rem 1rem;overflow-x:auto;"
    "background:var(--code-bg);border:1px solid var(--line);border-radius:10px}"
    ".clara-code pre:focus-visible{outline:3px solid currentColor;outline-offset:2px}"
    "code{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:.95em}"
    # --- print ---------------------------------------------------------------
    # The point of a document is that it can leave the screen: printed, saved as
    # PDF, handed to someone, read on paper by a person who does not use a
    # computer at all.
    "@media print{"
    "body{background:#fff;color:#000;font-size:12pt}"
    "main{max-width:none;padding:0}"
    "h1,h2,h3,h4,h5,h6{break-after:avoid}"
    "p,li,blockquote{orphans:3;widows:3}"
    ".clara-toc{break-inside:avoid}"
    # A horizontal scrollbar does not exist on paper: wrap code instead of
    # silently cutting the right-hand side off every long line.
    ".clara-code pre{white-space:pre-wrap;overflow-wrap:break-word;break-inside:avoid;"
    "background:none;border:1px solid #999}"
    # A printed link whose destination is invisible is a dead end.
    "a[href^='http']::after{content:' (' attr(href) ')';font-size:.85em;"
    "word-break:break-all}"
    ".clara-toc a::after{content:none}"
    "}"
)


def _paragraphs_html(text: str) -> str:
    parts = [p.strip() for p in (text or "").replace("\r\n", "\n").split("\n") if p.strip()]
    return "\n".join(f"<p>{_html.escape(p)}</p>" for p in parts) or "<p></p>"


def _blocks_html(blocks: list) -> str:
    """Render structured blocks (dicts: type/text/level/ordered) to semantic HTML.

    Content headings map to <h2>/<h3> (the document title owns the single <h1>),
    and runs of consecutive list items collapse into one <ul> or <ol>.
    """
    out: list[str] = []
    list_open: str | None = None  # "ul" | "ol" while inside a list run

    def close_list():
        nonlocal list_open
        if list_open:
            out.append(f"</{list_open}>")
            list_open = None

    for b in blocks or []:
        btype = b.get("type", "paragraph")
        text = _html.escape((b.get("text") or "").strip())
        if not text:
            continue
        if btype == "list_item":
            want = "ol" if b.get("ordered") else "ul"
            if list_open != want:
                close_list()
                out.append(f"<{want}>")
                list_open = want
            out.append(f"<li>{text}</li>")
            continue
        close_list()
        if btype == "heading":
            tag = "h2" if int(b.get("level") or 2) <= 2 else "h3"
            out.append(f"<{tag}>{text}</{tag}>")
        else:
            out.append(f"<p>{text}</p>")
    close_list()
    return "\n".join(out) or "<p></p>"


_DATA_IMG_RE = re.compile(r"^data:image/(?:png|jpeg|jpg|gif|webp|svg\+xml);base64,[A-Za-z0-9+/=\s]+$", re.I)


def _safe_image_url(url: str) -> bool:
    """Allow only http(s) URLs or base64 image data URIs in exported <img> tags."""
    norm = re.sub(r"[\x00-\x20\x7f]", "", _html.unescape(url or ""))
    if not norm:
        return False
    low = norm.lower()
    if low.startswith(("http://", "https://")):
        return True
    return bool(_DATA_IMG_RE.match(norm))


def _easyread_html(lines: list | None, embed_images: bool = False) -> str:
    items = []
    for ln in lines or []:
        url = ln.get("image_url")
        if embed_images and ln.get("pictogram_id"):
            from .pictograms import get_symbol_provider  # lazy: keeps export import-light

            # Embed via the same symbol set the picture came from (PNG vs SVG).
            provider = get_symbol_provider(ln.get("symbol_source"))
            uri = provider.data_uri(ln["pictogram_id"])
            if uri:  # fall back to the URL if the image can't be fetched
                url = uri
        img = ""
        if url and _safe_image_url(url):
            alt = _html.escape(ln.get("keyword") or "", quote=True)
            img = f'<img src="{_html.escape(url, quote=True)}" alt="{alt}">'
        items.append(f'<li>{img}<span class="txt">{_html.escape(ln.get("text", ""))}</span></li>')
    return '<ol class="easyread">\n' + "\n".join(items) + "\n</ol>"


def document_html(
    *,
    title: str = "Plain-language document",
    lang: str = "en",
    kind: str = "text",
    text: str | None = None,
    lines: list | None = None,
    blocks: list | None = None,
    footer: str | None = None,
    embed_images: bool = False,
    toc: bool = True,
    toc_label: str = "Contents",
    code_label: str = "Code",
) -> str:
    if kind == "easyread":
        body = _easyread_html(lines, embed_images)
    elif kind == "structured":
        body = _blocks_html(blocks or [])
    elif kind == "document":
        from .docview import article_html, parse_markdown  # keeps export import-light
        from .structure import block_from_dict

        doc = [block_from_dict(b) for b in blocks] if blocks else parse_markdown(text or "")
        # title=None: the page's own <h1> below is the title, and a document has one.
        body = article_html(doc, title=None, toc=toc, toc_label=toc_label,
                            code_label=code_label)
    else:
        body = _paragraphs_html(text or "")
    foot = f"<footer>{_html.escape(footer)}</footer>\n" if footer else ""
    return (
        f'<!DOCTYPE html>\n<html lang="{_html.escape(lang)}">\n<head>\n'
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{_html.escape(title)}</title>\n<style>{_CSS}</style>\n</head>\n<body>\n"
        f"<main>\n<h1>{_html.escape(title)}</h1>\n{body}\n{foot}</main>\n</body>\n</html>\n"
    )


def _safe_pdf_url_fetcher(url: str, timeout: int = 10, ssl_context=None):
    """Block file:// and private-network SSRF during WeasyPrint PDF rendering."""
    scheme = urlparse(url or "").scheme.lower()
    if scheme == "data":
        from weasyprint import default_url_fetcher
        return default_url_fetcher(url, timeout=timeout, ssl_context=ssl_context)
    if scheme in ("http", "https"):
        from .ingest import fetch_url_bytes
        raw, _charset, mime = fetch_url_bytes(url, timeout=float(timeout))
        return {"string": raw, "mime_type": mime}
    raise ValueError(f"Disallowed URL scheme in PDF export: '{scheme or 'none'}'")


def document_pdf(html_doc: str, *, tagged: bool = True) -> bytes:
    """Render accessible HTML to a tagged PDF (PDF/UA-1) via WeasyPrint."""
    try:
        from weasyprint import HTML
    except Exception as e:  # not installed, or system libs (GTK/pango/cairo) missing
        raise RuntimeError(
            'PDF export needs WeasyPrint: pip install "clara[pdf]" '
            "(on Windows it also needs the GTK runtime). Or open the accessible HTML "
            "and print to PDF — browsers tag it from the semantic markup."
        ) from e
    doc = HTML(string=html_doc, url_fetcher=_safe_pdf_url_fetcher)
    try:
        return doc.write_pdf(pdf_variant="pdf/ua-1" if tagged else None)
    except TypeError:
        return doc.write_pdf()  # older WeasyPrint without pdf_variant
