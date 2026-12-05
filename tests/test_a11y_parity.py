"""Cross-language parity tests: Python (`clara.delivery` / `clara.docview`) vs
TypeScript (`packages/clara-a11y`). Both implementations must produce identical
chunking and identical accessible HTML."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from clara.delivery import BLOCK, COMPLETE, RAW, SENTENCE, plan
from clara.docview import to_document

ROOT = Path(__file__).resolve().parent.parent
PKG_DIST = ROOT / "packages" / "clara-a11y" / "dist" / "index.js"

SAMPLE = """# Пособие по уходу

Вы можете получить выплату. Автор — А. С. Пушкин. Pay **before 30 June. 2026**.

## Как подать

1. Заполните форму А1.
2. Отправьте до 30 июня 2026 года.

- Паспорт
- Справка

> Решение принимается за 20 дней.

```python
x = 1

y = 2
```

See [safe](https://example.com) and [bad](javascript:alert(1))."""


def _run_node(script: str, payload: dict) -> dict:
    if not shutil.which("node") or not PKG_DIST.exists():
        pytest.skip("node or built packages/clara-a11y/dist/index.js not available")
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        input=json.dumps(payload, ensure_ascii=False),
        text=True,
        encoding="utf-8",
        capture_output=True,
        check=True,
        cwd=str(ROOT / "packages" / "clara-a11y"),
    )
    return json.loads(proc.stdout)


def test_delivery_python_typescript_parity():
    script = """
import fs from "node:fs";
import { plan } from "./dist/index.js";
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const out = {};
for (const policy of input.policies) {
  out[policy] = plan(input.text, policy, input.arrival);
}
process.stdout.write(JSON.stringify(out));
"""
    ts_out = _run_node(script, {"text": SAMPLE, "policies": [RAW, SENTENCE, BLOCK, COMPLETE], "arrival": 7})
    for policy in (RAW, SENTENCE, BLOCK, COMPLETE):
        assert ts_out[policy] == plan(SAMPLE, policy, 7), f"mismatch for policy={policy}"


def test_docview_python_typescript_parity():
    script = """
import fs from "node:fs";
import { toDocument } from "./dist/index.js";
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const doc = toDocument(input.text, {
  title: input.title,
  tocLabel: input.tocLabel,
  codeLabel: input.codeLabel,
});
process.stdout.write(JSON.stringify({ html: doc.html, outline: doc.outline }));
"""
    ts_doc = _run_node(script, {
        "text": SAMPLE,
        "title": "Пособие",
        "tocLabel": "Содержание",
        "codeLabel": "Код",
    })
    py_doc = to_document(SAMPLE, title="Пособие", toc_label="Содержание", code_label="Код")
    assert ts_doc["outline"] == py_doc["outline"]
    assert ts_doc["html"] == py_doc["html"]
