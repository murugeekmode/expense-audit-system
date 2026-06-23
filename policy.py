"""
Corporate policy loading and enforcement.

Hybrid model:
  - Structured caps (per-category dollar limits) are parsed from policy.md and
    checked deterministically in Python — fast, exact, predictable.
  - Free-form policy notes are extracted and passed to the reasoning model,
    which applies them with judgment to the extracted line items.

Any violation (from either path) flags the report for human review. Policy
checks NEVER auto-reject and NEVER silently approve — they only ever escalate
to FLAG FOR REVIEW, leaving the final call to a human.
"""

import re
from pathlib import Path

from config import REASONING_MODEL, POLICY_FILENAME
from ollama_client import call_text
from parsing_utils import extract_json, parse_amount


def load_policy(base_dir: Path) -> dict:
    """
    Load and parse policy.md. Returns:
      {"caps": {category_lower: max_amount_float},
       "notes": "free-form notes text",
       "present": bool}
    If no policy file exists, returns empty caps/notes (no policy enforcement).
    """
    policy_path = base_dir / POLICY_FILENAME
    if not policy_path.exists():
        return {"caps": {}, "notes": "", "present": False}

    text = policy_path.read_text(encoding="utf-8")
    caps = _parse_caps(text)
    notes = _parse_notes(text)
    return {"caps": caps, "notes": notes, "present": True}


def _parse_caps(text: str) -> dict:
    """Extract the Structured Caps section's '- Category: $Amount' lines."""
    caps = {}
    in_caps_section = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.lower().startswith("## structured caps"):
            in_caps_section = True
            continue
        if stripped.startswith("## ") and "structured caps" not in stripped.lower():
            in_caps_section = False
        if in_caps_section:
            # Match "- Category: $75" / "- Category : $ 1,000"
            m = re.match(r"-\s*(.+?)\s*:\s*\$?\s*([\d,]+(?:\.\d+)?)", stripped)
            if m:
                category = m.group(1).strip().lower()
                amount = parse_amount(m.group(2))
                if amount is not None:
                    caps[category] = amount
    return caps


def _parse_notes(text: str) -> str:
    """Extract the free-form text under the Policy Notes heading."""
    parts = re.split(r"##\s*Policy Notes", text, flags=re.IGNORECASE)
    if len(parts) < 2:
        return ""
    return parts[1].strip()


def check_structured_caps(line_items: list, caps: dict) -> list:
    """
    Deterministically check each line item against per-category dollar caps.
    Returns a list of violation dicts. Category matching is case-insensitive
    and uses substring matching so a report category "Meals" matches a cap
    keyed "meals", and "Dinner" would match a "meals" cap only if the policy
    author keys it that way (kept literal/predictable by design).
    """
    violations = []
    if not caps:
        return violations

    for item in line_items:
        category = (item.get("category") or "").strip().lower()
        amount = parse_amount(item.get("amount"))
        if not category or amount is None:
            continue

        # Find a cap whose key matches the item's category (exact, or the
        # cap key appears within the category string, or vice versa)
        matched_cap = None
        matched_key = None
        for cap_key, cap_value in caps.items():
            if cap_key == category or cap_key in category or category in cap_key:
                matched_cap = cap_value
                matched_key = cap_key
                break

        if matched_cap is not None and amount > matched_cap + 0.001:
            violations.append({
                "description": item.get("description"),
                "category": item.get("category"),
                "amount": amount,
                "cap": matched_cap,
                "cap_category": matched_key,
                "type": "structured_cap",
                "detail": f"{item.get('description')} (${amount:.2f}) exceeds the "
                          f"{matched_key} cap of ${matched_cap:.2f}",
            })

    return violations


def check_policy_notes(report_data: dict, attachment_data: list, notes: str,
                        run_logger=None) -> list:
    """
    Pass the free-form policy notes plus the extracted line items and receipts
    to the reasoning model, asking it to identify any violations. Returns a list
    of violation dicts. If notes are empty or the model call fails, returns [].
    """
    if not notes.strip():
        return []

    line_items_summary = "\n".join(
        f"  - {item.get('description')} | category: {item.get('category')} | "
        f"amount: ${item.get('amount')} | date: {item.get('date')}"
        for item in (report_data.get("line_items") or [])
    )
    receipts_summary = "\n".join(
        f"  - {r.get('vendor')} | items: {r.get('items_purchased')} | total: {r.get('total')}"
        for r in attachment_data
    )

    prompt = f"""You are a corporate expense policy compliance checker. Below are
company policy rules, followed by the line items and receipts from one expense
report. Identify ONLY clear violations of the stated policy rules. Do not invent
rules that aren't listed. Do not flag ordinary expenses that comply.

POLICY RULES:
{notes}

EXPENSE REPORT LINE ITEMS:
{line_items_summary}

RECEIPT DETAILS:
{receipts_summary}

Respond with ONLY a JSON array (no other text, no markdown fences). One object per
violation found. If there are NO violations, respond with an empty array: []
[
  {{"rule": "<which policy rule was violated>", "detail": "<what specifically violated it>"}}
]"""

    try:
        raw = call_text(prompt, model=REASONING_MODEL, run_logger=run_logger,
                        context="policy_notes_check")
    except Exception as e:
        if run_logger:
            run_logger.log_event("policy_notes_check_failed", {"error": str(e)})
        return []

    parsed = extract_json(raw)
    violations = []
    if isinstance(parsed, list):
        for v in parsed:
            if isinstance(v, dict):
                violations.append({
                    "type": "policy_note",
                    "rule": v.get("rule", "unspecified rule"),
                    "detail": v.get("detail", ""),
                })
    return violations
