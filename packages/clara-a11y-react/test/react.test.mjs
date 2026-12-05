import assert from "node:assert/strict";
import { describe, it } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { LiveDeliveryController } from "@clara-a11y/core";
import { AccessibleAnswer, BLOCK } from "../dist/index.js";

describe("@clara-a11y/react", () => {
  it("renders stream mode with Stop updating and Read as document controls", () => {
    const ctrl = new LiveDeliveryController({ policy: BLOCK });
    ctrl.feed("# Title\n\nFirst paragraph.\n\n");
    ctrl.freeze();
    ctrl.feed("Buffered paragraph.");

    const html = renderToStaticMarkup(
      React.createElement(AccessibleAnswer, {
        state: ctrl.state,
        onToggleFreeze: () => {},
        onToggleDocumentView: () => {},
        lang: "en",
      }),
    );

    assert.ok(html.includes('role="toolbar"'));
    assert.ok(html.includes('aria-pressed="true"'));
    assert.ok(html.includes("Resume updating"));
    assert.ok(html.includes("Read as document"));
    assert.ok(html.includes('role="status"'));
    assert.ok(html.includes("First paragraph."));
    assert.ok(!html.includes("Buffered paragraph."));
  });

  it("renders static navigable Document View without live regions on the article", () => {
    const ctrl = new LiveDeliveryController({
      policy: BLOCK,
      documentOptions: { tocLabel: "Содержание", codeLabel: "Код" },
    });
    ctrl.feed("# Раздел 1\n\nТекст.\n\n## Раздел 2\n\n```py\nx = 1\n```");
    ctrl.finish();
    ctrl.setMode("document");

    const html = renderToStaticMarkup(
      React.createElement(AccessibleAnswer, {
        state: ctrl.state,
        onToggleDocumentView: () => {},
        lang: "ru",
      }),
    );

    assert.ok(html.includes('<article class="clara-doc">'));
    assert.ok(html.includes('aria-label="Содержание"'));
    assert.ok(html.includes("<figcaption>Код (py)</figcaption>"));
    assert.ok(!html.includes("Stop updating")); // hidden once complete
  });
});
