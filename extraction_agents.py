"""
Agent 1 (Extractor) and Agent 2 (Receipt Extractor) — the two vision-based
extraction agents. Both now:
  - Use retry-wrapped Ollama calls (see ollama_client.py)
  - Compute a field-quality score and flag low-confidence extractions
  - Log structured extraction-quality events
"""

from pathlib import Path

from config import VISION_MODEL, LOW_CONFIDENCE_THRESHOLD
from ollama_client import call_vision
from parsing_utils import extract_json, field_quality_stats

REPORT_EXPECTED_FIELDS = [
    "submitter", "report_date", "report_id", "department",
    "total_claimed", "currency",
]

RECEIPT_EXPECTED_FIELDS = [
    "vendor", "date", "subtotal", "tax", "total",
    "currency", "payment_method",
]


def extractor_agent(report_path: str, run_logger=None) -> dict:
    """Reads the expense report image and extracts structured data.
    Adds a "_low_confidence" flag if too many fields came back unreadable."""
    print("\n[Agent 1 — Extractor] Reading expense report...")
    print(f"   📷 {Path(report_path).name}")

    prompt = """You are an expense report data extractor.
Read this expense report image carefully and extract ALL details.

Return ONLY a JSON object (no extra text, no markdown fences):
{
  "submitter": "name of person submitting",
  "report_date": "date of the report",
  "report_id": "report ID or number if visible",
  "department": "department if visible",
  "total_claimed": "total amount as a number only",
  "currency": "currency e.g. USD",
  "line_items": [
    {
      "description": "expense description",
      "vendor": "vendor or merchant name",
      "date": "date of expense",
      "amount": "amount as a number only",
      "category": "Meals / Travel / Hotel / Other"
    }
  ],
  "notes": "any notes or comments visible"
}
Use null for any field not visible. Capture every line item.

IMPORTANT: Only report what you can actually read in the image. If any text, number, 
or amount is blurry, cut off, or genuinely unreadable, use "UNREADABLE" for that field 
instead of guessing. Never invent names, vendors, dates, or amounts that are not 
visibly present in the image."""

    raw = call_vision(prompt, report_path, model=VISION_MODEL, run_logger=run_logger,
                       context=f"extractor_agent:{Path(report_path).name}")
    data = extract_json(raw)

    if "raw" in data:
        print("   ⚠️  Could not parse structured JSON — using raw text.")
        data["_low_confidence"] = True
        if run_logger:
            run_logger.log_event("extraction_unparseable", {"document": Path(report_path).name})
        return data

    items = len(data.get("line_items", []))
    total = data.get("total_claimed", "unknown")
    print(f"   ✅ {items} line item(s) found | Total claimed: {total}")

    total_fields, bad_fields = field_quality_stats(data, REPORT_EXPECTED_FIELDS)
    ratio = bad_fields / total_fields if total_fields else 0
    flagged = ratio > LOW_CONFIDENCE_THRESHOLD
    data["_low_confidence"] = flagged

    if run_logger:
        run_logger.log_extraction_quality(Path(report_path).name, "expense_report",
                                           total_fields, bad_fields, flagged)
    if flagged:
        print(f"   🚩 LOW CONFIDENCE: {bad_fields}/{total_fields} fields unreadable "
              f"({ratio:.0%}) — will be flagged for human review.")

    return data


def receipt_extractor_agent(resolved_attachments: list, run_logger=None) -> list:
    """Reads each receipt/invoice image and extracts structured data.
    Each receipt dict gets a "_low_confidence" flag if too many fields are
    unreadable. Captures handwritten tip/total amounts separately from
    printed figures, since many real receipts have a handwritten tip and
    final total added below the printed total."""
    print(f"\n[Agent 2 — Receipt Extractor] Reading {len(resolved_attachments)} receipt(s)...")

    prompt = """You are a receipt data extractor.
Read this receipt or invoice image carefully.

IMPORTANT — many restaurant/card receipts have a PRINTED total, followed by a
HANDWRITTEN tip amount and a HANDWRITTEN final total written below or beside it
(typically on lines labeled "Tip" and "Total" near a signature line). This
handwritten total is the REAL amount the customer paid and is just as important
as the printed figures — actively look for it, even if it's cursive, faint, or
written at an angle. Do not limit yourself to printed/typed text only.

Return ONLY a JSON object (no extra text, no markdown fences):
{
  "vendor": "merchant or vendor name",
  "date": "date on the receipt",
  "subtotal": "subtotal before tax as a number",
  "tax": "tax amount as a number",
  "printed_total": "the TOTAL as printed/typed by the register, before any handwritten tip, as a number",
  "handwritten_tip": "a HANDWRITTEN tip amount, if one is written on the receipt (e.g. on a 'Tip' or 'Gratuity' line near a signature) — as a number, or null if no handwritten tip is present",
  "handwritten_total": "a HANDWRITTEN final total, if one is written on the receipt (often on a line labeled 'Total' near the signature, equal to printed_total + handwritten_tip) — as a number, or null if not present",
  "tip": "the BEST available tip figure — prefer handwritten_tip if present, otherwise a printed tip/gratuity line if shown, otherwise null",
  "total": "the BEST available final total the customer actually paid — prefer handwritten_total if present, otherwise printed_total",
  "currency": "currency shown",
  "items_purchased": ["list of items or services"],
  "payment_method": "cash / card / etc if visible",
  "receipt_number": "receipt or invoice number if visible"
}
Use null for any field not visible. If there is no handwritten tip/total section at all,
set handwritten_tip and handwritten_total to null, and tip/total should reflect the
printed figures only.

IMPORTANT: Only report what you can actually read in the image. If any text, number, 
or amount is blurry, cut off, or genuinely unreadable, use "UNREADABLE" for that field 
instead of guessing. Never invent vendor names, dates, or amounts that are not 
visibly present in the image."""

    results = []

    for i, attachment in enumerate(resolved_attachments):
        source = attachment["source"]
        images = attachment["images"]
        print(f"\n   Receipt {i+1}/{len(resolved_attachments)}: {source}")

        page_results = []
        for j, img_path in enumerate(images):
            label = f"page {j+1}" if len(images) > 1 else "image"
            print(f"   📷 Reading {label}...")
            raw = call_vision(prompt, img_path, model=VISION_MODEL, run_logger=run_logger,
                               context=f"receipt_extractor:{source}:{label}")
            parsed = extract_json(raw)
            page_results.append(parsed)

        merged = page_results[0]
        for extra in page_results[1:]:
            if isinstance(extra, dict):
                for k, v in extra.items():
                    if merged.get(k) is None and v is not None:
                        merged[k] = v

        merged["_source_file"] = source

        if "raw" in merged:
            print(f"   ⚠️  Could not parse structured JSON from {source}")
            merged["_low_confidence"] = True
            if run_logger:
                run_logger.log_event("extraction_unparseable", {"document": source})
        else:
            print(f"   ✅ {merged.get('vendor','unknown')} — total: {merged.get('total','unknown')}")

            total_fields, bad_fields = field_quality_stats(merged, RECEIPT_EXPECTED_FIELDS)
            ratio = bad_fields / total_fields if total_fields else 0
            flagged = ratio > LOW_CONFIDENCE_THRESHOLD
            merged["_low_confidence"] = flagged

            if run_logger:
                run_logger.log_extraction_quality(source, "receipt", total_fields, bad_fields, flagged)
            if flagged:
                print(f"      🚩 LOW CONFIDENCE: {bad_fields}/{total_fields} fields unreadable "
                      f"({ratio:.0%}) — will be flagged for human review.")

        results.append(merged)

    return results
