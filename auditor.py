"""
Agent 3 (Auditor) — combines pairing (matching.py) and amount-matching
(matching.py) into row-by-row results, plus a narrative summary written by
the reasoning model (numbers-free, so it can't corrupt the computed data).

Also applies the low-confidence escalation rule: if the report or any matched
receipt was flagged low-confidence during extraction, the overall verdict is
forced to FLAG FOR REVIEW regardless of amount-matching results — a clean
amount match means nothing if the underlying OCR couldn't be trusted.
"""

from config import REASONING_MODEL
from ollama_client import call_text
from matching import llm_pair_items, amounts_match
from parsing_utils import parse_amount


def compute_audit(report_data: dict, attachment_data: list, policy: dict = None, run_logger=None) -> dict:
    """
    Pairing comes from llm_pair_items (Tier 1 deterministic + Tier 2 LLM
    reasoning). Amount matching and table rendering are deterministic Python —
    dollar figures can never be transposed or invented by an LLM.
    Returns a dict with row-by-row results and an overall verdict.

    If a policy dict is provided (from policy.load_policy), per-category dollar
    caps and free-form policy notes are checked; any violation escalates the
    verdict to FLAG FOR REVIEW (never auto-reject, never silent approve).
    """
    from policy import check_structured_caps, check_policy_notes

    paired_items = llm_pair_items(report_data, attachment_data, run_logger=run_logger)
    receipts_by_file = {r["_source_file"]: r for r in attachment_data}

    rows = []
    any_low_confidence = bool(report_data.get("_low_confidence"))

    for item in paired_items:
        receipt_file = item.get("_suggested_receipt_file")
        receipt = receipts_by_file.get(receipt_file) if receipt_file else None

        if receipt is None:
            rows.append({
                "description": item.get("description"),
                "report_vendor": item.get("vendor"),
                "report_amount": item.get("amount"),
                "matched_receipt_file": "NONE FOUND",
                "receipt_vendor": None,
                "receipt_amount": None,
                "match": False,
                "status": "Missing Receipt",
                "explanation": "No receipt could be matched to this line item",
            })
            continue

        if receipt.get("_low_confidence"):
            any_low_confidence = True

        is_match, explanation = amounts_match(item.get("amount"), receipt)
        rows.append({
            "description": item.get("description"),
            "report_vendor": item.get("vendor"),
            "report_amount": item.get("amount"),
            "matched_receipt_file": receipt_file,
            "receipt_vendor": receipt.get("vendor"),
            "receipt_amount": receipt.get("total"),
            "match": is_match,
            "status": "Approved" if is_match else "Mismatch",
            "explanation": explanation,
        })

    # ── Policy checks (hybrid: deterministic caps + LLM-interpreted notes) ──
    policy_violations = []
    if policy and policy.get("present"):
        line_items = report_data.get("line_items") or []
        policy_violations.extend(check_structured_caps(line_items, policy.get("caps", {})))
        policy_violations.extend(
            check_policy_notes(report_data, attachment_data, policy.get("notes", ""), run_logger=run_logger)
        )

    all_match = all(r["match"] for r in rows)
    has_mismatch = any(r["status"] == "Mismatch" for r in rows)
    has_policy_violation = len(policy_violations) > 0

    # Verdict model: nothing auto-rejects. A human is the backstop, so ANY
    # problem — amount mismatch, missing receipt, policy violation, or
    # low-confidence extraction — results in FLAG FOR REVIEW. Only a fully
    # clean report (all line items matched, no flags) is auto-APPROVED.
    # verdict_reason records WHY review was needed (the first applicable cause,
    # though multiple may apply — see the flags logged below for the full set).
    if all_match and not has_policy_violation and not any_low_confidence:
        verdict = "APPROVED"
        verdict_reason = "all_matched"
    else:
        verdict = "FLAG FOR REVIEW"
        if has_mismatch:
            verdict_reason = "amount_mismatch"
        elif any_low_confidence:
            verdict_reason = "low_confidence_extraction"
        elif has_policy_violation:
            verdict_reason = "policy_violation"
        else:
            verdict_reason = "missing_receipts"

    if run_logger:
        run_logger.log_event("audit_computed", {
            "verdict": verdict, "verdict_reason": verdict_reason,
            "low_confidence_flag": any_low_confidence,
            "policy_violation_count": len(policy_violations),
            "row_count": len(rows),
            "approved_count": sum(1 for r in rows if r["status"] == "Approved"),
            "mismatch_count": sum(1 for r in rows if r["status"] == "Mismatch"),
            "missing_count": sum(1 for r in rows if r["status"] == "Missing Receipt"),
        })

    return {"rows": rows, "verdict": verdict, "verdict_reason": verdict_reason,
            "low_confidence": any_low_confidence, "policy_violations": policy_violations}


def render_audit_table(rows: list) -> str:
    """Build the Markdown comparison table directly from computed data —
    no LLM formatting involved, so figures can never be transposed."""
    lines = [
        "| # | Description | Report Vendor | Report Amount | Matched Receipt File | Receipt Vendor | Receipt Amount | Match | Status |",
        "|---|-------------|---------------|--------------|----------------------|-----------------|----------------|-------|--------|",
    ]
    for i, r in enumerate(rows, 1):
        icon = "✅" if r["match"] else ("⚠️" if r["status"] == "Missing Receipt" else "❌")
        report_amt_parsed = parse_amount(r['report_amount'])
        report_amt = f"${report_amt_parsed:.2f}" if report_amt_parsed is not None else str(r['report_amount'])
        receipt_amt = r["receipt_amount"] if r["receipt_amount"] is not None else "—"
        lines.append(
            f"| {i} | {r['description']} | {r['report_vendor'] or '—'} | {report_amt} | "
            f"{r['matched_receipt_file']} | {r['receipt_vendor'] or '—'} | {receipt_amt} | {icon} | {r['status']} |"
        )
    return "\n".join(lines)


def auditor_agent(report_data: dict, attachment_data: list, policy: dict = None, run_logger=None) -> str:
    print("\n[Agent 3 — Auditor] Comparing report vs receipts...")

    audit = compute_audit(report_data, attachment_data, policy=policy, run_logger=run_logger)
    rows = audit["rows"]
    verdict = audit["verdict"]
    low_confidence = audit["low_confidence"]
    policy_violations = audit.get("policy_violations", [])

    print("   🔗 Pairing + matching results:")
    for r in rows:
        marker = "✅" if r["match"] else ("⚠️ " if r["status"] == "Missing Receipt" else "❌")
        print(f"      {marker} {r['description']} → {r['matched_receipt_file']} | {r['explanation']}")

    if low_confidence:
        print("   🚩 LOW CONFIDENCE EXTRACTION DETECTED — verdict forced to FLAG FOR REVIEW.")
    if policy_violations:
        print(f"   📋 {len(policy_violations)} POLICY VIOLATION(S) DETECTED:")
        for v in policy_violations:
            print(f"      • {v.get('detail') or v.get('rule')}")

    table_markdown = render_audit_table(rows)

    discrepancy_lines = [
        f"- **{r['description']}**: {r['explanation']}"
        for r in rows if r["status"] == "Mismatch"
    ]
    missing_lines = [
        f"- **{r['description']}** (claimed ${parse_amount(r['report_amount']):.2f})"
        for r in rows if r["status"] == "Missing Receipt"
    ]

    discrepancies_text = "\n".join(discrepancy_lines) if discrepancy_lines else "None found."
    missing_text = "\n".join(missing_lines) if missing_lines else "None."

    if policy_violations:
        policy_lines = []
        for v in policy_violations:
            if v.get("type") == "structured_cap":
                policy_lines.append(f"- **{v['description']}**: {v['detail']}")
            else:
                policy_lines.append(f"- **{v.get('rule')}**: {v.get('detail')}")
        policy_text = "\n".join(policy_lines)
    else:
        policy_text = "None found."

    summary_total = parse_amount(report_data.get("total_claimed"))
    summary_total_str = f"${summary_total:.2f}" if summary_total is not None else "Unknown"

    confidence_note = (
        "\n\n**⚠️ Low-confidence extraction detected**: one or more documents had a high rate of "
        "unreadable fields during OCR. This audit's pairing/matching results may be less reliable "
        "than usual — human review is required regardless of the amount-matching outcome below."
        if low_confidence else ""
    )

    prompt = f"""You are an expense report auditor writing the narrative portion of an
audit report. The line-by-line comparison has ALREADY been computed and verified by a
separate deterministic system — you must NOT recompute, restate, or alter any dollar
amounts, vendor names, or match/mismatch decisions. Your only job is to write clear,
professional prose for the "Auditor Notes" section, based on the facts given below.

FINAL VERDICT (already determined, do not change): {verdict}

CONFIRMED DISCREPANCIES:
{discrepancies_text}

CONFIRMED MISSING RECEIPTS:
{missing_text}

CONFIRMED POLICY VIOLATIONS:
{policy_text}

SUBMITTER: {report_data.get('submitter', 'Unknown')}
REPORT DATE: {report_data.get('report_date', 'Unknown')}

Write 2-4 sentences of professional auditor commentary for the "Auditor Notes" section
only. You may note patterns or suggest what the submitter should clarify, but do not
introduce any new dollar figures, vendor names, or claims not present in the data above.
Do not repeat the lists verbatim — synthesize, don't restate."""

    try:
        auditor_notes = call_text(prompt, model=REASONING_MODEL, run_logger=run_logger,
                                   context="auditor_notes").strip()
    except Exception as e:
        auditor_notes = ("(Auditor commentary could not be generated due to a model error. "
                          "The line-by-line results above are unaffected.)")
        if run_logger:
            run_logger.log_event("auditor_notes_failed", {"error": str(e)})

    print("   ✅ Audit complete.")

    report = f"""# Expense Audit Report

## Summary
- **Submitter:** {report_data.get('submitter', 'Unknown')}
- **Report Date:** {report_data.get('report_date', 'Unknown')}
- **Total Claimed:** {summary_total_str}
- **Number of Line Items:** {len(rows)}
- **Number of Receipts Provided:** {len(attachment_data)}{confidence_note}

## Line-by-Line Comparison

{table_markdown}

(✅ match, ❌ mismatch, ⚠️ missing receipt)

## Discrepancies Found
{discrepancies_text}

## Missing Receipts
{missing_text}

## Policy Violations
{policy_text}

## Auditor Notes
{auditor_notes}

## RECOMMENDATION: {verdict}

**Reasoning:** {len(rows) - len(discrepancy_lines) - len(missing_lines)} of {len(rows)} line items matched their receipts exactly. {f"{len(discrepancy_lines)} amount discrepancy(ies) found." if discrepancy_lines else ""} {f"{len(missing_lines)} line item(s) had no matching receipt." if missing_lines else ""} {f"{len(policy_violations)} policy violation(s) found." if policy_violations else ""} {"Low-confidence extraction triggered mandatory human review." if low_confidence else ""} Verdict is {verdict}.
"""

    return report, verdict
