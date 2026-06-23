"""
PDF → image conversion, isolated so failures here are caught and reported
clearly rather than crashing the whole pipeline.
"""

import sys
from pathlib import Path

from config import POPPLER_PATH, SUPPORTED_RECEIPT_EXTENSIONS


class PDFConversionError(Exception):
    """Raised when a PDF cannot be converted to images — e.g. corrupt file,
    missing Poppler, or unreadable format. Caught by the pipeline and treated
    as a per-document failure, not a batch-stopping one."""
    pass


def pdf_to_images(pdf_path: str, tmp_dir: str) -> list:
    """Convert each page of a PDF to a JPEG. Returns list of image paths.
    Raises PDFConversionError on failure instead of calling sys.exit, so the
    caller can decide whether to skip this document or abort entirely."""
    try:
        from pdf2image import convert_from_path
    except ImportError as e:
        raise PDFConversionError(
            "pdf2image not installed. Run: pip install pdf2image"
        ) from e

    try:
        pages = convert_from_path(pdf_path, dpi=200, poppler_path=POPPLER_PATH)
    except Exception as e:
        raise PDFConversionError(f"Could not convert PDF {Path(pdf_path).name}: {e}") from e

    if not pages:
        raise PDFConversionError(f"PDF {Path(pdf_path).name} converted to zero pages — likely corrupt or empty.")

    paths = []
    stem = Path(pdf_path).stem
    for i, page in enumerate(pages):
        out = Path(tmp_dir) / f"{stem}_page{i+1}.jpg"
        page.save(str(out), "JPEG", quality=90)
        paths.append(str(out))

    print(f"   📄 {Path(pdf_path).name} → {len(paths)} page(s)")
    return paths


def resolve_attachments(attachment_paths: list, tmp_dir: str) -> tuple:
    """
    For each attachment, return { "source": filename, "images": [paths] }.
    PDFs are converted page-by-page. Images used directly. Files that fail to
    convert or have unsupported extensions are SKIPPED (not fatal) — their
    names are returned separately so the caller can log/report them.

    Returns (resolved_list, skipped_list_of_dicts).
    """
    resolved = []
    skipped = []

    for path in attachment_paths:
        ext = Path(path).suffix.lower()
        name = Path(path).name

        if ext == ".pdf":
            try:
                imgs = pdf_to_images(path, tmp_dir)
                resolved.append({"source": name, "images": imgs})
            except PDFConversionError as e:
                print(f"   ⚠️  Skipping {name}: {e}")
                skipped.append({"file": name, "reason": str(e)})
        elif ext in SUPPORTED_RECEIPT_EXTENSIONS:
            resolved.append({"source": name, "images": [path]})
        else:
            print(f"   ⚠️  Unsupported file type skipped: {name}")
            skipped.append({"file": name, "reason": f"unsupported extension {ext}"})

    return resolved, skipped
