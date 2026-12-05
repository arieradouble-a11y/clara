# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project aims to
follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

The PyPI distribution is **`clara-plain`** (the name `clara` was taken); the
import package and CLI command stay `clara`.

## [Unreleased]

### Added
- **Deterministic guardrail & self-healing simplify (`clara/guardrail.py`):**
  `guard()` with structured `Finding` codes (`unit_mismatch`, `dropped_quantity`,
  `dropped_date`, `relation_changed`, `negation_loss`, …), `pass`/`review`/`fail`
  verdicts, `strict=True` mode, `guarded_simplify()` targeted repair loop,
  `POST /guard`, and CI-friendly `clara guard` (exit codes `0`/`1`/`2`).
- **Multilingual unit & measurement verification:** detects medical dosage swaps
  (`mg`↔`ml`, `mcg`↔`mg`), legal deadline shifts (`business days`↔`calendar days`,
  `hours`↔`days`), and temperature flips (`°C`↔`°F`), plus RU/EU decimal commas,
  trailing currencies, Cyrillic/hyphenated IDs (`Форма 27А`, `145-ФЗ`), negative
  numbers, and oblique Russian number words. Guarded by a 65-case offline
  benchmark (`scripts/eval_benchmark.py`, `eval/benchmark.json`).
- **Local PII & requisite redaction (`clara/pii.py`):** offline `redact()`,
  `restore()`, `private_simplify()`, `POST /redact`, and `clara redact` covering
  email, phone, Luhn-checked cards, mod-97 IBANs, RU INN/KPP/BIK/OGRN/SNILS/
  passport/20-digit accounts, and US SSNs.
- **TypeScript/npm packages (`@clara-a11y/core` & `@clara-a11y/react`):**
  zero-runtime-dependency TypeScript port of `delivery` + `docview`,
  `LiveDeliveryController`, React `useAccessibleDelivery` hook &
  `<AccessibleAnswer />` component, cross-language byte-for-byte parity tests
  (`tests/test_a11y_parity.py`), and a zero-backend interactive demo
  (`docs/demo/index.html`) with GitHub Pages deployment.
- **Browser extension offline Document View:** right-click → "Read as document
  (Clara, offline)" works on any page without a Clara backend using pure DOM
  construction (CSP / Trusted Types safe).
- **Zero-dependency stdio MCP server (`clara mcp`):** exposes `clara_guard`,
  `clara_redact`, `clara_action_plan`, and `clara_to_document` over JSON-RPC 2.0.
- **Distribution & CI:** reusable `action.yml` GitHub Action for PR/CI rewrite
  verification, `.github/workflows/pages.yml`, `.github/workflows/release-npm.yml`,
  GitHub Release artifact upload in `release.yml`, and `docs/releasing.md`.
- **Shared service layer & security hardening:** unified `api/main.py` and
  `web/serve.py` behind `clara/service.py`; blocked SSRF/`file://` in `ingest.py`
  and PDF export; blocked pictogram cache path traversal; added optional
  `CLARA_API_KEY` + `CLARA_RATE_LIMIT_RPM`; added LLM HTTP retry/pooling and
  fixed Next.js proxy query-string forwarding.
- **Source-linked action plans (RU/EN):** `/plan` on both Python servers and
  Next.js, document upload, exact source passages, honest unrecognized coverage,
  and standalone HTML export. Offline, extractive rules; no model required.
- **Relation checks:** `/relations` and `faithfulness.relations` compare unique
  actor/action pairs for changed amounts, deadlines, conditions, submitted
  material and modality, with unmatched evidence exposed for manual review.
  Includes a regression set for swaps that preserve the global fact inventory.
- **Voice mode (reference UI):** dictate a question on the Ask tab (Web Speech
  STT with per-language BCP-47 mapping; the mic hides where unsupported) and
  read any result aloud — whole simplified outputs, whole Easy Read answers, or
  line by line. Zero dependencies; works on the public demo.
- **Browser extension (`extension/`, MV3, en/ru):** right-click → "Simplify
  with Clara" on any page — including ChatGPT/Claude/Gemini web UIs — showing an
  accessible overlay with the simplified text, read-aloud, and the faithfulness
  warning; toolbar popup for pasted text; options for server/language/level.
  On-demand injection only; localhost server by default (privacy).
- **Russian validation package (docs/ru/):** the Easy Read validation protocol
  adapted to the Russian context (терминология ясного языка, КПИ ООН / ФЗ-181 /
  152-ФЗ, ландшафт организаций — ВОИ, ВОРДИ, профильные НКО, проект «Перевод
  на ясный и простой языки в России», финансирование через гранты) plus a
  ready-to-send partner outreach letter bundling three asks: validation
  sessions, AI-barriers research, and feedback on the accessibility profile
  draft.
- **Pictogram prompt builder (Ask tab):** AAC-style input in the reference UI —
  a symbol board (six categories of core vocabulary, labels in en/ru/es/de/fr,
  pictures from the pluggable symbol sets; offline with Mulberry) composes a
  telegraphic question by tapping; an AAC-aware system prompt has the model
  interpret it; the answer returns as Easy Read lines with pictograms and
  per-line read-aloud. New endpoints `GET /board` and `POST /ask` on both
  servers; `ask()` in `clara/easyread.py`.
- **Accessibility profile (draft spec v0.1):** a small portable JSON document
  where a person states their needs for AI answers once — reading level,
  sentence length, formatting, verification. Spec + JSON Schema in `docs/`;
  dependency-free reference implementation in `clara/profile.py`; CLI
  (`clara profile example|check|render` — render produces instructions to paste
  into any chat client); clara-proxy applies a standing profile
  (`CLARA_PROFILE=file.json`) or a per-request one (`clara.profile`), enforces
  the reading fields via the verified simplify pass, reports `profile_applied`,
  and fails loudly on a broken profile file.
- **clara-proxy — LLM accessibility layer:** an OpenAI-compatible endpoint
  (`POST /v1/chat/completions`, `GET /v1/models`) that sits between any chat
  client and any provider. Answers are simplified to a chosen reading level
  (selected via the model name: `clara-plain` / `clara-easy-read` /
  `clara-grade-N`, or `CLARA_PROXY_*` env) and fact-checked deterministically
  before the person sees them; lost facts append a localized plain-language
  warning, and a `clara` extension block carries the report plus the original
  answer. Streaming is emulated. Providers gained a native multi-turn `chat()`.
- **Ingestion:** OCR for scanned PDFs behind the `[ocr]` extra (ocrmypdf /
  tesseract), with `--ocr auto|force|off` and honest degradation when the extra
  is absent.
- **Structure preservation:** headings and lists from HTML/DOCX are carried
  through simplification into the exported HTML/PDF (`h2`/`h3`, `ul`/`ol`) via a
  `Block` model, instead of flattening to paragraphs.
- **Semantic check second opinion:** the LLM faithfulness check can run on an
  independent provider (`CLARA_CHECK_PROVIDER` / `--check-provider`) so a model
  never grades its own rewrite.
- **Pluggable symbol sets:** a `SymbolProvider` interface with ARASAAC (default,
  CC BY-NC-SA) and Mulberry Symbols (CC BY-SA, commercial-compatible), selected
  with `CLARA_SYMBOLS` / `--symbols`.
- **Reviewer picks the pictogram:** each Easy Read line's picture is a button
  that opens a symbol search (`/pictograms/search`); the choice flows into the
  export and the saved review.
- **Smarter keyword choice:** pictogram candidates rank likely nouns/verbs above
  generic modifiers (per-pack `soft_stopwords` + `keyword_rank`).
- **Review workflow hardening:** roles (approve/reject = admin or assigned
  validator), per-review assignment, login rate-limiting, and session pruning.
- **UI localization:** en/ru/es/de/fr across both the reference UI and the Next
  app, from one shared catalog served at `/i18n`.
- **Accessibility:** WCAG 2.2 AA self-audit of the reference UI and a stated
  conformance level (`ACCESSIBILITY.md`).
- **Docs:** `docs/validation-protocol.md` — the Easy Read validation method
  (execution requires a partner organisation and is not yet done).

### Fixed
- Faithfulness false positives on spelled-out numbers and re-expressed negations.
- Changed identifier suffixes (`Form 27A` vs `27B`) are now caught as a hard fact
  rather than passing silently.
- Long documents are chunked so they are not truncated mid-document.

### Notes
- Clara remains **assistive, not authoritative**: the design assumes a human
  signs off, and Easy Read output is not yet validated with target readers.
