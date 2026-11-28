"""Entry point — starts the watcher loop and the FastAPI server together."""
import asyncio
import json
import logging
import re
from datetime import datetime
from pathlib import Path

import uvicorn

from pipeline.config import TRANSCRIPTS_DIR, SUMMARIES_DIR, PORT
from pipeline.db import init_db, update_status, store_summary
from pipeline.watcher import run_watcher
from pipeline.extractor import extract_text
from pipeline.summarizer import summarize
from pipeline.server import app, broadcast_new_summary

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


# ── Quarter / date detection from raw transcript text ────────────────────────

_Q_PATTERNS = [
    (r"Q([1-4])\s+FY\s*(\d{2,4})",         lambda m: f"Q{m[1]} FY{m[2][-2:]}"),
    (r"first\s+quarter.*?(\d{4})",           lambda m: f"Q1 FY{m[1][-2:]}"),
    (r"second\s+quarter.*?(\d{4})",          lambda m: f"Q2 FY{m[1][-2:]}"),
    (r"third\s+quarter.*?(\d{4})",           lambda m: f"Q3 FY{m[1][-2:]}"),
    (r"fourth\s+quarter.*?(\d{4})",          lambda m: f"Q4 FY{m[1][-2:]}"),
]
_MONTHS = {"jan":1,"feb":2,"mar":3,"apr":4,"may":5,"jun":6,
           "jul":7,"aug":8,"sep":9,"oct":10,"nov":11,"dec":12}


def _detect_quarter(text: str) -> str:
    for pattern, fmt in _Q_PATTERNS:
        m = re.search(pattern, text[:3000], re.IGNORECASE)
        if m:
            try:
                return fmt(m)
            except Exception:
                pass
    return "Latest Quarter"


def _detect_date(text: str) -> str:
    # Try "19 October 2025" or "October 19, 2025" in first 2000 chars
    sample = text[:2000]
    m = re.search(r"(\d{1,2})\s+(\w+)\s+(\d{4})", sample)
    if m:
        d, mon, y = m.groups()
        mon_n = _MONTHS.get(mon.lower()[:3])
        if mon_n:
            return f"{y}-{mon_n:02d}-{int(d):02d}"
    # Try DD/MM/YYYY
    m = re.search(r"(\d{1,2})[/-](\d{1,2})[/-](\d{4})", sample)
    if m:
        d, mo, y = m.groups()
        return f"{y}-{int(mo):02d}-{int(d):02d}"
    return datetime.now().strftime("%Y-%m-%d")


# ── Pipeline callback: runs after a PDF is downloaded ────────────────────────

async def _run_pipeline(fid: str, symbol: str, company_info: dict,
                        pdf_path: str, source: str, source_url: str):
    company = company_info["name"]
    logger.info(f"=== Pipeline: {symbol} [{source}] fid={fid[:8]} ===")

    # ── Stage 2: Extract ──────────────────────────────────────────────────────
    update_status(fid, "extracting")
    try:
        text = extract_text(pdf_path)
    except Exception as exc:
        logger.error(f"Extraction failed for {symbol}: {exc}", exc_info=True)
        update_status(fid, "extract_failed")
        return

    # Reject intimation notices (< 3000 chars is a schedule notice, not a transcript)
    if len(text.strip()) < 3000:
        logger.warning(
            f"Text too short for {symbol} ({len(text)} chars) — "
            "likely a meet intimation, not a transcript. Skipping."
        )
        update_status(fid, "skipped_too_short")
        return

    txt_path = TRANSCRIPTS_DIR / f"{symbol}_{fid[:8]}.txt"
    txt_path.write_text(text, encoding="utf-8")
    update_status(fid, "extracted", transcript_path=str(txt_path))
    logger.info(f"Extracted {len(text):,} chars → {txt_path.name}")

    # ── Stage 3: Summarise ────────────────────────────────────────────────────
    update_status(fid, "summarizing")
    quarter = _detect_quarter(text)
    call_date = _detect_date(text)
    try:
        summary = summarize(
            transcript=text,
            symbol=symbol,
            company=company,
            quarter=quarter,
            call_date=call_date,
            source=source,
            source_url=source_url,
        )
    except Exception as exc:
        logger.error(f"Summarisation failed for {symbol}: {exc}", exc_info=True)
        update_status(fid, "summarize_failed")
        return

    # Save JSON + Markdown to disk
    json_path = SUMMARIES_DIR / f"{symbol}_{fid[:8]}.json"
    md_path   = SUMMARIES_DIR / f"{symbol}_{fid[:8]}.md"
    json_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    md_path.write_text(summary.get("markdown_summary", ""), encoding="utf-8")

    store_summary(fid, symbol, company, quarter, call_date, source, summary)
    update_status(fid, "done", summary_path=str(json_path))
    logger.info(f"Summary saved → {json_path.name}")

    # ── Stage 4: Broadcast to WebSocket clients ───────────────────────────────
    summary["_id"] = fid
    summary["_created_at"] = datetime.now().isoformat()
    await broadcast_new_summary(summary)
    logger.info(f"=== Done: {symbol} ===")


# ── Backfill helper (bonus) ───────────────────────────────────────────────────

async def backfill(symbol: str, pdf_path: str, source: str = "manual"):
    """Manually trigger the pipeline on a local PDF (e.g. for backfill/testing)."""
    from pipeline.db import make_id, mark_downloaded
    import hashlib
    fid = make_id(symbol, source, Path(pdf_path).stem)
    content = Path(pdf_path).read_bytes()
    pdf_hash = hashlib.sha256(content).hexdigest()
    info = {"name": symbol, "bse": ""}
    mark_downloaded(fid, symbol, symbol, source, "", pdf_path, pdf_hash)
    await _run_pipeline(fid, symbol, info, pdf_path, source, "")


# ── Main ──────────────────────────────────────────────────────────────────────

async def main():
    init_db()
    logger.info("DB initialised")
    logger.info(f"Server starting on http://0.0.0.0:{PORT}")
    logger.info("Open http://localhost:{PORT} in your browser".format(PORT=PORT))

    uv_config = uvicorn.Config(app, host="0.0.0.0", port=PORT, log_level="warning")
    server = uvicorn.Server(uv_config)

    # Run FastAPI server and watcher concurrently
    await asyncio.gather(
        server.serve(),
        run_watcher(_run_pipeline),
    )


if __name__ == "__main__":
    asyncio.run(main())
