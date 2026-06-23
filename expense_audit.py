"""
Expense Report Multi-Agent Audit System (Hardened)
====================================================
Folder structure (batch mode — process many reports at once):

  ExpenseReportApproval/
  ├── expense_audit.py
  ├── config.py                         ← all settings live here
  ├── inbox/
  │     ├── report_001/
  │     │     ├── report/expense_report.jpg
  │     │     └── receipts/*.pdf,*.jpg
  │     ├── report_002/
  │     │     └── ...
  ├── logs/                             ← structured JSON logs, one file per run
  └── output/
        ├── report_001/
        │     ├── expense_audit_report.md
        │     ├── report_data.json
        │     └── receipts_data.json
        └── report_002/...

Usage:
  py.exe expense_audit.py                   ← process every report folder in inbox/
  py.exe expense_audit.py --fresh           ← force re-extraction, ignore all caches
  py.exe expense_audit.py --only report_003 ← process a single report folder by name

Single-report mode (backward compatible with earlier versions):
  If inbox/ doesn't exist but report/ and receipts/ do (old layout), the script
  falls back to processing that single pair, same as before.

Design principles applied in this version (see CHANGELOG.md for what changed and why):
  - Every Ollama call is retried with exponential backoff before failing
  - A failure on one report does NOT stop the batch — it's logged and skipped
  - All structured data (extraction, pairing, errors) is logged to logs/*.jsonl
  - Low-confidence extractions (too many UNREADABLE/null fields) are auto-flagged
    for human review, independent of amount-matching results
  - Configuration lives in config.py, not scattered through the code
"""

import sys
import time
from pathlib import Path

from config import (
    INBOX_FOLDER, OUTPUT_FOLDER, LOGS_FOLDER,
    LEGACY_REPORT_FOLDER, LEGACY_RECEIPT_FOLDER,
)
from logging_utils import RunLogger
from pipeline import process_one_report
from policy import load_policy
from daily_summary import write_daily_summary


def discover_report_folders(base_dir: Path) -> list:
    """
    Find report folders to process. Two modes:
      1. Batch mode: inbox/<report_name>/{report,receipts}/ for each subfolder
      2. Legacy single-report mode: report/ and receipts/ directly under base_dir
    Returns a list of folder paths, each expected to contain report/ and receipts/.
    """
    inbox = base_dir / INBOX_FOLDER

    if inbox.exists():
        candidates = sorted([d for d in inbox.iterdir() if d.is_dir()])
        valid = [d for d in candidates if (d / "report").exists() and (d / "receipts").exists()]
        skipped = [d for d in candidates if d not in valid]
        if skipped:
            print(f"⚠️  Skipping {len(skipped)} folder(s) in inbox/ missing report/ or receipts/ subfolders: "
                  f"{[d.name for d in skipped]}")
        return valid

    # Legacy fallback: single report/ + receipts/ at the top level
    legacy_report = base_dir / LEGACY_REPORT_FOLDER
    legacy_receipts = base_dir / LEGACY_RECEIPT_FOLDER
    if legacy_report.exists() and legacy_receipts.exists():
        print("ℹ️  No inbox/ folder found — using legacy single-report mode "
              f"({LEGACY_REPORT_FOLDER}/ and {LEGACY_RECEIPT_FOLDER}/ directly).")
        return [base_dir]

    return []


def main():
    base_dir = Path(__file__).parent
    args = sys.argv[1:]

    force_fresh = "--fresh" in args
    only_filter = None
    if "--only" in args:
        idx = args.index("--only")
        if idx + 1 < len(args):
            only_filter = args[idx + 1]
        else:
            print("❌ --only requires a report folder name, e.g. --only report_003")
            sys.exit(1)

    (base_dir / LOGS_FOLDER).mkdir(exist_ok=True)
    (base_dir / OUTPUT_FOLDER).mkdir(exist_ok=True)

    run_logger = RunLogger(base_dir / LOGS_FOLDER)
    run_logger.log_event("batch_start", {"force_fresh": force_fresh, "only_filter": only_filter})

    # Load corporate policy (if policy.md exists). Empty/missing = no policy enforcement.
    policy = load_policy(base_dir)
    if policy.get("present"):
        cap_count = len(policy.get("caps", {}))
        has_notes = bool(policy.get("notes", "").strip())
        print(f"📋 Policy loaded: {cap_count} structured cap(s)"
              + (", plus free-form policy notes" if has_notes else ""))
        run_logger.log_event("policy_loaded", {"cap_count": cap_count, "has_notes": has_notes})
    else:
        print("ℹ️  No policy.md found — running without corporate policy enforcement.")

    report_folders = discover_report_folders(base_dir)

    if only_filter:
        report_folders = [f for f in report_folders if f.name == only_filter]
        if not report_folders:
            print(f"❌ No report folder named '{only_filter}' found.")
            run_logger.log_event("batch_end", {"status": "error", "reason": "only_filter_not_found"})
            sys.exit(1)

    if not report_folders:
        print(f"❌ No reports to process. Expected either:")
        print(f"   - {INBOX_FOLDER}/<name>/report/ + {INBOX_FOLDER}/<name>/receipts/, or")
        print(f"   - {LEGACY_REPORT_FOLDER}/ + {LEGACY_RECEIPT_FOLDER}/ at the top level")
        run_logger.log_event("batch_end", {"status": "error", "reason": "no_reports_found"})
        sys.exit(1)

    print("=" * 60)
    print(f"   EXPENSE AUDIT BATCH — {len(report_folders)} report(s) to process")
    print("=" * 60)

    batch_start = time.time()
    results = {"approved": 0, "rejected": 0, "flagged": 0, "failed": 0}
    outcomes = []   # successful per-report results, for the consolidated summary
    failures = []   # reports that raised, for the consolidated summary

    for i, folder in enumerate(report_folders, 1):
        print(f"\n{'─' * 60}")
        print(f"[{i}/{len(report_folders)}] Processing: {folder.name}")
        print("─" * 60)

        is_legacy = (folder == base_dir and not (base_dir / INBOX_FOLDER).exists())
        output_dir = (base_dir / OUTPUT_FOLDER / folder.name) if not is_legacy else base_dir

        try:
            outcome = process_one_report(
                report_folder_path=folder,
                output_dir=output_dir,
                force_fresh=force_fresh,
                run_logger=run_logger,
                legacy_mode=is_legacy,
                policy=policy,
            )
            outcomes.append(outcome)
            verdict = outcome.get("verdict", "UNKNOWN")
            if verdict == "APPROVED":
                results["approved"] += 1
            elif verdict == "REJECTED":
                results["rejected"] += 1
            elif verdict == "FLAG FOR REVIEW":
                results["flagged"] += 1
            print(f"   ✅ Done — verdict: {verdict} ({outcome.get('elapsed', 0):.1f}s)")

        except Exception as e:
            results["failed"] += 1
            failures.append({"report_name": folder.name, "error": str(e)})
            print(f"   ❌ FAILED — {folder.name}: {e}")
            run_logger.log_event("report_failed", {
                "report_folder": folder.name,
                "error": str(e),
                "error_type": type(e).__name__,
            })
            # Deliberately continue to the next report rather than aborting
            # the whole batch — one bad document should not block the rest.
            continue

    total_elapsed = time.time() - batch_start
    mins, secs = divmod(total_elapsed, 60)

    # Write the consolidated daily summary at the inbox level (or base dir in
    # legacy mode, where there is no inbox/).
    summary_location = (base_dir / INBOX_FOLDER) if (base_dir / INBOX_FOLDER).exists() else base_dir
    try:
        summary_path = write_daily_summary(summary_location, outcomes, failures, total_elapsed)
        print(f"\n📄 Consolidated summary: {summary_path}")
        run_logger.log_event("daily_summary_written", {"path": str(summary_path)})
    except Exception as e:
        print(f"\n⚠️  Could not write consolidated summary: {e}")
        run_logger.log_event("daily_summary_failed", {"error": str(e)})

    print("\n" + "=" * 60)
    print("   BATCH COMPLETE")
    print("=" * 60)
    print(f"  Approved      : {results['approved']}")
    print(f"  Rejected      : {results['rejected']}")
    print(f"  Flagged       : {results['flagged']}")
    print(f"  Failed        : {results['failed']}")
    print(f"  Total time    : {int(mins)}m {secs:.1f}s")
    print(f"  Logs          : {base_dir / LOGS_FOLDER}")
    print("=" * 60)

    run_logger.log_event("batch_end", {"status": "complete", "results": results, "elapsed_seconds": total_elapsed})
    run_logger.close()


if __name__ == "__main__":
    main()
