# `@clara-a11y/core`

**Zero-dependency accessibility layer for AI chat interfaces.**

Part of [Clara](https://github.com/arieradouble-a11y/clara). Built from the evidence base in `docs/research/`: token-by-token chat streaming breaks reading for screen-reader users, magnifier users (8x–45x), switch/gaze users, and readers with cognitive disabilities.

`@clara-a11y/core` fixes the **content delivery layer** without touching or rewriting a single word of the model's answer:

1. **Safe streaming boundaries (`Delivery`, `plan`)** — commit only at whole sentences, whole blocks/lists/code fences, or on completion. Never splits mid-clause (`"You do not"` before `"...need to pay"`), mid-link, mid-code-fence, or on initials (`"А. С. Пушкин."`).
2. **"Stop updating" (`freeze()` / `thaw()`)** — hold the screen still while generation continues in the background, instead of forcing users to cancel the answer.
3. **Document View (`toDocument`, `articleHtml`, `DOCUMENT_CSS`)** — reshape any Markdown answer into a static, heading-navigable `<article>` with a generated table of contents, `tabindex="-1"` heading targets, keyboard-scrollable labelled code blocks, XSS-safe links, and a print stylesheet.
4. **Framework-agnostic controller (`LiveDeliveryController`)** — wire safe streaming, freeze/thaw, and "Read as document" into React, Vue, Svelte, or plain JS in a few lines.

## Install

```bash
npm install @clara-a11y/core
```

Zero runtime dependencies. Works in Node 18+ and all modern browsers.

## Usage

### Safe streaming delivery + "Stop updating"

```ts
import { Delivery, BLOCK } from "@clara-a11y/core";

const delivery = new Delivery(BLOCK); // "complete" (default) | "block" | "sentence" | "raw"

for await (const delta of upstreamTokenStream) {
  for (const unit of delivery.feed(delta)) {
    appendToScreen(unit); // append-only: never mutates already-committed text
  }
}
const tail = delivery.close();
if (tail) appendToScreen(tail);

// User clicks "Stop updating" without cancelling generation:
delivery.freeze();
// Later, when ready to read what arrived:
const caughtUp = delivery.thaw();
```

### Document View (zero words changed)

```ts
import { toDocument, DOCUMENT_CSS } from "@clara-a11y/core";

const { html, outline, blocks } = toDocument(markdownAnswer, {
  title: "Your benefits",
  tocLabel: "Содержание", // localise UI chrome to match the reader's language
  codeLabel: "Код",
});
```

### Combined controller for chat UIs

```ts
import { LiveDeliveryController } from "@clara-a11y/core";

const ctrl = new LiveDeliveryController({
  policy: "block",
  documentOptions: { tocLabel: "Contents", codeLabel: "Code" },
  onStateChange: (state) => render(state),
});

ctrl.feed("# Benefits\n\n");
ctrl.feed("You may be eligible.\n\n");
ctrl.freeze();        // user clicked "Stop updating"
ctrl.feed("## Steps\n\n1. Fill in form A1.\n");
ctrl.thaw();          // user resumed
ctrl.finish();        // releases freeze, commits tail, builds final Document View
ctrl.setMode("document");
```

## License

MIT
