"""
Consolidated daily summary — a single roll-up report across all expense
reports processed in one batch run, written at the inbox level.
"""

from datetime import datetime
from pathlib import Path

from config import DAILY_SUMMARY_PREFIX
from parsing_utils import parse_amount


VERDICT_ICON = {
    "APPROVED": "✅",
    "REJECTED": "❌",
    "FLAG FOR REVIEW": "⚠️",
    "FAILED": "🛑",
}


def write_daily_summary(inbox_dir: Path, outcomes: list, failures: list, total_elapsed: float) -> Path:
    """
    Write a consolidated Markdown summary of the whole batch to the inbox level.

    outcomes: list of dicts from process_one_report (report_name, verdict, etc.)
    failures: list of dicts {report_name, error} for reports that raised
    Returns the path to the written summary file.
    """
    timestamp = datetime.now()
    date_str = timestamp.strftime("%Y-%m-%d")
    file_stamp = timestamp.strftime("%Y%m%d_%H%M%S")

    counts = {"APPROVED": 0, "REJECTED": 0, "FLAG FOR REVIEW": 0, "FAILED": len(failures)}
    for o in outcomes:
        v = o.get("verdict", "UNKNOWN")
        if v in counts:
            counts[v] += 1

    total_processed = len(outcomes) + len(failures)

    lines = []
    lines.append(f"# Daily Expense Audit Summary — {date_str}")
    lines.append("")
    lines.append(f"_Generated {timestamp.strftime('%Y-%m-%d %H:%M:%S')} · "
                 f"{total_processed} report(s) processed in {total_elapsed/60:.1f} min_")
    lines.append("")

    # ── Headline counts ──
    lines.append("## Summary")
    lines.append("")
    lines.append(f"- ✅ Approved: **{counts['APPROVED']}**")
    lines.append(f"- ⚠️ Flagged for review: **{counts['FLAG FOR REVIEW']}**")
    # The current verdict model never auto-rejects (a human reviews every
    # flagged report). The Rejected line only appears if a REJECTED verdict
    # somehow occurs, for forward-compatibility.
    if counts["REJECTED"]:
        lines.append(f"- ❌ Rejected: **{counts['REJECTED']}**")
    if counts["FAILED"]:
        lines.append(f"- 🛑 Failed to process: **{counts['FAILED']}**")
    lines.append("")

    # ── Per-report table ──
    lines.append("## Reports")
    lines.append("")
    lines.append("| Expense | Submitter | Total Claimed | Verdict | Time |")
    lines.append("|---------|-----------|---------------|---------|------|")

    for o in outcomes:
        verdict = o.get("verdict", "UNKNOWN")
        icon = VERDICT_ICON.get(verdict, "")
        total = parse_amount(o.get("total_claimed"))
        total_str = f"${total:.2f}" if total is not None else "—"
        submitter = o.get("submitter") or "—"
        elapsed = o.get("elapsed", 0)
        lines.append(f"| {o.get('report_name')} | {submitter} | {total_str} | "
                     f"{icon} {verdict} | {elapsed:.0f}s |")

    for f in failures:
        lines.append(f"| {f.get('report_name')} | — | — | 🛑 FAILED | — |")

    lines.append("")

    # ── Action-needed section (everything not cleanly approved) ──
    needs_attention = [o for o in outcomes if o.get("verdict") != "APPROVED"]
    if needs_attention or failures:
        lines.append("## Needs Attention")
        lines.append("")
        for o in needs_attention:
            lines.append(f"- **{o.get('report_name')}** — {o.get('verdict')} "
                         f"(see `{o.get('report_name')}/expense_audit_report.md`)")
        for f in failures:
            lines.append(f"- **{f.get('report_name')}** — FAILED to process: {f.get('error')}")
        lines.append("")
    else:
        lines.append("## Needs Attention")
        lines.append("")
        lines.append("None — all reports approved cleanly.")
        lines.append("")

    summary_path = inbox_dir / f"{DAILY_SUMMARY_PREFIX}_{file_stamp}.md"
    summary_path.write_text("\n".join(lines), encoding="utf-8")
    return summary_path
