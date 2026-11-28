"""Stage 2 — Extract.

Converts concall PDFs into clean, readable plain text.
Handles multi-column layouts, repeated headers/footers, and scanned PDFs.
"""
import logging
import re
from collections import Counter
from pathlib import Path

logger = logging.getLogger(__name__)


def extract_text(pdf_path: str) -> str:
    """Extract clean text from a PDF. Falls back through multiple strategies."""
    text = ""
    try:
        text = _pdfplumber(pdf_path)
    except Exception as exc:
        logger.warning(f"pdfplumber failed: {exc}, trying PyMuPDF")

    if len(text.strip()) < 500:
        try:
            text = _pymupdf(pdf_path)
        except Exception as exc:
            logger.warning(f"PyMuPDF failed: {exc}")

    if len(text.strip()) < 500:
        logger.info(f"Text sparse ({len(text.strip())} chars) — attempting OCR")
        ocr_text = _ocr(pdf_path)
        if ocr_text and len(ocr_text.strip()) > len(text.strip()):
            text = ocr_text

    return _clean(text)


# ── Extraction backends ───────────────────────────────────────────────────────

def _pdfplumber(pdf_path: str) -> str:
    import pdfplumber
    pages = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            t = page.extract_text(x_tolerance=3, y_tolerance=3)
            if t:
                pages.append(t)
    return _remove_boilerplate(pages)


def _pymupdf(pdf_path: str) -> str:
    import fitz  # PyMuPDF
    doc = fitz.open(pdf_path)
    pages = [page.get_text("text") for page in doc]
    doc.close()
    return _remove_boilerplate(pages)


def _ocr(pdf_path: str) -> str | None:
    """OCR fallback using pdf2image + pytesseract (optional dependency)."""
    try:
        from pdf2image import convert_from_path
        import pytesseract
        images = convert_from_path(pdf_path, dpi=200)
        texts = [pytesseract.image_to_string(img, lang="eng") for img in images]
        logger.info(f"OCR processed {len(images)} pages")
        return _remove_boilerplate(texts)
    except ImportError:
        logger.info("pytesseract/pdf2image not installed — skipping OCR")
        return None
    except Exception as exc:
        logger.warning(f"OCR failed: {exc}")
        return None


# ── Post-processing ───────────────────────────────────────────────────────────

def _remove_boilerplate(pages: list[str]) -> str:
    """Remove lines that appear on most pages (headers, footers, exchange stamps)."""
    if len(pages) <= 2:
        return "\n\n".join(pages)

    # Count every stripped line across pages
    all_lines = [line.strip() for page in pages for line in page.split("\n")]
    counts = Counter(all_lines)
    threshold = max(2, len(pages) * 0.55)
    # Lines appearing on >55% of pages and longer than 3 chars are boilerplate
    boilerplate = {l for l, c in counts.items() if c >= threshold and len(l) > 3}

    cleaned = []
    for page in pages:
        lines = [l for l in page.split("\n") if l.strip() not in boilerplate]
        cleaned.append("\n".join(lines))
    return "\n\n".join(cleaned)


def _clean(text: str) -> str:
    """Final text normalisation."""
    # Remove standalone page numbers (line contains only digits / roman numerals)
    text = re.sub(r"(?m)^\s*(?:\d{1,3}|[ivxlcdmIVXLCDM]{1,6})\s*$", "", text)
    # Remove long sequences of dashes/underscores (decorative separators)
    text = re.sub(r"[-_=]{5,}", "", text)
    # Collapse 3+ consecutive blank lines to 2
    text = re.sub(r"\n{3,}", "\n\n", text)
    # Collapse multiple spaces on the same line (preserve newlines)
    text = re.sub(r"[^\S\n]{2,}", " ", text)
    return text.strip()


# ── XBRL metadata ─────────────────────────────────────────────────────────────

def parse_xbrl_metadata(xbrl_path: str) -> dict:
    """Extract company name, scrip code, event date from an XBRL XML filing."""
    try:
        import xml.etree.ElementTree as ET
        tree = ET.parse(xbrl_path)
        root = tree.getroot()

        def find(tag: str) -> str:
            el = root.find(f".//{tag}")
            return el.text.strip() if el is not None and el.text else ""

        return {
            "company":    find("CompanyName") or find("EntityName"),
            "scrip_code": find("ScripCode") or find("BSECode"),
            "nse_symbol": find("NSESymbol") or find("Symbol"),
            "event_date": find("EventDate") or find("MeetingDate") or find("DateOfRecord"),
        }
    except Exception as exc:
        logger.warning(f"XBRL parse failed: {exc}")
        return {}
