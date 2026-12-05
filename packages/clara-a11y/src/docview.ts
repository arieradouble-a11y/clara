/**
 * Document view — read an AI answer as a static, navigable document instead of
 * scrolling a chat transcript.
 *
 * Byte-for-byte faithful TypeScript port of `clara/docview.py` with zero
 * runtime dependencies. Changes no words: produces real headings, a table of
 * contents with stable anchors, focusable heading targets (`tabindex="-1"`),
 * labelled keyboard-scrollable code blocks, XSS-safe links, and print styles.
 */

export type BlockType = "heading" | "paragraph" | "list_item" | "quote" | "code";

export interface Block {
  type: BlockType;
  text: string;
  level: number;
  ordered: boolean;
  info: string;
}

export interface OutlineItem {
  level: number;
  text: string;
  id: string;
}

export interface DocumentOptions {
  title?: string | null;
  toc?: boolean;
  tocLabel?: string;
  codeLabel?: string;
}

export interface DocumentViewResult {
  html: string;
  outline: OutlineItem[];
  blocks: Block[];
}

const ATX = /^(#{1,6})\s+(.*?)\s*#*\s*$/;
const FENCE = /^\s{0,3}(`{3,}|~{3,})\s*(\S*)\s*$/;
const UL = /^\s{0,3}[-*+]\s+(.*)$/;
const OL = /^\s{0,3}(\d{1,9})[.)]\s+(.*)$/;
const QUOTE_LINE = /^\s{0,3}>\s?(.*)$/;
const HR = /^\s{0,3}([-*_])(\s*\1){2,}\s*$/;

export function parseMarkdown(text: string): Block[] {
  const blocks: Block[] = [];
  let para: string[] = [];
  let quote: string[] = [];

  const flushPara = () => {
    if (para.length) {
      blocks.push({
        type: "paragraph",
        text: para.map((p) => p.trim()).join(" ").trim(),
        level: 0,
        ordered: false,
        info: "",
      });
      para = [];
    }
  };

  const flushQuote = () => {
    if (quote.length) {
      blocks.push({
        type: "quote",
        text: quote.map((q) => q.trim()).join(" ").trim(),
        level: 0,
        ordered: false,
        info: "",
      });
      quote = [];
    }
  };

  const flush = () => {
    flushPara();
    flushQuote();
  };

  const lines = (text || "").replace(/\r\n/g, "\n").replace(/\r/g, "\n").split("\n");
  let i = 0;
  while (i < lines.length) {
    const line = lines[i] ?? "";

    const fence = FENCE.exec(line);
    if (fence) {
      flush();
      const marker = fence[1]?.[0] ?? "`";
      const info = fence[2] ?? "";
      const body: string[] = [];
      i += 1;
      while (i < lines.length) {
        const cur = lines[i] ?? "";
        const close = FENCE.exec(cur);
        if (close && (close[1]?.[0] ?? "") === marker) {
          i += 1;
          break;
        }
        body.push(cur);
        i += 1;
      }
      blocks.push({
        type: "code",
        text: body.join("\n").replace(/\n+$/, ""),
        level: 0,
        ordered: false,
        info,
      });
      continue;
    }

    if (!line.trim()) {
      flush();
      i += 1;
      continue;
    }

    if (HR.test(line)) {
      flush();
      i += 1;
      continue;
    }

    const heading = ATX.exec(line);
    if (heading) {
      flush();
      blocks.push({
        type: "heading",
        text: (heading[2] ?? "").trim(),
        level: (heading[1] ?? "#").length,
        ordered: false,
        info: "",
      });
      i += 1;
      continue;
    }

    const q = QUOTE_LINE.exec(line);
    if (q) {
      flushPara();
      quote.push(q[1] ?? "");
      i += 1;
      continue;
    }
    flushQuote();

    const ul = UL.exec(line);
    if (ul) {
      flushPara();
      blocks.push({
        type: "list_item",
        text: (ul[1] ?? "").trim(),
        level: 0,
        ordered: false,
        info: "",
      });
      i += 1;
      continue;
    }

    const ol = OL.exec(line);
    if (ol) {
      flushPara();
      blocks.push({
        type: "list_item",
        text: (ol[2] ?? "").trim(),
        level: 0,
        ordered: true,
        info: "",
      });
      i += 1;
      continue;
    }

    para.push(line);
    i += 1;
  }

  flush();
  return blocks.filter((b) => b.type === "code" || b.text.trim().length > 0);
}

// --- escaping & safe inline markup -------------------------------------------

function escapeHtml(s: string): string {
  return (s || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#x27;");
}

function unescapeHtmlEntities(s: string): string {
  return (s || "")
    .replace(/&#x([0-9a-fA-F]+);?/g, (_, hex: string) => {
      const cp = Number.parseInt(hex, 16);
      return Number.isFinite(cp) && cp <= 0x10ffff ? String.fromCodePoint(cp) : "";
    })
    .replace(/&#(\d+);?/g, (_, dec: string) => {
      const cp = Number.parseInt(dec, 10);
      return Number.isFinite(cp) && cp <= 0x10ffff ? String.fromCodePoint(cp) : "";
    })
    .replace(/&quot;/gi, '"')
    .replace(/&apos;/gi, "'")
    .replace(/&lt;/gi, "<")
    .replace(/&gt;/gi, ">")
    .replace(/&amp;/gi, "&");
}

const HAS_SCHEME = /^[a-zA-Z][a-zA-Z0-9+.-]*:/;
const ALLOWED_SCHEME = /^(?:https?|mailto|tel):/i;

export function isSafeUrl(href: string): boolean {
  const norm = unescapeHtmlEntities(href || "").replace(/[\x00-\x20\x7f]/g, "");
  if (!norm) return false;
  if (HAS_SCHEME.test(norm)) {
    return ALLOWED_SCHEME.test(norm);
  }
  return true;
}

const CODE_SPAN = /`([^`]+)`/g;
const IMAGE = /!\[([^\]]*)\]\(([^)\s]+)\)/g;
const LINK = /\[([^\]]+)\]\(([^)\s]+)\)/g;
const BOLD = /(\*\*|__)(?=\S)([\s\S]+?)(?<=\S)\1/g;
const ITALIC = /(?<![*\w])\*(?=\S)([^*]+?)(?<=\S)\*(?![*\w])/g;
const SENTINEL = /\x00(\d+)\x00/g;

function renderInline(text: string): string {
  let out = escapeHtml(text || "");
  const spans: string[] = [];
  const plain: string[] = [];

  const stash = (markup: string, textOnly: string): string => {
    spans.push(markup);
    plain.push(textOnly);
    return `\x00${spans.length - 1}\x00`;
  };

  const flatten = (s: string): string =>
    s.replace(SENTINEL, (_, idx: string) => plain[Number(idx)] ?? "");

  out = out.replace(CODE_SPAN, (_, code: string) => stash(`<code>${code}</code>`, code));

  out = out.replace(IMAGE, (full: string, rawAlt: string, rawSrc: string) => {
    const alt = flatten(rawAlt);
    const src = unescapeHtmlEntities(rawSrc);
    if (!isSafeUrl(src)) {
      return alt || full;
    }
    return stash(`<img src="${escapeHtml(src)}" alt="${alt}">`, alt);
  });

  out = out.replace(LINK, (full: string, label: string, rawHref: string) => {
    const href = unescapeHtmlEntities(rawHref);
    if (!isSafeUrl(href)) {
      return full;
    }
    return `<a href="${escapeHtml(href)}">${label}</a>`;
  });

  out = out.replace(BOLD, (_, _delim: string, inner: string) => `<strong>${inner}</strong>`);
  out = out.replace(ITALIC, (_, inner: string) => `<em>${inner}</em>`);
  return out.replace(SENTINEL, (_, idx: string) => spans[Number(idx)] ?? "");
}

// --- outline & rendering -----------------------------------------------------

const ALNUM_CHAR = /[\p{L}\p{N}]/u;

function slug(text: string, used: Set<string>): string {
  let buf = "";
  for (const ch of text.toLowerCase()) {
    buf += ALNUM_CHAR.test(ch) ? ch : " ";
  }
  const base = buf.trim().split(/\s+/).filter(Boolean).join("-") || "section";
  let candidate = base;
  let n = 2;
  while (used.has(candidate)) {
    candidate = `${base}-${n}`;
    n += 1;
  }
  used.add(candidate);
  return candidate;
}

export function outline(blocks: Block[]): OutlineItem[] {
  const used = new Set<string>();
  return blocks
    .filter((b) => b.type === "heading" && b.text.trim().length > 0)
    .map((b) => ({
      level: b.level || 1,
      text: b.text,
      id: slug(b.text, used),
    }));
}

export function articleHtml(blocks: Block[], options: DocumentOptions = {}): string {
  const { title = null, toc = true, tocLabel = "Contents", codeLabel = "Code" } = options;
  const heads = outline(blocks);
  const headingBlocks = blocks.filter((b) => b.type === "heading" && b.text.trim().length > 0);
  const ids = new Map<Block, string>();
  headingBlocks.forEach((b, idx) => {
    const h = heads[idx];
    if (h) ids.set(b, h.id);
  });

  const parts: string[] = ['<article class="clara-doc">'];
  if (title) {
    parts.push(`<h1>${renderInline(title)}</h1>`);
  }
  if (toc && heads.length >= 2) {
    parts.push(`<nav class="clara-toc" aria-label="${escapeHtml(tocLabel)}">`);
    parts.push(`<h2>${escapeHtml(tocLabel)}</h2>`);
    parts.push("<ol>");
    for (const h of heads) {
      parts.push(`<li data-level="${h.level}"><a href="#${h.id}">${renderInline(h.text)}</a></li>`);
    }
    parts.push("</ol>");
    parts.push("</nav>");
  }

  let listOpen: "ol" | "ul" | null = null;
  const closeList = () => {
    if (listOpen) {
      parts.push(`</${listOpen}>`);
      listOpen = null;
    }
  };

  for (const b of blocks) {
    if (b.type === "list_item") {
      const want: "ol" | "ul" = b.ordered ? "ol" : "ul";
      if (listOpen !== want) {
        closeList();
        parts.push(`<${want}>`);
        listOpen = want;
      }
      parts.push(`<li>${renderInline(b.text)}</li>`);
      continue;
    }
    closeList();
    if (b.type === "heading") {
      const tag = `h${Math.min(6, (b.level || 1) + 1)}`;
      parts.push(`<${tag} id="${ids.get(b) ?? ""}" tabindex="-1">${renderInline(b.text)}</${tag}>`);
    } else if (b.type === "code") {
      const label = b.info ? `${codeLabel} (${b.info})` : codeLabel;
      const cls = b.info ? ` class="language-${escapeHtml(b.info)}"` : "";
      parts.push(
        `<figure class="clara-code"><figcaption>${escapeHtml(label)}</figcaption>` +
          `<pre tabindex="0"><code${cls}>${escapeHtml(b.text)}</code></pre></figure>`,
      );
    } else if (b.type === "quote") {
      parts.push(`<blockquote><p>${renderInline(b.text)}</p></blockquote>`);
    } else {
      parts.push(`<p>${renderInline(b.text)}</p>`);
    }
  }
  closeList();
  parts.push("</article>");
  return parts.join("\n");
}

export function toDocument(text: string, options: DocumentOptions = {}): DocumentViewResult {
  const blocks = parseMarkdown(text);
  return {
    html: articleHtml(blocks, options),
    outline: outline(blocks),
    blocks,
  };
}

/** Accessible default stylesheet for `.clara-doc` (light/dark + print). */
export const DOCUMENT_CSS = [
  ":root{--clara-fg:#1a1a1a;--clara-bg:#fff;--clara-muted:#555;--clara-line:#ddd;--clara-code-bg:#f4f5f7}",
  "@media(prefers-color-scheme:dark){:root{--clara-fg:#ededed;--clara-bg:#161616;--clara-muted:#aaa;--clara-line:#333;--clara-code-bg:#1f1f1f}}",
  ".clara-doc{color:var(--clara-fg);background:var(--clara-bg);font:1.125rem/1.6 system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;max-width:42em}",
  ".clara-doc h1{font-size:1.6rem;line-height:1.25;margin:0 0 1.25rem}",
  ".clara-doc h2{font-size:1.35rem;line-height:1.3;margin:1.75rem 0 .75rem}",
  ".clara-doc h3{font-size:1.15rem;line-height:1.3;margin:1.5rem 0 .5rem}",
  ".clara-doc h4,.clara-doc h5,.clara-doc h6{font-size:1.05rem;line-height:1.3;margin:1.25rem 0 .5rem}",
  ".clara-doc p,.clara-doc ul,.clara-doc ol{margin:0 0 1rem}",
  ".clara-doc blockquote{margin:0 0 1rem;padding:.25rem 0 .25rem 1rem;border-left:4px solid var(--clara-line)}",
  ".clara-toc{border:1px solid var(--clara-line);border-radius:12px;padding:1rem 1.25rem;margin:0 0 1.5rem}",
  ".clara-toc h2{font-size:1.1rem;margin:0 0 .5rem}",
  ".clara-toc ol{margin:0;padding-left:1.5rem}",
  ".clara-toc li[data-level='3']{margin-left:1rem}",
  ".clara-toc li[data-level='4'],.clara-toc li[data-level='5'],.clara-toc li[data-level='6']{margin-left:2rem}",
  ".clara-doc :target,.clara-doc [tabindex='-1']:focus{scroll-margin-top:1rem;outline:3px solid currentColor;outline-offset:6px;border-radius:4px}",
  ".clara-code{margin:0 0 1.25rem}",
  ".clara-code figcaption{font-size:.85rem;color:var(--clara-muted);margin:0 0 .35rem}",
  ".clara-code pre{margin:0;padding:.75rem 1rem;overflow-x:auto;background:var(--clara-code-bg);border:1px solid var(--clara-line);border-radius:10px}",
  ".clara-code pre:focus-visible{outline:3px solid currentColor;outline-offset:2px}",
  "@media print{.clara-doc{background:#fff;color:#000;font-size:12pt;max-width:none}.clara-doc h1,.clara-doc h2,.clara-doc h3{break-after:avoid}.clara-toc,.clara-code pre{break-inside:avoid}.clara-code pre{white-space:pre-wrap;overflow-wrap:break-word;background:none;border:1px solid #999}.clara-doc a[href^='http']::after{content:' (' attr(href) ')';font-size:.85em;word-break:break-all}.clara-toc a::after{content:none}}",
].join("");
