"""Bonus: Backfill mode — process a local PDF or pull historical concalls.

Usage:
  # Process a local PDF you already have
  python -m pipeline.backfill --file path/to/transcript.pdf --symbol HDFCBANK

  # Fetch the last N quarters from BSE for a company
  python -m pipeline.backfill --symbol HDFCBANK --quarters 4
"""
import argparse
import asyncio
import hashlib
import logging
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


async def _process_local(symbol: str, pdf_path: str):
    from pipeline.db import init_db, make_id, mark_downloaded
    from pipeline.main import _run_pipeline
    from pipeline.config import WATCHLIST

    init_db()
    info = WATCHLIST.get(symbol, {"name": symbol, "bse": ""})
    path = Path(pdf_path)
    if not path.exists():
        raise FileNotFoundError(f"File not found: {pdf_path}")

    content = path.read_bytes()
    pdf_hash = hashlib.sha256(content).hexdigest()
    fid = make_id(symbol, "local", path.stem)
    mark_downloaded(fid, symbol, info["name"], "local", "", str(path), pdf_hash)
    await _run_pipeline(fid, symbol, info, str(path), "local", "")


async def _fetch_historical(symbol: str, quarters: int):
    """Pull recent BSE announcements for a symbol and process concall PDFs."""
    import httpx
    from pipeline.db import init_db, make_id, is_seen, mark_downloaded
    from pipeline.watcher import _fetch_bse, _bse_pdf_url, _download_pdf, _is_concall
    from pipeline.main import _run_pipeline
    from pipeline.config import WATCHLIST, FILINGS_DIR, BSE_HEADERS

    init_db()
    info = WATCHLIST.get(symbol)
    if not info:
        raise ValueError(f"Symbol {symbol} not in WATCHLIST. Add it to pipeline/config.py first.")

    bse_code = info["bse"]
    logger.info(f"Fetching historical concalls for {symbol} (BSE:{bse_code})")

    async with httpx.AsyncClient(follow_redirects=True) as client:
        items = await _fetch_bse(client, bse_code)
        concalls = [i for i in items if _is_concall(i.get("NEWSSUB","") + " " + i.get("HEADLINE",""))]
        logger.info(f"Found {len(concalls)} concall filings, processing up to {quarters}")

        processed = 0
        for item in concalls:
            if processed >= quarters:
                break
            ann_id = str(item.get("NEWSID") or item.get("DissemDT",""))
            fid = make_id(symbol, "BSE", ann_id)
            if is_seen(fid):
                logger.info(f"Already processed: {ann_id}")
                continue
            pdf_url = _bse_pdf_url(item)
            if not pdf_url:
                continue
            dest = FILINGS_DIR / f"{symbol}_backfill_{fid[:8]}.pdf"
            pdf_hash = await _download_pdf(client, pdf_url, dest)
            if not pdf_hash:
                continue
            mark_downloaded(fid, symbol, info["name"], "BSE", pdf_url, str(dest), pdf_hash)
            await _run_pipeline(fid, symbol, info, str(dest), "BSE", pdf_url)
            processed += 1
            await asyncio.sleep(2)

    logger.info(f"Backfill complete: {processed} filings processed for {symbol}")


def main():
    parser = argparse.ArgumentParser(description="Backfill concall summaries")
    parser.add_argument("--symbol", required=True, help="NSE symbol e.g. HDFCBANK")
    parser.add_argument("--file", default=None, help="Path to a local PDF to process")
    parser.add_argument("--quarters", type=int, default=4, help="Number of historical quarters to fetch")
    args = parser.parse_args()

    if args.file:
        asyncio.run(_process_local(args.symbol, args.file))
    else:
        asyncio.run(_fetch_historical(args.symbol, args.quarters))


if __name__ == "__main__":
    main()
