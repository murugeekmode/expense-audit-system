"""
Shared parsing utilities: JSON extraction from model output, amount parsing,
and date normalization. These are pure functions with no I/O — easy to unit
test in isolation (see test_parsing.py).
"""

import json
import re


def extract_json(text: str):
    """Parse JSON from model output, tolerating markdown fences and stray text."""
    clean = re.sub(r"```(?:json)?", "", text).replace("```", "").strip()
    try:
        return json.loads(clean)
    except json.JSONDecodeError:
        for pattern in (r"\{.*\}", r"\[.*\]"):
            match = re.search(pattern, clean, re.DOTALL)
            if match:
                try:
                    return json.loads(match.group())
                except Exception:
                    continue
    return {"raw": text}


def parse_amount(value) -> float | None:
    """Convert a messy amount value ('56.00 USD', '1,309.62', 289.0, 'UNREADABLE')
    into a clean float, or None if it can't be parsed."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if text.upper() in ("UNREADABLE", "N/A", "NULL", ""):
        return None
    cleaned = re.sub(r"[^\d.\-]", "", text.replace(",", ""))
    try:
        return float(cleaned)
    except ValueError:
        return None


MONTH_NAMES = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}


def normalize_date(date_str) -> str | None:
    """Extract a comparable MM-DD string from messy date strings, handling:
    '03/10/2026', '01/19/2026', '1/20/2026', 'Jan 19, 2026', 'JAN-19-26',
    'JAN-19-26 to JAN-23-26' (takes the FIRST date in a range),
    '1/22/26 9:26 PM'. Returns None if unparseable."""
    if not date_str:
        return None
    text = str(date_str).strip()

    month_match = re.search(
        r"\b(" + "|".join(MONTH_NAMES.keys()) + r")\.?\s*-?\s*(\d{1,2})\b",
        text, re.IGNORECASE
    )
    if month_match:
        month = MONTH_NAMES[month_match.group(1).lower()]
        day = int(month_match.group(2))
        if 1 <= day <= 31:
            return f"{month:02d}-{day:02d}"

    match = re.search(r"\b(\d{1,2})/(\d{1,2})\b", text)
    if match:
        month, day = int(match.group(1)), int(match.group(2))
        if 1 <= month <= 12 and 1 <= day <= 31:
            return f"{month:02d}-{day:02d}"

    return None


def field_quality_stats(data: dict, expected_fields: list) -> tuple[int, int]:
    """
    Count how many of the expected top-level fields are missing/null/UNREADABLE.
    Used for the low-confidence-extraction flag. Returns (total_fields, bad_fields).
    Nested structures (like line_items) are not recursed into here — this is a
    coarse, fast check on the top-level fields only, by design.
    """
    total = len(expected_fields)
    bad = 0
    for field in expected_fields:
        value = data.get(field)
        if value is None:
            bad += 1
        elif isinstance(value, str) and value.strip().upper() in ("UNREADABLE", "N/A", ""):
            bad += 1
    return total, bad
