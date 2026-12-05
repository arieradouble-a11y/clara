// Clara accessibility overlay — service worker.
//
// The overlay approach: LLM web UIs (ChatGPT, Claude, Gemini) don't let you
// change their backend, so Clara sits on top instead — select any text on any
// page, right-click, "Simplify with Clara". The selection goes to your Clara
// server (/simplify), and the simplified text comes back in an accessible
// overlay with read-aloud and the faithfulness verdict. Works on every website,
// not only chat UIs: letters, government pages, news.
//
// Privacy: the selected text is sent ONLY to the Clara server configured in the
// options (localhost by default — nothing leaves the machine).

const DEFAULTS = { server: "http://localhost:8000", lang: "auto", level: "plain" };
const LANGS = ["en", "ru", "es", "de", "fr"];

chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.create({
    id: "clara-simplify",
    title: chrome.i18n.getMessage("menu_simplify"),
    contexts: ["selection"],
  });
  chrome.contextMenus.create({
    id: "clara-document",
    title: chrome.i18n.getMessage("menu_document"),
    contexts: ["selection"],
  });
});

async function getSettings() {
  const stored = await chrome.storage.sync.get(DEFAULTS);
  return { ...DEFAULTS, ...stored };
}

function resolveLang(setting) {
  if (setting && setting !== "auto") return setting;
  const ui = (chrome.i18n.getUILanguage() || "en").slice(0, 2).toLowerCase();
  return LANGS.includes(ui) ? ui : "en";
}

function labels() {
  const m = (k) => chrome.i18n.getMessage(k);
  return {
    title: m("overlay_title"),
    docTitle: m("overlay_doc_title"),
    toc: m("overlay_toc"),
    code: m("overlay_code"),
    warn: m("overlay_warning"),
    speak: m("overlay_speak"),
    close: m("overlay_close"),
  };
}

chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  if (!info.selectionText || !tab || !tab.id) return;
  const s = await getSettings();
  const lang = resolveLang(s.lang);

  // 100% offline Document View — changes zero words, requires no Clara server.
  if (info.menuItemId === "clara-document") {
    const payload = {
      ok: true,
      mode: "document",
      text: info.selectionText,
      faithful: null,
      lang,
      labels: labels(),
    };
    chrome.scripting.executeScript({ target: { tabId: tab.id }, func: showOverlay, args: [payload] });
    return;
  }

  if (info.menuItemId !== "clara-simplify") return;
  let payload;
  try {
    const r = await fetch(`${s.server.replace(/\/+$/, "")}/simplify`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: info.selectionText, level: s.level, lang }),
    });
    const d = await r.json();
    if (!r.ok || d.error) throw new Error(d.error || `HTTP ${r.status}`);
    payload = {
      ok: true,
      mode: "simplify",
      text: d.simplified || "",
      faithful: d.faithfulness ? d.faithfulness.ok : null,
      lang,
      labels: labels(),
    };
  } catch (e) {
    payload = {
      ok: false,
      mode: "simplify",
      text: `${chrome.i18n.getMessage("overlay_error")}\n${e.message}`,
      faithful: null,
      lang,
      labels: labels(),
    };
  }
  chrome.scripting.executeScript({ target: { tabId: tab.id }, func: showOverlay, args: [payload] });
});

// Injected into the page on demand (activeTab) — self-contained: builds an
// accessible dialog, offers read-aloud, and cleans up after itself.
function showOverlay(p) {
  const OLD = document.getElementById("clara-a11y-overlay");
  if (OLD) OLD.remove();

  const BCP47 = { en: "en-US", ru: "ru-RU", es: "es-ES", de: "de-DE", fr: "fr-FR" };
  const isDoc = p.mode === "document";
  const box = document.createElement("div");
  box.id = "clara-a11y-overlay";
  box.setAttribute("role", "dialog");
  box.setAttribute("aria-modal", isDoc ? "true" : "false");
  box.setAttribute("aria-label", isDoc ? p.labels.docTitle : p.labels.title);
  box.style.cssText =
    "position:fixed;top:16px;right:16px;z-index:2147483647;" +
    (isDoc ? "width:min(680px,calc(100vw - 32px));" : "max-width:440px;") +
    "background:#ffffff;color:#1a1a1a;border:2px solid #0f7d74;border-radius:12px;" +
    "box-shadow:0 8px 30px rgba(0,0,0,.25);padding:16px 18px;" +
    "font:18px/1.6 system-ui,sans-serif;";

  const head = document.createElement("div");
  head.style.cssText = "display:flex;align-items:center;gap:8px;margin-bottom:10px;";
  const title = document.createElement("strong");
  title.textContent = isDoc ? p.labels.docTitle : p.labels.title;
  title.style.cssText = "flex:1;font-size:15px;color:#0f7d74;";

  const speakBtn = document.createElement("button");
  speakBtn.type = "button";
  speakBtn.textContent = "🔊 " + p.labels.speak;
  speakBtn.setAttribute("aria-label", p.labels.speak);
  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.textContent = "✕";
  closeBtn.setAttribute("aria-label", p.labels.close);
  for (const b of [speakBtn, closeBtn]) {
    b.style.cssText =
      "border:1px solid #cbd2d9;background:#f6f7f9;color:#1a1a1a;border-radius:8px;" +
      "padding:4px 10px;font:inherit;font-size:14px;cursor:pointer;";
  }

  const body = document.createElement("div");
  body.lang = p.lang || "";
  body.style.cssText = isDoc
    ? "max-height:75vh;overflow:auto;padding-right:4px;"
    : "white-space:pre-wrap;max-height:50vh;overflow:auto;";

  if (isDoc) {
    // Pure DOM construction (no innerHTML): safe under strict CSP / Trusted Types.
    const lines = String(p.text || "").replace(/\r\n?/g, "\n").split("\n");
    const blocks = [];
    let para = [];
    let quote = [];
    const flushPara = () => {
      if (para.length) { blocks.push({ type: "paragraph", text: para.join(" ").trim() }); para = []; }
    };
    const flushQuote = () => {
      if (quote.length) { blocks.push({ type: "quote", text: quote.join(" ").trim() }); quote = []; }
    };
    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      const fence = /^\s{0,3}(`{3,}|~{3,})\s*(\S*)\s*$/.exec(line);
      if (fence) {
        flushPara(); flushQuote();
        const marker = fence[1][0], info = fence[2] || "", code = [];
        while (++i < lines.length) {
          const close = /^\s{0,3}(`{3,}|~{3,})\s*$/.exec(lines[i]);
          if (close && close[1][0] === marker) break;
          code.push(lines[i]);
        }
        blocks.push({ type: "code", text: code.join("\n").replace(/\n+$/, ""), info });
        continue;
      }
      if (!line.trim()) { flushPara(); flushQuote(); continue; }
      const h = /^(#{1,6})\s+(.*?)\s*#*\s*$/.exec(line);
      if (h) { flushPara(); flushQuote(); blocks.push({ type: "heading", level: h[1].length, text: h[2].trim() }); continue; }
      const q = /^\s{0,3}>\s?(.*)$/.exec(line);
      if (q) { flushPara(); quote.push(q[1].trim()); continue; }
      flushQuote();
      const ul = /^\s{0,3}[-*+]\s+(.*)$/.exec(line);
      if (ul) { flushPara(); blocks.push({ type: "list_item", ordered: false, text: ul[1].trim() }); continue; }
      const ol = /^\s{0,3}\d{1,9}[.)]\s+(.*)$/.exec(line);
      if (ol) { flushPara(); blocks.push({ type: "list_item", ordered: true, text: ol[1].trim() }); continue; }
      para.push(line.trim());
    }
    flushPara(); flushQuote();

    const article = document.createElement("article");
    const headings = blocks.filter((b) => b.type === "heading" && b.text);
    const usedIds = new Set();
    const hNodes = [];
    for (const h of headings) {
      let base = h.text.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "-").replace(/^-|-$/g, "") || "section";
      let id = "clara-doc-" + base, n = 2;
      while (usedIds.has(id)) { id = `clara-doc-${base}-${n++}`; }
      usedIds.add(id);
      h._id = id;
    }

    if (headings.length >= 2) {
      const nav = document.createElement("nav");
      nav.setAttribute("aria-label", p.labels.toc);
      nav.style.cssText = "border:1px solid #d9e2ec;border-radius:10px;padding:10px 14px;margin:0 0 14px;";
      const nh = document.createElement("h2");
      nh.textContent = p.labels.toc;
      nh.style.cssText = "font-size:15px;margin:0 0 6px;";
      const nol = document.createElement("ol");
      nol.style.cssText = "margin:0;padding-left:20px;font-size:15px;";
      for (const h of headings) {
        const li = document.createElement("li");
        const a = document.createElement("a");
        a.href = "#" + h._id;
        a.textContent = h.text;
        a.style.cssText = "color:#0f7d74;text-decoration:underline;";
        a.onclick = (ev) => {
          ev.preventDefault();
          const target = article.querySelector("#" + CSS.escape(h._id));
          if (target) { target.scrollIntoView({ block: "start" }); target.focus(); }
        };
        li.append(a);
        nol.append(li);
      }
      nav.append(nh, nol);
      article.append(nav);
    }

    let listEl = null;
    let listTag = null;
    for (const b of blocks) {
      if (b.type === "list_item") {
        const want = b.ordered ? "ol" : "ul";
        if (listTag !== want) {
          listEl = document.createElement(want);
          listEl.style.cssText = "margin:0 0 12px;padding-left:24px;";
          article.append(listEl);
          listTag = want;
        }
        const li = document.createElement("li");
        li.textContent = b.text;
        listEl.append(li);
        continue;
      }
      listEl = null; listTag = null;
      if (b.type === "heading") {
        const el = document.createElement("h" + Math.min(6, b.level + 1));
        el.id = b._id;
        el.tabIndex = -1;
        el.textContent = b.text;
        el.style.cssText = "margin:16px 0 6px;line-height:1.3;";
        hNodes.push(el);
        article.append(el);
      } else if (b.type === "code") {
        const fig = document.createElement("figure");
        fig.style.cssText = "margin:0 0 12px;";
        const cap = document.createElement("figcaption");
        cap.textContent = b.info ? `${p.labels.code} (${b.info})` : p.labels.code;
        cap.style.cssText = "font-size:13px;color:#555;margin:0 0 4px;";
        const pre = document.createElement("pre");
        pre.tabIndex = 0;
        pre.style.cssText = "margin:0;padding:10px 12px;overflow-x:auto;background:#f4f5f7;border:1px solid #d9e2ec;border-radius:8px;font:14px/1.5 ui-monospace,Consolas,monospace;";
        const code = document.createElement("code");
        code.textContent = b.text;
        pre.append(code);
        fig.append(cap, pre);
        article.append(fig);
      } else if (b.type === "quote") {
        const bq = document.createElement("blockquote");
        bq.style.cssText = "margin:0 0 12px;padding:4px 0 4px 12px;border-left:4px solid #cbd2d9;";
        const qp = document.createElement("p");
        qp.style.margin = "0";
        qp.textContent = b.text;
        bq.append(qp);
        article.append(bq);
      } else {
        const paraEl = document.createElement("p");
        paraEl.style.cssText = "margin:0 0 12px;";
        paraEl.textContent = b.text;
        article.append(paraEl);
      }
    }
    body.append(article);
  } else {
    body.textContent = p.text;
  }

  head.append(title, speakBtn, closeBtn);
  box.append(head, body);

  if (p.faithful === false) {
    const warn = document.createElement("p");
    warn.textContent = "⚠ " + p.labels.warn;
    warn.style.cssText =
      "margin:10px 0 0;padding:8px 10px;border:1px solid #9a6700;border-radius:8px;" +
      "background:#fff5e0;color:#9a6700;font-size:15px;";
    box.append(warn);
  }

  function close() {
    if ("speechSynthesis" in window) speechSynthesis.cancel();
    box.remove();
    document.removeEventListener("keydown", onKey);
  }
  function onKey(e) { if (e.key === "Escape") close(); }

  speakBtn.onclick = () => {
    if (!("speechSynthesis" in window)) return;
    if (speechSynthesis.speaking) { speechSynthesis.cancel(); return; }
    const u = new SpeechSynthesisUtterance(p.text);
    u.lang = BCP47[p.lang] || p.lang || "";
    speechSynthesis.speak(u);
  };
  closeBtn.onclick = close;
  document.addEventListener("keydown", onKey);

  document.documentElement.append(box);
  closeBtn.focus();
}
