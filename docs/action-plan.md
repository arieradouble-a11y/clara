# Source-linked action plans (first RU/EN release)

Open `/plan` on either Clara server or the Next.js app. Paste text or upload
TXT, PDF, DOCX or HTML, build the plan, then follow a card's source link or save
an offline HTML reading copy. PDF/DOCX use the existing ingestion extras; scans
still require the separately installed OCR extra and system tools.

This release is **extractive and offline**. It makes no model call. Each card
keeps the original clause (including prohibitions and exemptions), identifies
an explicit actor, action, amount, deadline, condition, and material to submit
where the rules recognize them. It does not translate a requirement into a
new imperative or imply that every card is an obligation. Cards keep source
order, not a computed dependency order.

Missing fields mean **not extracted**, not "the document does not specify it".
Every unrecognized clause remains visible for manual review. A coverage count
counts recognized clauses, not semantic completeness. Even 100% clause coverage
requires review. Evidence offsets are Unicode code points into the exact input
text (for an imported file, the extracted text, not PDF page coordinates).

## Checking relations

Paste a rewrite on the same page. The checker matches **unique, explicitly
named actor + action pairs** between the two texts and compares their amounts,
deadlines, conditions, submitted material, modality, and local fact inventories.
For example, swapping the applicant's 500 rubles with the organization's 1000
rubles keeps the global inventory unchanged but raises two relation findings.

Findings are warnings to review, not proof of contradiction. Reworded conditions
or monetary units can raise false positives. Repeated actor/action pairs,
renamed actors, pronouns, implicit subjects, passive and complex coordinated
clauses are not reliably matched; their evidence is exposed as unmatched or
unresolved. Other meaning changes can still be missed. No external-world truth,
complete semantic equivalence, OCR accuracy, or date calculation is claimed.
Testing with target readers remains pending.

The existing `verify()` also returns the relation report and adds a warning for
detected changes. `FaithfulnessReport.ok` retains its narrow compatibility
meaning: unchanged hard fact inventory. It is not a relation-check success flag.

## Interfaces

```python
from clara.actions import action_plan, check_relations

plan = action_plan("Заявитель обязан оплатить 500 рублей до 30 сентября 2026 года.", "ru")
report = check_relations(
    "Alice must pay 500 rubles. Bob must pay 1000 rubles.",
    "Alice must pay 1000 rubles. Bob must pay 500 rubles.",
    "en",
)
```

- `POST /action-plan`: `{"text": "...", "lang": "ru"}`
- `POST /relations`: `{"source": "...", "output": "...", "lang": "ru"}`
- `POST /verify`: now includes `faithfulness.relations` alongside existing fields.
- `clara plan --file notice.txt --lang ru`: JSON with source offsets and coverage.

Plans accept RU/EN and up to 100,000 characters, rejecting empty, oversized or
unsupported input without truncation. `/relations` reports unavailable for
unsupported languages or empty text and rejects oversized requests. These
stateless endpoints follow the existing public `/verify` endpoint's access
model; they do not create a review, approve a document or store uploaded text.
The browser upload limit is 10 MB. The HTML export includes original text,
evidence, coverage and unresolved passages; it contains no scripts or network
dependencies. The Next route serves the shared reader through `/api/clara`.

## Local verification

```powershell
.venv/Scripts/python.exe -m pytest tests/test_actions.py tests/test_eval.py -q
.venv/Scripts/python.exe scripts/check_ui_js.py
.venv/Scripts/python.exe web/serve.py --port 8879
```

The regression set includes swapped amounts/dates/conditions, changed obligation
and negation, missing material, equivalent date notation, exact Unicode source
offsets, explicit ambiguity, length limits, and ingestion-to-plan API flows on
both Python servers. The UI includes a synthetic RU/EN notice and a deliberately
corrupted version for an end-to-end check without a model or personal data.

### Verification on 2026-09-17 (Windows, Python 3.14)

- Full Python suite: **331 passed, 6 skipped**. Five skips require Pillow; one
  missing-dependency error-path test skips because pypdf is installed.
- Ruff and engine mypy pass; both reference HTML scripts pass `node --check`.
- Next.js production build passes, including the dynamic `/plan` route.
- Browser checks: TXT upload, four cards from the synthetic notice, source-link
  highlight/focus, swapped amounts detected, English flow through the built
  Next.js proxy. At 390px: no horizontal overflow and one live announcer.
- HTML export produces a download link, but saving to disk was **not confirmed**:
  the in-app browser did not report a download and its URL policy blocks opening
  `blob:` URLs. This is a remaining manual check in a normal browser.
- No target-reader study or production deployment was performed in this pass.
