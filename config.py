"""
Configuration for the Expense Audit System.
All tunable settings live here — nothing else in the codebase should hardcode
paths, model names, or thresholds directly.
"""

# ── Models ──
VISION_MODEL    = "qwen2.5vl:7b"    # used for Extractor / Receipt Extractor (image input)
REASONING_MODEL = "deepseek-r1:8b"  # used for Auditor pairing decisions (text reasoning)

# ── Folder layout ──
INBOX_FOLDER          = "inbox"     # batch mode: inbox/<report_name>/{report,receipts}/
OUTPUT_FOLDER         = "output"    # batch mode: output/<report_name>/...
LOGS_FOLDER           = "logs"
LEGACY_REPORT_FOLDER  = "report"    # single-report mode (backward compatible)
LEGACY_RECEIPT_FOLDER = "receipts"  # single-report mode (backward compatible)

REPORT_CACHE_FILENAME   = "report_data.json"
RECEIPTS_CACHE_FILENAME = "receipts_data.json"
AUDIT_REPORT_FILENAME   = "expense_audit_report.md"
POLICY_FILENAME         = "policy.md"            # corporate policy rules (optional)
DAILY_SUMMARY_PREFIX    = "_daily_summary"        # consolidated batch report prefix

# ── PDF conversion (Windows-only path, per current deployment target) ──
POPPLER_PATH = r"C:\poppler\Library\bin"

# ── Ollama call behavior ──
OLLAMA_NUM_CTX     = 16384  # context window for all calls
OLLAMA_NUM_PREDICT = -1     # -1 = no cap; prevents mid-response truncation on long JSON output

# Retry behavior for Ollama calls (model busy, connection hiccup, etc.)
RETRY_MAX_ATTEMPTS   = 3
RETRY_BASE_DELAY_SEC = 2     # exponential backoff: 2s, 4s, 8s between attempts

# ── Data quality / confidence thresholds ──
# If more than this fraction of expected fields on a document come back as
# null or "UNREADABLE", the document is auto-flagged for human review
# regardless of whether amounts happen to match — a high UNREADABLE rate
# usually means the underlying image/scan quality is poor and the extraction
# itself can't be trusted, even if some fields look fine.
LOW_CONFIDENCE_THRESHOLD = 0.30

# ── Tier 1 deterministic matching ──
AMOUNT_MATCH_TOLERANCE = 0.01  # dollars; how close two amounts must be to count as "equal"

# ── Supported file types ──
SUPPORTED_REPORT_EXTENSIONS  = (".jpg", ".jpeg", ".png")
SUPPORTED_RECEIPT_EXTENSIONS = (".pdf", ".jpg", ".jpeg", ".png", ".bmp", ".webp")
