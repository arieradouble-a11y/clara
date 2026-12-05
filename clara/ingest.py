"""Ingestion — the front door. Turn a real document (plain text, HTML, a URL, a
PDF, or a DOCX) into clean text with paragraph structure preserved, ready for the
simplify / easyread pipeline.

Parsers are optional dependencies (`[ingest]` extra) and degrade honestly:
- HTML has a pure-stdlib fallback, so it always works; trafilatura is used for
  cleaner main-content extraction when installed.
- URL fetching uses stdlib urllib (no new dependency).
- PDF (pypdf) and DOCX (python-docx) raise a clear message if the library is
  absent, rather than a broken result.
"""
from __future__ import annotations

import io
import ipaddress
import re
import socket
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .structure import HEADING, LIST_ITEM, PARAGRAPH, Block, blocks_to_text

MAX_INGEST_BYTES = 10 * 1024 * 1024  # 10 MB cap for URL downloads and uploaded files


def _is_public_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return _is_public_ip(ip.ipv4_mapped)
    return ip.is_global


def validate_url(url: str) -> str:
    """Validate that a URL uses http(s) and resolves only to public IP addresses.

    Blocks file:// local reads, embedded credentials, and SSRF targets
    (loopback, private RFC1918/ULA ranges, link-local / cloud metadata).
    """
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"Unsupported URL scheme '{parsed.scheme or 'none'}': only http and https are allowed.")
    if not parsed.hostname:
        raise ValueError("URL must include a hostname.")
    if parsed.username or parsed.password:
        raise ValueError("URL must not contain embedded credentials.")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM)
    except OSError as e:
        raise ValueError(f"Could not resolve host '{parsed.hostname}': {e}") from e
    if not infos:
        raise ValueError(f"Could not resolve host '{parsed.hostname}'.")
    for _family, _type, _proto, _canon, sockaddr in infos:
        ip = ipaddress.ip_address(sockaddr[0])
        if not _is_public_ip(ip):
            raise ValueError(f"URL resolves to a non-public address ({ip}), which is blocked.")
    return parsed.geturl()


class _SafeRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_url_bytes(
    url: str,
    *,
    timeout: float = 20.0,
    max_bytes: int = MAX_INGEST_BYTES,
    user_agent: str = "clara-ingest/0.1",
) -> tuple[bytes, str, str]:
    """Fetch a public http(s) URL with SSRF validation on every hop and a hard size cap.

    Returns (raw_bytes, charset, content_type).
    """
    safe_url = validate_url(url)
    opener = build_opener(_SafeRedirectHandler)
    req = Request(safe_url, headers={"User-Agent": user_agent})  # ASCII-only header
    with opener.open(req, timeout=timeout) as r:
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = r.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(f"Response exceeds {max_bytes} bytes.")
            chunks.append(chunk)
        charset = r.headers.get_content_charset() or "utf-8"
        ctype = r.headers.get_content_type() or "application/octet-stream"
    return b"".join(chunks), charset, ctype


@dataclass
class IngestResult:
    text: str
    title: str | None = None
    kind: str = "text"
    ocr_applied: bool = False        # True when text came from OCR (a scanned PDF)
    blocks: list[Block] = field(default_factory=list)  # headings/lists/paragraphs


def _clean(text: str) -> str:
    """Normalize line endings, trim each line, collapse blank runs to a single
    blank so paragraphs survive but visual noise doesn't."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    out: list[str] = []
    blank = 0
    for line in text.split("\n"):
        line = line.strip()
        if line:
            out.append(line)
            blank = 0
        else:
            blank += 1
            if blank == 1:
                out.append("")
    return "\n".join(out).strip()


def from_text(text: str) -> IngestResult:
    return IngestResult(text=_clean(text), kind="text")


# --- HTML ---------------------------------------------------------------------

class _Stripper(HTMLParser):
    _SKIP = {"script", "style", "nav", "header", "footer", "aside", "noscript", "form", "svg"}
    _BLOCK = {"p", "br", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article"}

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.title: str | None = None
        self._skip = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag in self._BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self._SKIP and self._skip:
            self._skip -= 1
        elif tag == "title":
            self._in_title = False
        elif tag in self._BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._in_title:
            t = data.strip()
            if t and not self.title:
                self.title = t
            return
        if self._skip == 0:
            self.parts.append(data)


class _BlockParser(HTMLParser):
    """Extract structured blocks (headings, list items, paragraphs) from HTML.

    Complements _Stripper (which yields flat text): this keeps the scaffolding —
    which heading, which list — so it survives into the simplified output.
    """
    _SKIP = _Stripper._SKIP | {"title"}  # <title> text belongs to the doc title, not the body
    _HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
    _PARA_BOUNDARY = {"p", "div", "section", "article", "tr", "br", "blockquote"}

    def __init__(self):
        super().__init__()
        self.blocks: list[Block] = []
        self._skip = 0
        self._buf: list[str] = []
        self._mode = PARAGRAPH
        self._level = 0
        self._lists: list[bool] = []   # stack of ordered? for nested ol/ul

    def _flush(self):
        text = re.sub(r"\s+", " ", "".join(self._buf)).strip()
        if text:
            ordered = self._lists[-1] if (self._mode == LIST_ITEM and self._lists) else False
            self.blocks.append(Block(type=self._mode, text=text, level=self._level, ordered=ordered))
        self._buf = []
        self._mode = PARAGRAPH
        self._level = 0

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self._skip += 1
        elif tag in self._HEADINGS:
            self._flush()
            self._mode = HEADING
            self._level = int(tag[1])
        elif tag == "li":
            self._flush()
            self._mode = LIST_ITEM
        elif tag in ("ol", "ul"):
            self._lists.append(tag == "ol")
        elif tag in self._PARA_BOUNDARY and self._mode == PARAGRAPH:
            self._flush()

    def handle_endtag(self, tag):
        if tag in self._SKIP and self._skip:
            self._skip -= 1
        elif tag in self._HEADINGS or tag == "li":
            self._flush()
        elif tag in ("ol", "ul"):
            if self._lists:
                self._lists.pop()
        elif tag in self._PARA_BOUNDARY and self._mode == PARAGRAPH:
            self._flush()

    def handle_data(self, data):
        if self._skip == 0:
            self._buf.append(data)

    def close(self):
        super().close()
        self._flush()


def _html_blocks(html: str) -> list[Block]:
    p = _BlockParser()
    p.feed(html)
    p.close()
    return p.blocks


def _html_title(html: str) -> str | None:
    m = re.search(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
    return m.group(1).strip() if m else None


def _strip_html(html: str) -> tuple[str, str | None]:
    """Dependency-free extraction: drop boilerplate tags, keep block structure."""
    p = _Stripper()
    p.feed(html)
    return _clean("".join(p.parts)), p.title


def from_html(html: str, title: str | None = None) -> IngestResult:
    blocks = _html_blocks(html)  # structure, kept regardless of the text extractor
    # Prefer trafilatura for clean main-content extraction; fall back to stdlib.
    try:
        import trafilatura
        extracted = trafilatura.extract(html, include_comments=False, include_tables=True)
        if extracted:
            return IngestResult(text=_clean(extracted), title=title or _html_title(html),
                                kind="html", blocks=blocks)
    except Exception:
        pass
    text, found_title = _strip_html(html)
    return IngestResult(text=text, title=title or found_title, kind="html", blocks=blocks)


def from_url(url: str, *, max_bytes: int = MAX_INGEST_BYTES) -> IngestResult:
    raw, charset, _ctype = fetch_url_bytes(url, max_bytes=max_bytes)
    res = from_html(raw.decode(charset, errors="replace"))
    res.kind = "url"
    return res


# --- PDF ----------------------------------------------------------------------

# Below this many extractable characters per page, a PDF is almost certainly a
# scan (an image with no text layer) rather than a born-digital document. Kept
# deliberately low so a normal sparse page (a cover, a form) doesn't trip OCR.
_OCR_MIN_CHARS_PER_PAGE = 12


def _needs_ocr(pages: list[str]) -> bool:
    """Heuristic: does this PDF look like a scan with no usable text layer?"""
    if not pages:
        return False
    total = sum(len(p.strip()) for p in pages)
    return total < _OCR_MIN_CHARS_PER_PAGE * len(pages)


def _ocr_pdf(data: bytes) -> str:
    """Add a text layer to a scanned PDF with OCR, then extract it.

    Uses ocrmypdf (which drives tesseract + ghostscript). This is the heavy path,
    so it lives behind the `[ocr]` extra and only runs when a PDF looks scanned.
    """
    try:
        import ocrmypdf
    except Exception as e:
        raise RuntimeError(
            'OCR needs the [ocr] extra: pip install "clara[ocr]" and install the '
            "tesseract binary (e.g. apt install tesseract-ocr, or the Windows build)."
        ) from e
    import os
    import tempfile

    from pypdf import PdfReader

    with tempfile.TemporaryDirectory() as d:
        inp = os.path.join(d, "in.pdf")
        out = os.path.join(d, "out.pdf")
        with open(inp, "wb") as f:
            f.write(data)
        # force_ocr: rasterize and OCR every page. Safe here because we only reach
        # this on a PDF we've judged to have effectively no text layer.
        ocrmypdf.ocr(inp, out, force_ocr=True, progress_bar=False, output_type="pdf")
        reader = PdfReader(out)
        return "\n\n".join((page.extract_text() or "") for page in reader.pages)


def from_pdf(source, *, ocr: str = "auto") -> IngestResult:
    """Extract text from a PDF, optionally OCR-ing a scanned one.

    ocr: "auto" (default) OCRs only when the PDF looks like a scan and the [ocr]
    extra is installed, degrading to the sparse text otherwise; "force" always
    OCRs and raises if the extra is missing; "off" never OCRs.
    """
    try:
        from pypdf import PdfReader
    except Exception as e:
        raise RuntimeError('PDF ingestion needs pypdf: pip install "clara[ingest]".') from e
    data = bytes(source) if isinstance(source, (bytes, bytearray)) else source.read()
    reader = PdfReader(io.BytesIO(data))
    pages = [(page.extract_text() or "") for page in reader.pages]
    title = None
    try:
        if reader.metadata and reader.metadata.title:
            title = reader.metadata.title
    except Exception:
        title = None

    text = _clean("\n\n".join(pages))
    applied = False
    if ocr != "off" and (ocr == "force" or _needs_ocr(pages)):
        try:
            ocr_text = _clean(_ocr_pdf(data))
        except RuntimeError:
            if ocr == "force":
                raise
            ocr_text = ""  # auto mode: [ocr] extra absent — keep what little we have
        if len(ocr_text) > len(text):
            text, applied = ocr_text, True
    return IngestResult(text=text, title=title, kind="pdf", ocr_applied=applied)


# --- DOCX ---------------------------------------------------------------------

def _docx_block(paragraph) -> Block | None:
    """Classify one DOCX paragraph into a Block from its style name."""
    text = paragraph.text.strip()
    if not text:
        return None
    name = (paragraph.style.name or "").lower() if paragraph.style else ""
    m = re.search(r"heading\s*(\d)", name)
    if name.startswith("title"):
        return Block(type=HEADING, text=text, level=1)
    if m:
        return Block(type=HEADING, text=text, level=int(m.group(1)))
    if "list number" in name or name.startswith("list number"):
        return Block(type=LIST_ITEM, text=text, ordered=True)
    if "list bullet" in name or name.startswith("list") or _docx_is_numbered(paragraph):
        return Block(type=LIST_ITEM, text=text, ordered="number" in name)
    return Block(type=PARAGRAPH, text=text)


def _docx_is_numbered(paragraph) -> bool:
    """A paragraph with explicit numbering (numPr) is a list item even when its
    style name is generic (Word applies numbering outside 'List *' styles too)."""
    try:
        ppr = paragraph._p.pPr
        return ppr is not None and ppr.numPr is not None
    except Exception:
        return False


def from_docx(source) -> IngestResult:
    try:
        import docx
    except Exception as e:
        raise RuntimeError('DOCX ingestion needs python-docx: pip install "clara[ingest]".') from e
    stream = io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else source
    document = docx.Document(stream)
    blocks = [b for b in (_docx_block(p) for p in document.paragraphs) if b is not None]
    title = next((b.text for b in blocks if b.type == HEADING), None)
    return IngestResult(text=_clean(blocks_to_text(blocks)), title=title, kind="docx", blocks=blocks)


# --- Dispatch -----------------------------------------------------------------

def ingest_bytes(filename: str, data: bytes, *, ocr: str = "auto") -> IngestResult:
    if len(data) > MAX_INGEST_BYTES:
        raise ValueError(f"File exceeds {MAX_INGEST_BYTES} bytes.")
    ext = Path(filename or "").suffix.lower()
    if ext == ".pdf":
        return from_pdf(bytes(data), ocr=ocr)
    if ext == ".docx":
        return from_docx(bytes(data))
    if ext in (".html", ".htm"):
        return from_html(bytes(data).decode("utf-8", "replace"))
    return from_text(bytes(data).decode("utf-8", "replace"))


def ingest_file(path, *, ocr: str = "auto") -> IngestResult:
    path = Path(path)
    ext = path.suffix.lower()
    if ext == ".pdf":
        return from_pdf(path.read_bytes(), ocr=ocr)
    if ext == ".docx":
        return from_docx(path.read_bytes())
    if ext in (".html", ".htm"):
        return from_html(path.read_text(encoding="utf-8", errors="replace"))
    return from_text(path.read_text(encoding="utf-8", errors="replace"))
