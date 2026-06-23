"""
Structured JSON logging for the Expense Audit System.

Each run produces a single .jsonl file (one JSON object per line) in logs/,
named by timestamp. This is intentionally simple — no external logging
framework — but gives you:
  - A queryable, greppable record of every run, every document, every error
  - Timestamps and elapsed-time tracking per event
  - A clean separation between human-readable terminal output (print statements,
    unchanged from before) and machine-readable audit trail (this file)

Each line looks like:
  {"timestamp": "2026-06-21T19:45:03", "event": "report_processed", "data": {...}}

To review a day's runs:
  cat logs/*.jsonl | jq 'select(.event == "report_failed")'
"""

import json
import time
from datetime import datetime
from pathlib import Path


class RunLogger:
    """Writes structured JSON-lines log entries for one batch run."""

    def __init__(self, logs_dir: Path):
        logs_dir.mkdir(exist_ok=True, parents=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.log_path = logs_dir / f"run_{timestamp}.jsonl"
        self._file = open(self.log_path, "a", encoding="utf-8")
        self._start_time = time.time()

    def log_event(self, event: str, data: dict | None = None):
        """Write one structured log line. Never raises — logging failures
        should never crash the actual pipeline."""
        entry = {
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "elapsed_seconds": round(time.time() - self._start_time, 2),
            "event": event,
            "data": data or {},
        }
        try:
            self._file.write(json.dumps(entry) + "\n")
            self._file.flush()
        except Exception:
            # Logging must never be the reason the pipeline crashes.
            pass

    def log_retry(self, function_name: str, attempt: int, max_attempts: int, error: str, delay: float):
        self.log_event("retry", {
            "function": function_name,
            "attempt": attempt,
            "max_attempts": max_attempts,
            "error": error,
            "delay_seconds": delay,
        })

    def log_extraction_quality(self, document_name: str, document_type: str,
                                 total_fields: int, unreadable_fields: int, flagged: bool):
        self.log_event("extraction_quality", {
            "document": document_name,
            "document_type": document_type,
            "total_fields": total_fields,
            "unreadable_fields": unreadable_fields,
            "unreadable_ratio": round(unreadable_fields / total_fields, 3) if total_fields else 0,
            "flagged_for_review": flagged,
        })

    def close(self):
        try:
            self._file.close()
        except Exception:
            pass
