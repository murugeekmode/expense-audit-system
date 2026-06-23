"""
File discovery (finding the report image and receipt files in a folder) and
cache read/write helpers (avoiding re-running slow vision extraction when
the same documents are processed again).
"""

import json
from pathlib import Path

from config import SUPPORTED_REPORT_EXTENSIONS, SUPPORTED_RECEIPT_EXTENSIONS


class NoReportFoundError(Exception):
    pass


class NoReceiptsFoundError(Exception):
    pass


def find_expense_report(report_folder: Path) -> str:
    """Find the single expense report image in a report/ folder.
    Raises NoReportFoundError instead of sys.exit, so callers can decide
    how to handle it (e.g. skip this report in a batch, log, continue)."""
    supported = []
    for ext in SUPPORTED_REPORT_EXTENSIONS:
        supported.extend(report_folder.glob(f"*{ext}"))
    supported = sorted(supported)

    if not supported:
        raise NoReportFoundError(
            f"No image found in {report_folder}/ (expected one of {SUPPORTED_REPORT_EXTENSIONS})"
        )

    if len(supported) > 1:
        print(f"⚠️  Multiple images found in {report_folder}/ — using: {supported[0].name}")

    return str(supported[0])


def find_receipts(receipt_folder: Path) -> list:
    """Find all receipt files in a receipts/ folder.
    Raises NoReceiptsFoundError instead of sys.exit."""
    supported = []
    for ext in SUPPORTED_RECEIPT_EXTENSIONS:
        supported.extend(receipt_folder.glob(f"*{ext}"))
    supported = sorted(supported)

    if not supported:
        raise NoReceiptsFoundError(
            f"No receipt files found in {receipt_folder}/ (expected one of {SUPPORTED_RECEIPT_EXTENSIONS})"
        )

    return [str(p) for p in supported]


def save_cache(path: Path, data) -> None:
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def load_cache(path: Path):
    """Returns parsed cache data, or None if the file doesn't exist or is corrupt."""
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        print(f"   ⚠️  Could not read cache file {path.name} ({e}) — will re-extract.")
        return None
