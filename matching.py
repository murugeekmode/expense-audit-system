"""
Pairing and matching logic: deciding which receipt corresponds to which
line item (pairing), and whether the dollar amounts reconcile (matching).

Two-tier pairing for speed at volume:
  TIER 1 (instant, deterministic): exact vendor or exact amount+date match
    against a UNIQUE available receipt.
  TIER 2 (slower, LLM reasoning): only for items Tier 1 couldn't confidently
    resolve — date ranges, vendor-name word traps, multiple same-day candidates.
"""

import time

from config import REASONING_MODEL, AMOUNT_MATCH_TOLERANCE
from ollama_client import call_text_with_thinking
from parsing_utils import extract_json, parse_amount, normalize_date


def amounts_match(report_amount, receipt: dict) -> tuple:
    """
    Check whether a report amount matches a receipt, checking all plausible
    totals: stated "total", subtotal/+tax/+tax+tip combinations, AND the
    printed total plus any handwritten tip / handwritten total directly —
    since many real receipts have a handwritten tip added below the printed
    total. Returns (is_match, explanation_string).
    """
    target = parse_amount(report_amount)
    if target is None:
        return False, "Report amount could not be read"

    subtotal          = parse_amount(receipt.get("subtotal"))
    tax               = parse_amount(receipt.get("tax"))
    tip               = parse_amount(receipt.get("tip"))
    total             = parse_amount(receipt.get("total"))
    printed_total     = parse_amount(receipt.get("printed_total"))
    handwritten_tip   = parse_amount(receipt.get("handwritten_tip"))
    handwritten_total = parse_amount(receipt.get("handwritten_total"))

    candidates = []
    if total is not None:
        candidates.append(("total", total))
    if handwritten_total is not None:
        candidates.append(("handwritten total", handwritten_total))
    if printed_total is not None:
        candidates.append(("printed total", printed_total))
        if handwritten_tip is not None:
            candidates.append(("printed total + handwritten tip", printed_total + handwritten_tip))
    if subtotal is not None:
        candidates.append(("subtotal", subtotal))
        if tax is not None:
            candidates.append(("subtotal+tax", subtotal + tax))
            if tip is not None:
                candidates.append(("subtotal+tax+tip", subtotal + tax + tip))
        if tip is not None and tax is None:
            candidates.append(("subtotal+tip", subtotal + tip))

    for label, value in candidates:
        if abs(target - value) < AMOUNT_MATCH_TOLERANCE:
            return True, f"matches receipt {label} (${value:.2f})"

    if candidates:
        closest_label, closest_value = min(candidates, key=lambda c: abs(target - c[1]))
        return False, f"no match — closest is receipt {closest_label} (${closest_value:.2f}), report claims ${target:.2f}"
    return False, "receipt has no usable amount fields to compare against"


def tier1_deterministic_match(item: dict, available_receipts: list) -> tuple:
    """
    Fast, conservative, instant matching — designed to never guess wrong
    rather than to catch everything. Returns (matched_filename_or_None, reason).

    Rule 1: vendor name substring match, if unambiguous.
    Rule 2: exact amount match AND matching date, if unambiguous. Amount alone
    is NOT sufficient — two unrelated transactions can coincidentally share a
    total, so both must agree before Tier 1 commits.
    """
    item_vendor = (item.get("vendor") or "").strip().lower()

    if item_vendor:
        vendor_hits = [
            r for r in available_receipts
            if (r.get("vendor") or "").strip().lower()
            and (item_vendor in (r.get("vendor") or "").lower()
                 or (r.get("vendor") or "").lower() in item_vendor)
        ]
        if len(vendor_hits) == 1:
            return vendor_hits[0]["_source_file"], "exact vendor name match"

    item_date = normalize_date(item.get("date"))
    exact_amount_hits = [r for r in available_receipts if amounts_match(item.get("amount"), r)[0]]

    if item_date and exact_amount_hits:
        date_and_amount_hits = [
            r for r in exact_amount_hits
            if normalize_date(r.get("date")) == item_date
        ]
        if len(date_and_amount_hits) == 1:
            return date_and_amount_hits[0]["_source_file"], "exact amount + date match (unique)"
    elif len(exact_amount_hits) == 1 and not item_date:
        return exact_amount_hits[0]["_source_file"], "exact amount match (unique, no date available)"

    return None, ""


def _build_receipt_summary(receipts: list) -> str:
    return "\n".join(
        f"  - \"{r['_source_file']}\": vendor=\"{r.get('vendor')}\", date={r.get('date')}, "
        f"subtotal={r.get('subtotal')}, tax={r.get('tax')}, tip={r.get('tip')}, "
        f"total={r.get('total')}, items={r.get('items_purchased')}"
        for r in receipts
    )


TIER2_PROMPT_TEMPLATE = """You are an expense auditor. Find the receipt that documents this
ONE expense report line item, the way a human auditor would.

IMPORTANT: vendor type, date, and dollar amount are SIGNALS TO WEIGH TOGETHER, not a
checklist that must all match perfectly. A receipt is the right match if it's clearly
the SAME real-world transaction, even if:
  - The receipt shows a date RANGE (e.g. a hotel folio covering "Jan 19 to Jan 23")
    and the line item's date falls anywhere within or near that range — that counts
    as a date match, not a mismatch.
  - The receipt includes additional charges beyond what the line item describes (e.g.
    a "Hotel Room" line item can match a receipt whose itemized charges include room
    rate PLUS taxes/fees — hotel receipts almost always include taxes alongside the
    room charge; this is normal and does not disqualify the match).
  - The dollar amounts don't match exactly — that's expected and checked separately
    later; do not reject a vendor-appropriate, date-appropriate receipt just because
    the total differs from the claimed amount.
Reject a receipt only if it is clearly a DIFFERENT transaction — wrong vendor type
entirely, or a date that's genuinely unrelated (not just formatted as a range).

LINE ITEM TO MATCH:
  Description: "{description}"
  Claimed amount: ${amount}
  Date: {date}
  Category: {category}

AVAILABLE RECEIPTS (not yet matched to any other line item):
{receipts_summary}

Watch out for this trap:
- The line item's description may contain a word that coincidentally matches an
  unrelated vendor's name (e.g. "Taxi to hotel" is NOT a hotel charge, even though
  the word "hotel" appears in it; a coffee shop named "...Hotel Coffee Corner" is
  NOT the hotel room charge). This is the ONLY case where you should look past an
  apparent vendor-name match — when the line item's own wording is the false signal,
  not when the receipt has extra detail.

It is normal for there to be NO matching receipt for some line items — if truly
nothing plausibly corresponds (wrong vendor type AND wrong date), say so. But don't
default to "no match" just because the fit isn't perfect on every dimension — real
receipts are messy (date ranges, itemized taxes, rounding) and that's expected.

Respond with ONLY a single JSON object, no other text, no markdown fences:
{{"matched_receipt_file": "<exact filename from the list above, or null if none match>", "reasoning": "<one short sentence>"}}"""


def llm_pair_items(report_data: dict, attachment_data: list, run_logger=None) -> list:
    """
    Hybrid two-tier pairing. Tier 1 handles unambiguous items instantly;
    Tier 2 calls REASONING_MODEL only for items Tier 1 couldn't resolve.
    Returns the line_items list with "_suggested_receipt_file" added.
    """
    line_items = report_data.get("line_items") or []
    used_receipts = set()

    tier1_count = 0
    tier2_count = 0

    tier1_start = time.time()
    print("   ⚡ Tier 1 — fast deterministic matching...")
    for item in line_items:
        item["_suggested_receipt_file"] = None
        available = [r for r in attachment_data if r["_source_file"] not in used_receipts]
        if not available:
            continue

        matched_file, reason = tier1_deterministic_match(item, available)
        if matched_file:
            item["_suggested_receipt_file"] = matched_file
            used_receipts.add(matched_file)
            tier1_count += 1
            print(f"      ✅ \"{item.get('description')}\" → {matched_file} | {reason}")
    tier1_elapsed = time.time() - tier1_start

    unresolved = [item for item in line_items if not item.get("_suggested_receipt_file")]

    if unresolved:
        print(f"   🧠 Tier 2 — reasoning through {len(unresolved)} ambiguous item(s) with {REASONING_MODEL}...")

    tier2_start = time.time()
    for item in unresolved:
        item_start = time.time()
        available_receipts = [r for r in attachment_data if r["_source_file"] not in used_receipts]
        if not available_receipts:
            continue

        prompt = TIER2_PROMPT_TEMPLATE.format(
            description=item.get('description'),
            amount=item.get('amount'),
            date=item.get('date'),
            category=item.get('category'),
            receipts_summary=_build_receipt_summary(available_receipts),
        )

        try:
            raw_response, thinking = call_text_with_thinking(
                prompt, model=REASONING_MODEL, run_logger=run_logger,
                context=f"tier2_pairing:{item.get('description')}"
            )
        except Exception as e:
            print(f"      ❌ \"{item.get('description')}\" → reasoning call failed: {e}")
            if run_logger:
                run_logger.log_event("tier2_pairing_failed", {
                    "line_item": item.get("description"), "error": str(e),
                })
            continue

        result = extract_json(raw_response)
        if isinstance(result, dict) and "raw" not in result:
            suggested = result.get("matched_receipt_file")
            reasoning = result.get("reasoning", "")
        else:
            suggested = None
            reasoning = "(could not parse model response)"

        valid_files = {r["_source_file"] for r in available_receipts}
        elapsed = time.time() - item_start
        if suggested and suggested in valid_files:
            item["_suggested_receipt_file"] = suggested
            used_receipts.add(suggested)
            tier2_count += 1
            print(f"      ✅ \"{item.get('description')}\" → {suggested} | {reasoning} ({elapsed:.1f}s)")
        else:
            print(f"      ⚠️  \"{item.get('description')}\" → no match | {reasoning} ({elapsed:.1f}s)")
    tier2_elapsed = time.time() - tier2_start

    print(f"   📊 Resolved {tier1_count} item(s) instantly (Tier 1), {tier2_count} via reasoning (Tier 2)")
    print(f"   ⏱️  Tier 1: {tier1_elapsed:.2f}s total | Tier 2: {tier2_elapsed:.1f}s total"
          + (f" ({tier2_elapsed/len(unresolved):.1f}s/item avg)" if unresolved else ""))

    if run_logger:
        run_logger.log_event("pairing_complete", {
            "tier1_resolved": tier1_count, "tier2_resolved": tier2_count,
            "unresolved": len(line_items) - tier1_count - tier2_count,
            "tier1_seconds": round(tier1_elapsed, 2), "tier2_seconds": round(tier2_elapsed, 2),
        })

    return line_items
