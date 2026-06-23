# Local Multi-Agent Expense Audit System

A fully local, multi-agent system that audits expense reports against their supporting receipts using vision and reasoning models running entirely on-device via [Ollama](https://ollama.com). No cloud APIs, no data leaving the machine — appropriate for the financial and personal data expense reports contain.

Given an expense report and a folder of receipts, the system extracts the data from each, figures out which receipt supports which line item, checks whether the amounts reconcile, enforces configurable corporate policy rules, and produces an audit verdict: **APPROVED** or **FLAG FOR REVIEW**.

---

## Why this exists

Expense auditing is a real, well-funded enterprise software category (SAP Concur, AppZen, Ramp, and others). Those platforms are cloud-hosted SaaS. This project explores the same core problem with a deliberately different architectural constraint: **100% local execution**, for organizations where data residency or regulatory requirements make sending financial documents to third-party APIs a non-starter.

It is a working prototype, not a production replacement for those platforms — but the core pipeline (vision extraction → pairing → reconciliation → policy enforcement) is the same shape, built and validated end-to-end.

---

## How it works

```
  Expense report image + receipts (PDF/image)
                  │
        ┌─────────▼─────────┐
        │  Agent 1: Extractor│   reads the report  (qwen2.5vl, vision)
        └─────────┬─────────┘
        ┌─────────▼─────────┐
        │ Agent 2: Receipt   │   reads each receipt (qwen2.5vl, vision)
        │       Extractor    │
        └─────────┬─────────┘
        ┌─────────▼─────────┐
        │  Pairing (2-tier)  │
        │  • Tier 1: exact    │   instant, deterministic Python
        │    amount+date / vendor
        │  • Tier 2: reasoning│   only for ambiguous items (deepseek-r1)
        └─────────┬─────────┘
        ┌─────────▼─────────┐
        │  Agent 3: Auditor  │   amount reconciliation + policy + verdict
        └─────────┬─────────┘   (deterministic; LLM writes prose only)
                  │
     Individual audit report  +  consolidated daily summary
```

### Key design decisions

- **Two models, two jobs.** A vision model (`qwen2.5vl:7b`) reads images; a reasoning model (`deepseek-r1:8b`) handles the harder pairing judgments. Different tools for OCR-style extraction vs. human-auditor-style reasoning.
- **Two-tier matching for speed.** Most line items match exactly by amount and date — these resolve instantly in pure Python with no model call. Only genuinely ambiguous items (date ranges, vendor-name traps, same-day collisions) fall through to the slower reasoning model. Runtime scales with the number of *hard* cases, not the total.
- **LLMs never compute dollar figures.** All amount comparisons and the final verdict are deterministic Python. The reasoning model only decides pairings and writes prose commentary — it is never asked to state or recompute a number. This structurally prevents a class of hallucination error.
- **Nothing auto-rejects.** A human is the backstop. Only fully clean reports are auto-approved; anything questionable (amount mismatch, missing receipt, policy violation, or low-confidence OCR) is flagged for human review.

---

## Features

- **Batch processing** — drop many reports in `inbox/`, get an audit per report plus one consolidated daily summary
- **Configurable corporate policy** (`policy.md`) — per-category dollar caps (checked deterministically) plus free-form rules in plain English (interpreted by the reasoning model)
- **Handwritten tip handling** — reads handwritten tip/total amounts added to printed restaurant receipts
- **Low-confidence flagging** — documents with too many unreadable fields are auto-flagged regardless of amount matching
- **Resilience** — retry-with-backoff on model calls, per-report failure isolation (one bad document doesn't stop the batch)
- **Structured logging** — every run writes a queryable JSON-lines audit trail
- **Caching** — extraction results are cached so re-runs skip the slow vision step

---

## Quick start

### Prerequisites

- [Ollama](https://ollama.com) 0.30.10+
- Python 3.10+
- [Poppler](https://github.com/oschwartz10612/poppler-windows/releases) (for PDF receipts on Windows)

### Setup

```bash
# Pull the models
ollama pull qwen2.5vl:7b
ollama pull deepseek-r1:8b

# Install Python dependencies
pip install -r requirements.txt
```

Edit `config.py` to set `POPPLER_PATH` for your machine, and edit `policy.md` with your organization's rules.

### Folder layout

```
inbox/
├── Expense 123/
│     ├── report/expense_report.jpg
│     └── receipts/receipt1.pdf, receipt2.pdf, ...
├── Expense 456/
│     └── ...
```

### Run

```bash
# Process a single report (good for a first test)
python expense_audit.py --only "Expense 123"

# Process every report in inbox/
python expense_audit.py

# Force re-extraction, ignoring cache
python expense_audit.py --fresh
```

### Outputs

| Output | Location |
|---|---|
| Individual audit per report | `inbox/<name>/expense_audit_report.md` |
| Consolidated daily summary | `inbox/_daily_summary_<timestamp>.md` |
| Structured run log | `logs/run_<timestamp>.jsonl` |
| Cached extraction data | `output/<name>/*.json` |

---

## Configuration

All settings live in `config.py`:

| Setting | Default | Purpose |
|---|---|---|
| `VISION_MODEL` | `qwen2.5vl:7b` | Model for reading images |
| `REASONING_MODEL` | `deepseek-r1:8b` | Model for ambiguous pairing + commentary |
| `LOW_CONFIDENCE_THRESHOLD` | `0.30` | Unreadable-field ratio that triggers a review flag |
| `RETRY_MAX_ATTEMPTS` | `3` | Model-call retry attempts |
| `AMOUNT_MATCH_TOLERANCE` | `0.01` | Dollar tolerance for amount equality |

Policy rules live in `policy.md` — a structured caps section plus free-form notes.

---

## Architecture

The system is organized into focused, single-responsibility modules:

| Module | Responsibility |
|---|---|
| `expense_audit.py` | Entry point; batch loop; per-report failure isolation |
| `config.py` | All settings (models, paths, thresholds, retry behavior) |
| `pipeline.py` | Processes one report end-to-end |
| `extraction_agents.py` | Vision extraction (report + receipts) with confidence scoring |
| `matching.py` | Two-tier pairing + amount reconciliation |
| `auditor.py` | Verdict logic + report rendering |
| `policy.py` | Corporate policy parsing and enforcement |
| `daily_summary.py` | Consolidated batch summary |
| `ollama_client.py` | All model calls, wrapped with retry/backoff |
| `parsing_utils.py` | JSON / amount / date parsing (pure functions) |
| `pdf_utils.py` | PDF → image conversion |
| `file_utils.py` | File discovery and caching |
| `logging_utils.py` | Structured JSON-lines logging |

---

## Known limitations

This is an honest prototype, not a finished enterprise product:

- **Performance is hardware-bound.** On a 4 GB consumer GPU the models spill to CPU, making a multi-item report take tens of minutes. An 8 GB+ GPU (models fit fully on-GPU) is expected to reduce this by roughly an order of magnitude with no code changes.
- **Sequential processing** — no parallelism yet.
- **Single-currency, single-language** — tested on US-format receipts.
- **Amount-matching depth** — reconciles totals and tip-inclusive combinations; does not yet do cross-report duplicate detection or fraud-pattern analysis.

---

## Development notes

The build journey — model selection, hallucination mitigation, the pairing-logic evolution from brittle heuristics to a hybrid deterministic/LLM approach, and the production-hardening pass — is documented in [`docs/`](docs/) (if included).

---

## License

See [LICENSE](LICENSE).

---

*Built as a hands-on exploration of local multi-agent systems for document-heavy enterprise workflows.*
