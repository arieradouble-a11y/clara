# Clara

[![CI](https://github.com/arieradouble-a11y/clara/actions/workflows/ci.yml/badge.svg)](https://github.com/arieradouble-a11y/clara/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/arieradouble-a11y/clara)

**Turn complex text into verified plain language.**

Clara rewrites bureaucratic, legal, and medical text into clearer language for
people who are shut out by dense prose — readers with cognitive disabilities,
aphasia after a stroke, intellectual disabilities, low literacy, or limited
proficiency in the language. It is open source, self-hostable, and multilingual
by design.

Any model can shorten text. What makes Clara different is that it **checks what
the rewrite lost**: dropped deadlines, flipped negations, and invented numbers
are caught deterministically and flagged for a human.

> **What that check is, precisely.** It verifies that a *transformation preserved
> its input* — it needs a source text. In an ordinary chat turn, where a model
> answers from its parameters, there is no source and nothing to check against.
> Checking a simplification against the model's own answer proves the
> simplification is faithful to a possibly-hallucinated original; it does not
> check anything against the world. Clara therefore reports **losses**, never an
> affirmative "verified". See [`clara/verify.py`](clara/verify.py).

> **Status:** alpha, feature-complete through the roadmap's Phase 6: ingestion
> (PDF/DOCX/OCR), Easy Read with pictograms, tagged-PDF export, review workflow,
> localized UIs, an LLM accessibility proxy, and an AAC-style symbol board. The
> one thing still missing is the one that matters most: **validation with target
> readers** — see the [roadmap](ROADMAP.md) and
> [validation protocol](docs/validation-protocol.md).

---

## Why this is not "just a wrapper around an LLM"

Two design commitments carry the project:

### 1. A faithfulness layer, not blind trust
Simplifying a law or a medical instruction is dangerous precisely where it
matters: the model can drop a deadline, an amount, or a condition, or **invert a
negation** ("you must not" → "you must"). Clara extracts the hard facts from the
source — numbers, money, percentages, dates, and alphanumeric identifiers
("Form 27A" vs "27B") — **without an LLM**, then verifies each one survived in the
output. A mismatch is a reproducible signal, not an opinion. Negations,
obligations (`must`/`shall`), and conditions (`if`/`unless`) are inventoried too
and raised as review warnings.

On top of that deterministic layer, an **optional LLM semantic check**
(`clara/semantic.py`; `--semantic` on the CLI, or the "Run AI semantic check"
button) compares source and output for meaning drift the regexes can't see — a
weakened obligation, a changed condition, an added implication — and returns
typed issues (omission / addition / contradiction / distortion). It costs a model
call, so it is opt-in, and it degrades to "unavailable" rather than guessing when
no capable provider answers.

By default the check can run on an **independent grader** so a model never grades
its own rewrite (models tend to approve their own output). Set
`CLARA_CHECK_PROVIDER` — or pass `--check-provider` — to point the semantic check
at a different provider than the one that did the simplification.

### 2. Human-in-the-loop by principle
The Easy Read standard (Inclusion Europe) asks that simplified text be validated
by the people it is for. Clara is built to **assist authors and reviewers**, not
to be an oracle. It shows the original next to the rewrite with drift
highlighted and expects a human to approve — which is both the ethical stance
and the reason it can be trusted with legal and medical content.

That validation must ultimately come from the readers themselves: the method is
written up in [docs/validation-protocol.md](docs/validation-protocol.md), and it
has not been run yet — which is exactly why Clara stays *assistive, not
authoritative*. The interfaces' own accessibility is stated in
[ACCESSIBILITY.md](ACCESSIBILITY.md).

---

## Quickstart

```bash
# From PyPI (the distribution is `clara-plain`; the command stays `clara`):
pip install clara-plain

# …or from source, for development:
git clone https://github.com/arieradouble-a11y/clara
cd clara
pip install -e ".[dev]"

# Runs offline out of the box (mock provider echoes the text) — proves the pipeline:
clara simplify --text "Applicants must submit form 27B by 2024-01-31 unless exempt."

# Use a real model:
CLARA_PROVIDER=anthropic ANTHROPIC_API_KEY=sk-... \
  clara simplify --file notice.txt --level easy_read
```

Example output:

```
--- Simplified (plain) ---
You must send form 27B by 31 January 2024. You do not have to if you are exempt.

Readability : grade 12.4 -> 5.1   (Flesch ease 31.0 -> 82.0)
Faithfulness: OK - all numbers and dates preserved.
```

If the model had dropped the date, you'd see:

```
Faithfulness: REVIEW
  Dropped dates: 2024-01-31
```

### As a library

```python
from clara import simplify_text

res = simplify_text("Long legal paragraph...", level="plain")
print(res.simplified)
print(res.output_readability.flesch_kincaid_grade)
print(res.faithfulness.ok, res.faithfulness.warnings)
```

### Deterministic guardrail & self-healing rewrites (`guard` / `guarded_simplify`)

For pipelines (FinTech, MedTech, LegalTech, GovTech) that need a fast, offline
check before showing an LLM rewrite or summary to a person:

```python
from clara import guard, guarded_simplify

# Structured machine-readable verdict (0.3 ms/doc, zero LLM calls):
res = guard(
    "Give 5 mg within 10 business days.",
    "Give 5 ml within 10 calendar days.",
    lang="en",
    strict=True,  # escalates lost negations & actor-fact swaps to fail/block
)
print(res.verdict, res.action)     # "fail", "block"
print([f.code for f in res.findings])  # ["unit_mismatch", "unit_mismatch"]

# Self-healing simplify: zero extra LLM calls when the first pass is clean;
# sends a targeted repair prompt listing the exact losses when it fails:
safe = guarded_simplify(source_text, level="plain", lang="ru", max_retries=1)
```

CI / CLI gate (`0` = pass, `1` = review with `--fail-on-review`, `2` = fail):

```bash
clara guard --source-file notice.txt --output-file draft.txt --lang ru --strict --json
py scripts/eval_benchmark.py       # 65-case offline RU/EN/DE/ES benchmark
```

Or drop it straight into GitHub Actions (see [`action.yml`](action.yml) and
[`docs/releasing.md`](docs/releasing.md)):

```yaml
- uses: arieradouble-a11y/clara@main
  with:
    source-file: docs/original.txt
    output-file: docs/plain.txt
    lang: ru
    strict: true
```

### Local PII & requisite redaction (`redact` / `private_simplify`)

Keep personal data and financial requisites off cloud LLMs — and guarantee the
model cannot corrupt a digit in an INN, phone, IBAN, card, or account number:

```python
from clara import private_simplify, redact, restore

# 1. Standalone offline redaction (Luhn-checked cards, mod-97 IBAN, RU INN/KPP/BIK/OGRN/SNILS/passport/account, SSN, phone, email):
red = redact("Оплатите 1 500 ₽ по ИНН 7707083893. Контакт: +7 (495) 123-45-67.")
# red.text -> "Оплатите 1 500 ₽ по ИНН [INN_1]. Контакт: [PHONE_1]."

# 2. End-to-end: redact locally -> LLM -> restore -> deterministic guard (even retries never leak raw PII):
safe = private_simplify(source_text, level="plain", lang="ru", max_retries=1)
```

```bash
clara redact --file notice.txt --json    # vault omitted by default
# POST /redact {"text": "..."}           # offline, zero LLM
```

### MCP server (`clara mcp`)

Expose Clara's offline deterministic tools (`clara_guard`, `clara_redact`,
`clara_action_plan`, `clara_to_document`) to Claude Desktop, Cursor, Windsurf,
or any MCP client over stdio — zero extra dependencies:

```json
{
  "mcpServers": {
    "clara": {
      "command": "clara",
      "args": ["mcp"]
    }
  }
}
```

### Reference UI (web)

A zero-dependency reviewer — no Node toolchain, no build step, no API key:

```bash
py web/serve.py            # http://localhost:8000
```

Three modes:
- **Simplify** — source → model → simplified + faithfulness report, side by side
  with drift highlighted.
- **Check a rewrite** — paste an original and any plain-language rewrite; get the
  faithfulness report. Needs no model and works fully offline.
- **Ask** — an AAC-style symbol board: compose a question by tapping pictures
  (core vocabulary in all five UI languages) **or dictate it by voice**; the
  model interprets the telegraphic message, and the answer comes back as Easy
  Read lines with pictograms and read-aloud (whole answer or line by line).
  Accessible input, accessible output. Every result view has a read-aloud
  button; speech features hide themselves where the browser lacks the APIs.

For a richer application there is a **Next.js app** in [`web-next/`](web-next/)
(App Router + TypeScript) that talks to the FastAPI backend through a proxy
route — see its README to run it.

### Action plans and relation checks

Open **Action plan** (`/plan`) to turn a notice into source-linked cards: who
acts, amounts, deadlines, conditions and material to submit. The first RU/EN
release works offline, preserves the original wording, keeps unrecognized
passages visible, and exports a standalone HTML reading copy. Compare a rewrite
to catch facts reassigned to the wrong actor, such as swapped payment amounts.
This is a draft reading aid with explicit coverage, not a complete semantic
check. See [scope, examples and API](docs/action-plan.md).

```bash
clara plan --file notice.txt --lang ru
# POST /action-plan {"text": "...", "lang": "ru"}
# POST /relations   {"source": "...", "output": "...", "lang": "ru"}
```

### HTTP API setup

```bash
pip install -e ".[api]"
uvicorn api.main:app --reload
# GET  /            reference UI
# POST /simplify    {"text": "...", "level": "plain"}
# POST /verify      {"source": "...", "output": "..."}   (no LLM, offline)
# POST /guard       {"source": "...", "output": "...", "strict": false}
# POST /document    {"text": "# markdown ..."}           (no LLM, offline)
```

For public deployments with a real LLM key, set `CLARA_API_KEY` (checked via
`X-API-Key` or `Authorization: Bearer`) and `CLARA_RATE_LIMIT_RPM` to guard the
LLM and `/ingest` endpoints. URL ingestion blocks `file://` and non-public/SSRF
addresses on every redirect hop.

### As an LLM accessibility proxy (clara-proxy)

Clara can sit between a person and **any LLM**: the FastAPI app exposes an
OpenAI-compatible endpoint, so any chat client that lets you set a base URL can
point at Clara instead of the vendor. Every answer is simplified to the chosen
reading level and passed through the deterministic faithfulness check **before
the person sees it** — a simplification that drops a number or a date appends a
plain-language warning (in the reader's language) instead of failing silently.

```bash
CLARA_PROVIDER=anthropic ANTHROPIC_API_KEY=sk-... uvicorn api.main:app
# point your chat client's OpenAI-compatible base URL at http://localhost:8000/v1
```

- **Reading level = model name**: pick `clara-plain`, `clara-easy-read`, or
  `clara-grade-7` in the client's model picker — no custom UI needed. Defaults
  come from `CLARA_PROXY_LEVEL` / `CLARA_PROXY_GRADE` / `CLARA_PROXY_LANG`.
- **`clara-document`** is the exception: it rewrites nothing. The answer passes
  through untouched and a navigable article rides along in `clara.document`
  (see [document view](#document-view-read-an-answer-instead-of-scrolling-it)).
  One model call, and `clara.rewritten` is `false` so no client mistakes a
  vacuous "faithful" for a check that actually ran.
- The response is standard OpenAI format plus a `clara` extension block
  (faithfulness report + the unmodified original answer) that capable clients
  can surface; others ignore it.
- Honest costs: **two model calls per turn** (answer + simplify); the
  faithfulness check itself is deterministic and free. `stream: true` is
  emulated — the pipeline needs the whole answer before it can verify it.
- The proxy ignores incoming `Authorization` and uses its own upstream keys —
  add your own auth in front before exposing it publicly. (FastAPI app only;
  the zero-dependency `web/serve.py` doesn't serve `/v1`.)

### Document view: read an answer instead of scrolling it

The single strongest comparative finding in our [evidence
base](docs/research/) is not about announcements. Against a navigable document,
a chat transcript measurably **degrades** blind readers' comprehension — around
40% fewer main topics recalled and roughly double the error rate — while users
subjectively *prefer* the chat. Satisfaction is a misleading success metric
here.

So Clara can re-shape an answer instead of rewriting it: real headings, a
generated table of contents with stable anchors, labelled code blocks, and a
print stylesheet.

```bash
curl -s localhost:8000/document -H 'Content-Type: application/json' \
  -d '{"text": "# Benefits\n\nYou may be eligible.\n\n## How to apply\n\n1. Fill in form A1."}'
# -> {"html": "<article class=\"clara-doc\">...", "outline": [...], "blocks": [...]}
```

```python
from clara.export import document_html
open("answer.html", "w", encoding="utf-8").write(
    document_html(title="Your benefits", kind="document", text=markdown, lang="en"))
```

Why this earns its place at the top of the roadmap:

- It helps blind and braille readers (~72% of screen-reader users navigate by
  heading), magnifier users at 8–45x (a static document does not move out from
  under the lens), readers with cognitive or intellectual disabilities (a
  persistent artifact instead of a process held in memory), and people using
  switch, gaze or head-pointer input (one artifact, not a hundred-turn scroll).
- **It changes no words.** That sidesteps the Deaf community's verbatim-text
  objection, the null result of the strongest Easy Read randomised trial, and
  the paternalism critique of automatic simplification, all at once — and it is
  the one transform in Clara that cannot introduce an error, so it needs no
  faithfulness report. Simplification stays a separate, opt-in step.
- It is a transform plus a template: no dependencies, no model call, offline.

In the reference UI it is a toggle on any answer ("Read as document"), never
imposed. Both labels are translatable, because a hardcoded English "Contents"
inside a Russian document is read out by the wrong voice.

### Delivery: when it is safe to change the screen

Every chat product streams tokens straight to the display because it looks
responsive. For some readers it is the failure mode, not the flourish. A
magnifier user works at 8×–45×, sees a few words at a time, and cannot follow
text that reflows underneath the lens — losing your place on every update is
the single most cited catastrophic failure in the evidence base. Switch, gaze
and head-pointer users cannot chase a moving target at all.

[`clara/delivery.py`](clara/delivery.py) answers one question deterministically:
given the text so far, what is safe to put on screen *right now*?

```python
from clara.delivery import Delivery, BLOCK

d = Delivery(BLOCK)
for delta in upstream:
    for unit in d.feed(delta):
        render(unit)          # append only; never rewrite what is already up
render(d.close())
```

| Policy | Commits at | For |
|---|---|---|
| `raw` | every token | today's default; named so a conformance suite can detect it |
| `sentence` | sentence ends | responsive, but never a half-clause — `"You do not"` inverts before `"…need to pay"` lands |
| `block` | blank lines | whole paragraphs, whole lists, whole code blocks; a committed unit never changes again |
| `complete` | the end | nothing ever moves under the reader |

Two invariants, both tested (including a fuzz pass over randomly assembled
markdown): concatenating the units reproduces the input **byte for byte**, and
for every policy but `raw` the split does **not depend on how the text
arrived** — network jitter must not change what the reader sees.

It never cuts inside a fenced code block, an inline code span, `**bold**`, a
`[link](…)`, a heading, or a list (a list that gains items is a list that
changed). Sentence splitting knows that `1.5`, `example.com` and `А. С. Пушкин`
are not sentence ends.

`freeze()` / `thaw()` are the model behind a **"Stop updating"** control, which
is not the same thing as "Stop generating". A reader who has found their place
needs to stop the screen moving without throwing the answer away; products that
offer only "Stop generating" force exactly that trade.

Set it per request (`"clara": {"delivery": "block"}`), in the accessibility
profile (`"delivery": "block"`), or with `CLARA_PROXY_DELIVERY`. It controls
where a `stream: true` response may be cut — **shape, not speed**: the pipeline
must hold the whole answer before it can verify it, so no policy here reaches
the reader sooner, and `raw` honestly degrades to a single frame rather than
pretending to stream text it already has.

Clara's own UIs are `complete` by construction — they do not stream — so there
is nothing there for a "Stop updating" button to freeze, and none of them moves
focus or scrolls while a request is in flight. The control belongs in clients
that do stream; this module is the reference for them.

### TypeScript / npm package (`@clara-a11y/core`)

Because almost all AI chat frontends are written in TypeScript/JavaScript,
[`packages/clara-a11y/`](packages/clara-a11y/) ships a **zero-runtime-dependency
TypeScript port** of `delivery` + `docview`, plus a framework-agnostic
`LiveDeliveryController` (for React, Vue, Svelte, or plain JS) with byte-for-byte
parity tested against Python in CI (`tests/test_a11y_parity.py`):

```ts
import { LiveDeliveryController, BLOCK, DOCUMENT_CSS } from "@clara-a11y/core";

const ctrl = new LiveDeliveryController({
  policy: BLOCK,
  documentOptions: { tocLabel: "Contents", codeLabel: "Code" },
  onStateChange: (state) => render(state),
});

ctrl.feed(delta);          // commits only at whole blocks / lists / code fences
ctrl.freeze();             // "Stop updating" without cancelling the stream
ctrl.thaw();               // catch up safely
ctrl.finish();             // build final static Document View
ctrl.setMode("document");  // heading-navigable <article> + TOC, zero words changed
```

See [`packages/clara-a11y/README.md`](packages/clara-a11y/README.md) to build and
run its test suite (`npm test`), [`packages/clara-a11y-react/`](packages/clara-a11y-react/)
for the React hook (`useAccessibleDelivery`) and `<AccessibleAnswer />`
component, and [`docs/demo/index.html`](docs/demo/index.html) for a zero-backend
interactive side-by-side demo (open directly in any browser or serve on GitHub
Pages).

### Accessibility profile

Operating systems have accessibility settings that applications respect; the
LLM ecosystem has nothing — every chat starts from zero. Clara defines a small
**portable profile** ([spec, draft v0.1](docs/accessibility-profile.md) +
[JSON Schema](docs/accessibility-profile.schema.json)): one JSON file where a
person states their needs once — reading level, sentence length, no tables, no
emoji, fact-checking — and any client can apply it.

```bash
clara profile example > my-profile.json     # starter profile; edit it
clara profile render --file my-profile.json # instructions to paste into ANY chat client

# Or the verified path: the proxy applies it to every answer
CLARA_PROFILE=my-profile.json uvicorn api.main:app
```

The proxy enforces the reading fields through the verified simplify pass (not
just a polite request to the model), injects the format/language wishes
upstream, reports `profile_applied` in every response, and **refuses to start a
request if the profile file is broken** — accessibility settings must never
fail silently. A profile can also travel per request: `"clara": {"profile": {…}}`.

### Browser extension

Vendor chat UIs (ChatGPT, Claude, Gemini) don't let you change their backend —
so Clara sits **on top**: the [`extension/`](extension/) folder is a Manifest V3
browser extension with two right-click actions on any selected text:

- **Read as document (Clara, offline)** — reshapes the selection into a static,
  heading-navigable document with a clickable table of contents, labelled code
  blocks, and read-aloud. **Works 100% locally in the browser with no Clara
  server required** and uses pure DOM construction (no `innerHTML`).
- **Simplify with Clara** — sends the selection to your configured Clara server
  (localhost by default — nothing leaves your machine) and shows the
  plain-language version with read-aloud and the faithfulness verdict.

English and Russian UI; not store-published yet — see
[extension/README.md](extension/README.md) to load it unpacked.

### With Docker

```bash
# Single process — reference UI + API in one container:
docker build -t clara . && docker run -p 8000:8000 clara      # http://localhost:8000

# Two processes — FastAPI backend + the Next.js app:
docker compose up --build                                      # http://localhost:3000
```

Set a real model with env, e.g. `CLARA_PROVIDER=anthropic ANTHROPIC_API_KEY=…
docker compose up`. (The default image leaves out the `pdf`/`ocr` extras, which
need system libraries.)

**Public demo: <https://clara-demo.onrender.com>** — deployed from
[`render.yaml`](render.yaml) with the offline `mock` provider (no key, no cost).
The **Check a rewrite** tab runs the whole faithfulness checker for real, and the
**Ask** symbol board works too. Free tier: the service sleeps after ~15 idle
minutes, so the first request may take up to a minute. To deploy your own, click
the *Deploy to Render* badge at the top of this README.

---

## Output levels

These are genuinely different audiences — Clara keeps them distinct:

| Level        | Standard              | For                                         |
|--------------|-----------------------|---------------------------------------------|
| `plain`      | Plain Language (ISO 24495-1) | general cognitive load, wide public  |
| `easy_read`  | Easy Read / E2R       | intellectual disabilities (one idea/line)   |
| `grade`      | target reading grade  | e.g. WCAG AAA ≈ grade 5 (`--grade 5`)       |

---

## Easy Read + pictograms

Easy Read lays the text out one idea per line and pairs each line with a
pictogram — the format the standard uses for readers with intellectual
disabilities. The text still goes through the faithfulness check; a picture
never excuses a dropped fact.

```bash
clara easyread --text "Applicants must submit Form 27B by 2024-01-31."
# → each line with a matched pictogram id, keyword, and image URL

# In the web UI, pick the "Easy Read" level to see the picture layout.
```

Pictograms come from a pluggable **symbol set**. Two ship today, chosen with
`CLARA_SYMBOLS` or `easyread --symbols`:

- **ARASAAC** (default) — ~13k multilingual symbols with a real search API, so a
  reviewer can browse alternatives. **CC BY-NC-SA** (non-commercial).
- **Mulberry** — ~3.4k English SVGs, **CC BY-SA** (commercial-compatible). No
  search API, so matching uses a bundled label index; the art is fetched from the
  Mulberry CDN and cached.

Matching is best-effort, so the picture is a suggestion, not a verdict: in the
reference UI each Easy Read line's picture is a button — a reviewer clicks it to
search the symbol set for a better match or remove it, and the choice flows into
the exported document and the saved review. Lookups are cached on disk and fail
soft — if the set is unreachable the text still works, just without pictures.

Inflected languages are lemmatized before lookup so more words match: Russian via
pymorphy3 (`pip install "clara[ru]"`), Spanish/German/French via simplemma
(`clara[es]` / `clara[de]` / `clara[fr]`). Without the optional dependency it
falls back to the raw word.

> **Attribution & licensing.** ARASAAC pictograms are the property of the
> Government of Aragón, created by Sergio Palao, licensed **CC BY-NC-SA**. The
> **non-commercial** clause carries downstream: if you build a commercial product,
> switch to `CLARA_SYMBOLS=mulberry` — Mulberry Symbols (by Steve Lee / Straight
> Street) are **CC BY-SA**, which permits commercial use with attribution.
> Symbol sets are providers in `clara/pictograms.py`; add another by implementing
> `SymbolProvider`.

---

## Ingestion

Feed real documents in, not just pasted text. `--file` dispatches by extension
and `--url` fetches and extracts the main text; the web UI has "Import URL" and
"Import file".

```bash
clara simplify --file notice.pdf
clara easyread --url https://example.gov/notice --lang en
```

- **Plain text / HTML** — always available (HTML uses a stdlib fallback;
  `trafilatura` gives cleaner main-content extraction when installed).
- **URL** — fetched with stdlib `urllib` (no extra dependency).
- **PDF (pypdf) / DOCX (python-docx)** — `pip install "clara[ingest]"`. Without
  the library the call returns a clear message instead of a broken result.
- **Scanned PDFs (OCR)** — `pip install "clara[ocr]"` (plus the `tesseract`
  binary). When a PDF has no usable text layer — an official notice that's really
  a photo of paper — Clara runs OCR to recover the text. It's `--ocr auto` by
  default (only fires when the PDF looks scanned), with `--ocr force` and
  `--ocr off`. Without the extra, `auto` degrades quietly and `force` says so.

Structure is preserved: from HTML and DOCX, headings and lists are carried
through simplification into the exported HTML/PDF (`<h2>`/`<h3>`, `<ul>`/`<ol>`)
instead of flattening to paragraphs — run `clara simplify --file notice.docx
--html` (add `--flatten` to opt out). Readability and faithfulness still run on
the flattened text. PDF text is extracted best-effort — PDFs are a visual format,
so line breaks can be rough.

---

## Accessible output

Close the loop: export the result as an accessible document.

```bash
clara simplify --html --file notice.txt > notice.html
clara easyread --html --lang ru --file уведомление.txt > easyread.html
```

- **Semantic HTML** — pure Python, no dependencies, always available: correct
  `lang`, a single `<h1>`, real paragraphs, and for Easy Read an ordered list of
  picture + text rows with `alt` text. Good contrast and spacing. In the web UI,
  "Download accessible HTML".
- **Tagged PDF (PDF/UA-1)** — via WeasyPrint (`pip install "clara[pdf]"`;
  "Download tagged PDF" in the UI). If WeasyPrint or its system libraries aren't
  present, the endpoint returns a clear message instead of a broken file — the
  HTML stays the reliable path, and browsers produce a tagged PDF when you print
  the semantic HTML.

For Easy Read, **"Embed pictures (offline)"** (CLI `clara easyread --html
--embed-images`) inlines the ARASAAC pictograms as base64 data URIs, so the
document is fully self-contained and works with no network. Off by default (URLs
are lighter); the PNGs are cached on disk, and any that can't be fetched fall
back to their URL.

---

## Review workflow

Simplified public-information text should be validated by people — the Easy Read
standard asks for it. Clara persists reviews so that can happen: save a result,
and a reviewer can comment, request changes, save a revised version, and approve.

- Web UI: "Save to review" on any result, then the **Reviews** tab to triage —
  filter by status, open one, comment, change status, edit a revision.
- CLI: `clara review list`, `clara review show <id>`,
  `clara review status <id> approved`.

State lives in a stdlib-sqlite store (`clara/review.py`, default
`~/.clara/reviews.db`, override with `CLARA_DB`). Statuses: draft, in_review,
approved, rejected, changes_requested. Every revision is versioned.

### Multi-user

Reviews are single-user by default. Set `CLARA_AUTH=1` to require a login: the
review endpoints then need a bearer token, and reviews and comments are
attributed to the signed-in user.

```bash
CLARA_AUTH=1 clara user add alice --password ...   # first user becomes admin
# the web UI then shows a login; POST /auth/login returns a bearer token
```

Passwords are hashed with stdlib pbkdf2 (no external dependency); sessions are
opaque tokens in the same sqlite DB. Registration is open only for the first
user (bootstrap); after that, add users with `clara user add`. The engine
endpoints (simplify/verify/…) never require auth.

---

## LLM providers

Provider-agnostic. Set `CLARA_PROVIDER` (default `mock`, which runs offline):

| Provider    | Env                                             |
|-------------|-------------------------------------------------|
| `mock`      | none — offline echo, for tests/demos            |
| `openai`    | `OPENAI_API_KEY` (+ `OPENAI_BASE_URL` for compatibles) |
| `anthropic` | `ANTHROPIC_API_KEY`                             |
| `ollama`    | none — **local, nothing leaves the machine**    |

`CLARA_MODEL` overrides the model. The **Ollama** path is first-class on
purpose: medical and legal documents should not have to travel to a third-party
API.

---

## Architecture

```
ingest → structure → fact spine → simplify (LLM) → VERIFY ← the point
                                                      ↓
                              readability score → pictograms → accessible output
                                                      ↓
                                    review loop: original ↔ simplified, approve
```

Current code:

```
clara/
  facts.py        deterministic fact extraction (numbers, dates, negation...)
  verify.py       faithfulness report — the heart
  readability.py  Flesch scoring (English; language packs plug in)
  simplify.py     standard-aware prompts (plain / easy_read / grade)
  pipeline.py     simplify → verify → score, one call
  llm/            provider-agnostic layer (mock/openai/anthropic/ollama)
  cli.py          `clara simplify`, `clara score`
api/main.py       optional FastAPI endpoint
tests/            hermetic, offline (mock provider)
```

---

## Languages

Ships **English, Russian, Spanish, German, French**. Pick with `--lang` (CLI),
the `lang` field (API), or the language selector (web UI):

```bash
clara simplify --lang ru --text "Плата вносится не позднее 10 числа месяца."
clara easyread --lang ru --file уведомление.txt
```

A language pack (`clara/lang/<code>.py`) is pure data plus a syllable counter:

- readability coefficients — English: Flesch/Flesch-Kincaid; Russian: Oborneva;
  Spanish: Szigriszt-Pazos (INFLESZ); German: Amstad; French: Kandel-Moles,
- month names and negation/obligation/condition words for fact extraction,
- the word alphabet and stopwords for tokenizing and pictogram keywords,
- the ARASAAC pictogram locale and an optional simplification note.

Adding a language is one self-contained file plus a line in
`clara/lang/__init__.py` — the core never changes.

> **Honest gap:** only English ships a *grade-level* metric. The other packs
> ship a validated *reading-ease* metric but no grade formula (no widely-agreed
> coefficient set), so `flesch_kincaid_grade` is reported as `null` rather than a
> fabricated number. A pull request with a validated formula is welcome.

---

## Roadmap

Done so far (below) — and the forward plan lives in [ROADMAP.md](ROADMAP.md):
known false positives in the faithfulness checker (number words, negation
pairs), long-document chunking, OCR, pluggable symbol sets, UI localization,
and validation with target readers.

- [x] Core: simplify → verify → score, provider-agnostic, CLI, tests
- [x] Reference UI: source ↔ simplified side by side, drift highlighted, approve
      (zero-dependency dev server; a full Next.js app is a later evolution)
- [x] Easy Read: one idea per line, pluggable symbols (ARASAAC / Mulberry),
      reviewer-chosen pictograms
- [x] Accessible output: semantic HTML (always) + tagged PDF/UA via WeasyPrint
- [x] Ingestion: text / HTML / URL (stdlib) + PDF / DOCX (optional `[ingest]`),
      scanned-PDF OCR (optional `[ocr]`), with headings/lists preserved through export
- [x] LLM-based semantic faithfulness check (opt-in, on top of deterministic)
- [x] Language packs: English + Russian (add one in `clara/lang/`)
- [x] Review workflow: versions, comments, status sign-off; optional multi-user
      auth with roles (approve = admin/assigned validator), assignment, login
      rate-limiting, session pruning

---

## Contributing

Issues and PRs welcome — especially language packs and real-world documents that
break the faithfulness check (those are gold). If you work with people who use
Easy Read or Plain Language, your review is worth more than any metric here.

## License

MIT — see [LICENSE](LICENSE).
