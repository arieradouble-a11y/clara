import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  BLOCK,
  COMPLETE,
  DOCUMENT_CSS,
  Delivery,
  LiveDeliveryController,
  POLICIES,
  RAW,
  SENTENCE,
  articleHtml,
  isSafeUrl,
  outline,
  parseMarkdown,
  plan,
  toDocument,
} from "../dist/index.js";

const DELIVERY_SAMPLE = `# Пособие по уходу

Вы можете получить выплату. Заявление подаётся один раз.

## Как подать

1. Заполните форму А1.
2. Отправьте до 30 июня 2026 года.

\`\`\`python
x = 1

y = 2
\`\`\`

Готово.`;

const DOC_SAMPLE = `# Benefits

You may be eligible.

## How to apply

1. Fill in form A1.
2. Send it before 30 June 2026.

- Bring your passport
- Bring proof of address

> You will get a decision in 20 days.

\`\`\`python
x = 1
\`\`\`

The end.
`;

describe("Delivery policy", () => {
  it("never changes the text under any policy", () => {
    for (const policy of POLICIES) {
      assert.equal(plan(DELIVERY_SAMPLE, policy).join(""), DELIVERY_SAMPLE);
    }
  });

  it("is independent of arrival packet sizes for sentence/block/complete", () => {
    for (const policy of [SENTENCE, BLOCK, COMPLETE]) {
      const base = plan(DELIVERY_SAMPLE, policy, 8);
      for (const arrival of [1, 3, 7, 64, 10_000]) {
        assert.deepEqual(plan(DELIVERY_SAMPLE, policy, arrival), base);
      }
    }
  });

  it("mirrors arrival under raw and commits once under complete", () => {
    assert.deepEqual(plan("abcdefgh", RAW, 2), ["ab", "cd", "ef", "gh"]);
    assert.deepEqual(plan(DELIVERY_SAMPLE, COMPLETE), [DELIVERY_SAMPLE]);
  });

  it("commits whole paragraphs in block mode and whole sentences in sentence mode", () => {
    assert.deepEqual(plan("One two.\n\nThree four.\n\nFive.", BLOCK), [
      "One two.\n\n",
      "Three four.\n\n",
      "Five.",
    ]);
    assert.deepEqual(plan("One. Two! Three?", SENTENCE), ["One.", " Two!", " Three?"]);
  });

  it("does not split inside numbers, domains, initials, quotes, code fences, or inline markup", () => {
    assert.equal(plan("Pay 1.5 million now. Done.", SENTENCE).length, 2);
    assert.equal(plan("See example.com today. Done.", SENTENCE).length, 2);
    assert.equal(plan("Автор — А. С. Пушкин. Дальше текст.", SENTENCE)[0], "Автор — А. С. Пушкин.");
    assert.equal(plan("Он сказал «да». Потом ушёл.", SENTENCE)[0], "Он сказал «да».");

    const fenced = "Intro.\n\n```py\na = 1\n\nb = 2\n```\n\nEnd.";
    for (const policy of [SENTENCE, BLOCK]) {
      for (const chunk of plan(fenced, policy)) {
        assert.equal((chunk.match(/```/g) ?? []).length % 2, 0);
      }
    }

    const d = new Delivery(SENTENCE);
    assert.deepEqual(d.feed("Pay **before 30 June. "), []);
    assert.deepEqual(d.feed("2026**. Next."), ["Pay **before 30 June. 2026**."]);

    const d2 = new Delivery(SENTENCE);
    assert.deepEqual(d2.feed("See [the form. "), []);
    assert.deepEqual(d2.feed("here](https://e.com). Next."), ["See [the form. here](https://e.com)."]);

    assert.deepEqual(plan("````\n\n[", BLOCK, 1), ["````\n\n["]);
    assert.deepEqual(plan("````\n\n[", BLOCK, 99), ["````\n\n["]);
  });

  it("keeps lists and headings intact", () => {
    const text = "Steps:\n\n1. Fill in form A1.\n2. Send it.\n3. Wait.\n\nDone.";
    assert.deepEqual(plan(text, SENTENCE), [
      "Steps:\n\n",
      "1. Fill in form A1.\n2. Send it.\n3. Wait.\n\n",
      "Done.",
    ]);
    assert.deepEqual(plan("## A. B. C.\n\nBody.", SENTENCE), ["## A. B. C.\n\n", "Body."]);
  });

  it("supports freeze/thaw/close without losing characters", () => {
    const d = new Delivery(BLOCK);
    assert.deepEqual(d.feed("One.\n\n"), ["One.\n\n"]);
    d.freeze();
    assert.deepEqual(d.feed("Two.\n\nThree.\n\ntail"), []);
    assert.equal(d.frozen, true);
    assert.deepEqual(d.thaw(), ["Two.\n\n", "Three.\n\n"]);
    assert.equal(d.frozen, false);
    assert.equal(d.close(), "tail");
  });

  it("rejects unknown policies loudly", () => {
    assert.throws(() => new Delivery("fast"), /unknown delivery policy/);
  });
});

describe("Document view", () => {
  it("parses all block types and preserves code byte-for-byte", () => {
    const blocks = parseMarkdown(DOC_SAMPLE);
    const types = new Set(blocks.map((b) => b.type));
    assert.ok(types.has("heading") && types.has("paragraph") && types.has("list_item") && types.has("quote") && types.has("code"));

    const code = parseMarkdown("Text\n\n```python\ndef f():\n    return  '  a  '\n```\n").filter((b) => b.type === "code");
    assert.equal(code.length, 1);
    assert.equal(code[0].text, "def f():\n    return  '  a  '");
    assert.equal(code[0].info, "python");
  });

  it("generates unique Unicode slugs and focusable headings with TOC", () => {
    const html = articleHtml(parseMarkdown("# A\n\n# A\n\ntext\n"));
    assert.ok(html.includes('id="a"') && html.includes('id="a-2"'));
    assert.ok(html.includes('href="#a"') && html.includes('href="#a-2"'));
    assert.equal((html.match(/tabindex="-1"/g) ?? []).length, 2);

    const ru = outline(parseMarkdown("# Пособие\n\n# Как подать\n"));
    assert.deepEqual(ru.map((h) => h.id), ["пособие", "как-подать"]);
    assert.equal(outline(parseMarkdown("# ***\n"))[0].id, "section");
  });

  it("omits TOC for a single heading and localises chrome labels", () => {
    assert.ok(!articleHtml(parseMarkdown("# Only\n\ntext\n")).includes("clara-toc"));
    const html = articleHtml(parseMarkdown("# А\n\n# Б\n\n```py\nx = 1\n```"), {
      tocLabel: "Содержание",
      codeLabel: "Код",
    });
    assert.ok(html.includes('aria-label="Содержание"'));
    assert.ok(html.includes("<figcaption>Код (py)</figcaption>"));
    assert.ok(html.includes('<pre tabindex="0">'));
  });

  it("sanitizes XSS URLs and escapes raw HTML", () => {
    for (const bad of [
      "javascript:alert(1)",
      "data:text/html,x",
      "vbscript:x",
      "java\tscript:alert(1)",
      "JaVaScRiPt:alert(1)",
      "&#106;avascript:x",
    ]) {
      assert.equal(isSafeUrl(bad), false, bad);
      const html = articleHtml(parseMarkdown(`[click](${bad})\n`));
      assert.ok(!html.includes("<a ") && !html.includes("href") && html.includes("click"), bad);
    }
    const imgHtml = articleHtml(parseMarkdown("![alt](javascript:alert(1))\n"));
    assert.ok(!imgHtml.includes("<img") && imgHtml.includes("alt"));

    const raw = articleHtml(parseMarkdown("<script>alert(1)</script>\n"));
    assert.ok(!raw.includes("<script>") && raw.includes("&lt;script&gt;"));

    const badge = articleHtml(parseMarkdown("[![CI](https://e.com/b.svg)](https://e.com/run)\n"));
    assert.ok(badge.includes('<a href="https://e.com/run"><img src="https://e.com/b.svg" alt="CI"></a>'));
  });

  it("contains no live regions and exports print CSS", () => {
    const doc = toDocument(DOC_SAMPLE, { title: "Doc" });
    for (const forbidden of ["aria-live", 'role="alert"', 'role="status"', "aria-busy"]) {
      assert.ok(!doc.html.includes(forbidden));
    }
    assert.ok(DOCUMENT_CSS.includes("@media print"));
  });
});

describe("LiveDeliveryController", () => {
  it("coordinates streaming, freeze/thaw, and document view toggle", () => {
    const committed = [];
    const ctrl = new LiveDeliveryController({
      policy: BLOCK,
      documentOptions: { tocLabel: "Содержание", codeLabel: "Код" },
      onCommit: (chunk) => committed.push(chunk),
    });

    ctrl.feed("# Раздел 1\n\n");
    assert.equal(ctrl.state.commits, 1);
    assert.equal(ctrl.state.committedText, "# Раздел 1\n\n");

    ctrl.freeze();
    ctrl.feed("## Раздел 2\n\nТекст.");
    assert.equal(ctrl.state.frozen, true);
    assert.equal(ctrl.state.commits, 1);
    assert.ok(ctrl.state.pendingChars > 0);

    ctrl.thaw();
    assert.equal(ctrl.state.frozen, false);
    assert.equal(ctrl.state.commits, 2);

    ctrl.finish();
    assert.equal(ctrl.state.done, true);
    assert.equal(committed.join(""), "# Раздел 1\n\n## Раздел 2\n\nТекст.");

    const doc = ctrl.setMode("document");
    assert.ok(doc && doc.outline.length === 2);
    assert.ok(doc.html.includes('aria-label="Содержание"'));
  });
});
