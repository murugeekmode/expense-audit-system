"""
Single-report processing pipeline. Called once per report folder by the batch
orchestrator in expense_audit.py. Isolated here so a failure in one report's
processing raises a clean exception the caller can catch, log, and skip —
rather than the whole batch dying.
"""

import shutil
import tempfile
import time
from datetime import datetime
from pathlib import Path

from config import (
    VISION_MODEL, REPORT_CACHE_FILENAME, RECEIPTS_CACHE_FILENAME, AUDIT_REPORT_FILENAME,
)
from file_utils import find_expense_report, find_receipts, save_cache, load_cache
from pdf_utils import resolve_attachments
from extraction_agents import extractor_agent, receipt_extractor_agent
from auditor import auditor_agent


def process_one_report(report_folder_path: Path, output_dir: Path, force_fresh: bool,
                        run_logger, legacy_mode: bool = False, policy: dict = None) -> dict:
    """
    Process a single report: locate files, extract (or load from cache),
    audit, and save results to output_dir.

    report_folder_path: folder containing report/ and receipts/ subfolders
    output_dir: where to save expense_audit_report.md and cache JSON files
    legacy_mode: if True, report/ and receipts/ are siblings of report_folder_path
                 rather than children of it (backward-compat with single-report layout)

    Returns {"verdict": str, "elapsed": float}. Raises on unrecoverable failure
    (caller is responsible for catching and logging).
    """
    report_start = time.time()
    report_name = report_folder_path.name if not legacy_mode else "report"

    output_dir.mkdir(parents=True, exist_ok=True)

    report_folder = report_folder_path / "report"
    receipt_folder = report_folder_path / "receipts"

    report_cache_path = output_dir / REPORT_CACHE_FILENAME
    receipts_cache_path = output_dir / RECEIPTS_CACHE_FILENAME

    expense_report = find_expense_report(report_folder)
    attachments = find_receipts(receipt_folder)

    print(f"  Report   : {Path(expense_report).name}")
    print(f"  Receipts : {[Path(a).name for a in attachments]}")

    report_data = None if force_fresh else load_cache(report_cache_path)
    attachment_data = None if force_fresh else load_cache(receipts_cache_path)

    if report_data is not None:
        print(f"  📦 Using cached report data (skipping Extractor)")
    if attachment_data is not None:
        print(f"  📦 Using cached receipt data (skipping Receipt Extractor)")

    tmp_dir = tempfile.mkdtemp(prefix="expense_audit_")
    skipped_attachments = []

    try:
        if report_data is None or attachment_data is None:
            resolved, skipped_attachments = resolve_attachments(attachments, tmp_dir)
            if skipped_attachments:
                run_logger.log_event("attachments_skipped", {
                    "report": report_name, "skipped": skipped_attachments,
                })

        if report_data is None:
            report_data = extractor_agent(expense_report, run_logger=run_logger)
            save_cache(report_cache_path, report_data)
            print(f"   💾 Saved {REPORT_CACHE_FILENAME}")

        if attachment_data is None:
            attachment_data = receipt_extractor_agent(resolved, run_logger=run_logger)
            save_cache(receipts_cache_path, attachment_data)
            print(f"   💾 Saved {RECEIPTS_CACHE_FILENAME}")

        final_report, verdict = auditor_agent(report_data, attachment_data, policy=policy, run_logger=run_logger)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    header = f"""---
Generated : {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
Report    : {Path(expense_report).name}
Receipts  : {", ".join(Path(a).name for a in attachments)}
Model     : {VISION_MODEL}
---

"""
    # Individual audit report goes INTO the expense folder itself (the inbox
    # subfolder), per requirement — so each expense carries its own audit.
    # Cache JSON stays in output_dir to keep the inbox folder clean of clutter.
    audit_path = report_folder_path / AUDIT_REPORT_FILENAME
    audit_path.write_text(header + final_report, encoding="utf-8")
    output_path = audit_path

    elapsed = time.time() - report_start

    run_logger.log_event("report_processed", {
        "report": report_name,
        "verdict": verdict,
        "elapsed_seconds": round(elapsed, 2),
        "output_path": str(output_path),
        "skipped_attachments": skipped_attachments,
    })

    print(f"   ✅ Report saved to: {output_path}")

    return {
        "report_name": report_name,
        "verdict": verdict,
        "elapsed": elapsed,
        "audit_path": str(audit_path),
        "submitter": report_data.get("submitter"),
        "total_claimed": report_data.get("total_claimed"),
    }
