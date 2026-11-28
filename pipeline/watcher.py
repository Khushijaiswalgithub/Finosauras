"""Stage 1 — Watch & Ingest.

Polls NSE and BSE for new concall transcript filings, downloads PDFs,
and kicks off the extraction + summarisation pipeline.
"""
import asyncio
import hashlib
import logging
import time
from pathlib import Path

import httpx

from pipeline.config import (
    WATCHLIST, NSE_HEADERS, BSE_HEADERS, BSE_HOME_HEADERS, CONCALL_KEYWORDS,
    FILINGS_DIR, POLL_INTERVAL,
)
from pipeline.db import make_id, is_seen, mark_downloaded

logger = logging.getLogger(__name__)

NSE_BASE = "https://www.nseindia.com"
BSE_BASE = "https://www.bseindia.com"
BSE_API_BASE = "https://api.bseindia.com/BseIndiaAPI/api"

_nse_last_refresh: float = 0
_bse_last_refresh: float = 0
_SESSION_TTL = 900  # refresh cookies every 15 min


# ── Session handling ──────────────────────────────────────────────────────────

async def _refresh_nse_session(client: httpx.AsyncClient):
    global _nse_last_refresh
    if time.monotonic() - _nse_last_refresh < _SESSION_TTL:
        return
    try:
        # Visit homepage to pick up the session cookie NSE requires
        await client.get(f"{NSE_BASE}/", headers=NSE_HEADERS, timeout=15)
        _nse_last_refresh = time.monotonic()
        logger.info("NSE session refreshed")
    except Exception as exc:
        logger.warning(f"NSE session refresh failed: {exc}")


async def _refresh_bse_session(client: httpx.AsyncClient):
    global _bse_last_refresh
    if time.monotonic() - _bse_last_refresh < _SESSION_TTL:
        return
    try:
        # BSE also requires a cookie from the homepage before API calls work
        await client.get(f"{BSE_BASE}/", headers=BSE_HOME_HEADERS, timeout=15)
        _bse_last_refresh = time.monotonic()
        logger.info("BSE session refreshed")
    except Exception as exc:
        logger.warning(f"BSE session refresh failed: {exc}")


# ── Concall detection ─────────────────────────────────────────────────────────

_SKIP_KEYWORDS = ["intimation", "schedule", "notice of", "prior intimation", "outcome of board"]

def _is_concall(text: str) -> bool:
    t = text.lower()
    return any(kw in t for kw in CONCALL_KEYWORDS)

def _is_likely_transcript(subject: str) -> bool:
    """Return False for pre-call intimation notices — we want the actual transcript PDF."""
    s = subject.lower()
    # If subject only mentions scheduling/intimation and not 'transcript', skip
    if any(kw in s for kw in _SKIP_KEYWORDS) and "transcript" not in s:
        return False
    return True


# ── NSE ───────────────────────────────────────────────────────────────────────

async def _fetch_nse(client: httpx.AsyncClient, symbol: str) -> list[dict]:
    url = (
        f"{NSE_BASE}/api/corporate-announcements"
        f"?index=equities&symbol={symbol}"
    )
    headers = {
        **NSE_HEADERS,
        "Referer": f"{NSE_BASE}/companies-listing/corporate-filings/corporate-announcements",
    }
    try:
        r = await client.get(url, headers=headers, timeout=20)
        r.raise_for_status()
        # Use r.text then parse — avoids charset detection issues with some responses
        import json as _json
        data = _json.loads(r.text)
        return data if isinstance(data, list) else []
    except Exception as exc:
        logger.warning(f"NSE fetch failed for {symbol}: {exc}")
        return []


def _nse_pdf_url(item: dict) -> str | None:
    for key in ("attchmntFile", "attachment", "attchmntText"):
        val = item.get(key, "")
        if val and val.lower().endswith(".pdf"):
            return f"{NSE_BASE}{val}" if val.startswith("/") else val
    return None


async def _process_nse(client: httpx.AsyncClient, symbol: str, info: dict, pipeline_cb):
    items = await _fetch_nse(client, symbol)
    for item in items:
        subject = (item.get("subject", "") + " " + item.get("desc", "")).strip()
        attachment = item.get("attchmntFile", "") or item.get("attachment", "")
        # Match on subject OR attachment filename (transcripts often have empty subjects)
        searchable = subject + " " + attachment
        if not _is_concall(searchable):
            continue
        # If the filename explicitly says "transcript" it IS one, bypass the intimation check
        if "transcript" not in attachment.lower() and not _is_likely_transcript(subject):
            logger.debug(f"NSE {symbol}: skipping intimation notice — {subject[:60]}")
            continue
        ann_id = str(item.get("seq_id") or item.get("broadcastdttm") or item.get("an_dt", ""))
        fid = make_id(symbol, "NSE", ann_id)
        if is_seen(fid):
            continue
        pdf_url = _nse_pdf_url(item)
        if not pdf_url:
            logger.info(f"NSE {symbol}: concall found but no PDF URL — {subject[:60]}")
            continue
        logger.info(f"NSE {symbol}: new concall → {subject[:70]}")
        dest = FILINGS_DIR / f"{symbol}_NSE_{fid[:8]}.pdf"
        pdf_hash = await _download_pdf(client, pdf_url, dest)
        if not pdf_hash:
            continue
        mark_downloaded(fid, symbol, info["name"], "NSE", pdf_url, str(dest), pdf_hash)
        await pipeline_cb(fid, symbol, info, str(dest), "NSE", pdf_url)
        await asyncio.sleep(1)


# ── BSE ───────────────────────────────────────────────────────────────────────

async def _fetch_bse(client: httpx.AsyncClient, bse_code: str) -> list[dict]:
    url = (
        f"{BSE_API_BASE}/AnnSubCategoryGetData/w"
        f"?strCat=-1&strPrevDate=&strScrip={bse_code}"
        f"&strSearch=P&strToDate=&strType=C&subcategory=-1"
    )
    try:
        r = await client.get(url, headers=BSE_HEADERS, timeout=20)
        r.raise_for_status()
        import json as _json
        data = _json.loads(r.text)
        return data.get("Table", []) if isinstance(data, dict) else []
    except Exception as exc:
        logger.warning(f"BSE fetch failed for {bse_code}: {exc}")
        return []


def _bse_pdf_url(item: dict) -> str | None:
    fname = item.get("ATTACHMENTNAME", "")
    if fname:
        return f"https://www.bseindia.com/xml-data/corpfiling/AttachLive/{fname}"
    return None


async def _process_bse(client: httpx.AsyncClient, symbol: str, info: dict, pipeline_cb):
    bse_code = info.get("bse", "")
    if not bse_code:
        return
    items = await _fetch_bse(client, bse_code)
    for item in items:
        subject = (item.get("NEWSSUB", "") + " " + item.get("HEADLINE", "")).strip()
        if not _is_concall(subject):
            continue
        if not _is_likely_transcript(subject):
            logger.debug(f"BSE {symbol}: skipping intimation notice — {subject[:60]}")
            continue
        ann_id = str(item.get("NEWSID") or item.get("DissemDT") or item.get("NEWS_DT", ""))
        fid = make_id(symbol, "BSE", ann_id)
        if is_seen(fid):
            continue
        pdf_url = _bse_pdf_url(item)
        if not pdf_url:
            logger.info(f"BSE {symbol}: concall found but no PDF — {subject[:60]}")
            continue
        logger.info(f"BSE {symbol}: new concall → {subject[:70]}")
        dest = FILINGS_DIR / f"{symbol}_BSE_{fid[:8]}.pdf"
        pdf_hash = await _download_pdf(client, pdf_url, dest)
        if not pdf_hash:
            continue
        mark_downloaded(fid, symbol, info["name"], "BSE", pdf_url, str(dest), pdf_hash)
        await pipeline_cb(fid, symbol, info, str(dest), "BSE", pdf_url)
        await asyncio.sleep(1)


# ── PDF download ──────────────────────────────────────────────────────────────

async def _download_pdf(client: httpx.AsyncClient, url: str, dest: Path) -> str | None:
    headers = NSE_HEADERS if "nseindia" in url else BSE_HEADERS
    for attempt in range(3):
        try:
            async with client.stream("GET", url, headers=headers, timeout=60) as r:
                r.raise_for_status()
                content = await r.aread()
            if len(content) < 1024:
                logger.warning(f"PDF suspiciously small ({len(content)} bytes): {url}")
                return None
            dest.write_bytes(content)
            return hashlib.sha256(content).hexdigest()
        except Exception as exc:
            wait = 2 ** attempt
            logger.warning(f"Download attempt {attempt+1}/3 failed ({exc}). Retrying in {wait}s")
            await asyncio.sleep(wait)
    logger.error(f"Failed to download after 3 attempts: {url}")
    return None


# ── Main loop ─────────────────────────────────────────────────────────────────

async def run_watcher(pipeline_cb):
    """Continuously polls NSE + BSE for all companies in WATCHLIST."""
    logger.info(f"Watcher started. Polling every {POLL_INTERVAL}s for {len(WATCHLIST)} companies.")
    async with httpx.AsyncClient(follow_redirects=True) as client:
        while True:
            await _refresh_nse_session(client)
            await _refresh_bse_session(client)
            for symbol, info in WATCHLIST.items():
                try:
                    await _process_nse(client, symbol, info, pipeline_cb)
                    await asyncio.sleep(1.5)
                    await _process_bse(client, symbol, info, pipeline_cb)
                    await asyncio.sleep(1.5)
                except Exception as exc:
                    logger.error(f"Error processing {symbol}: {exc}", exc_info=True)
            logger.info(f"Poll cycle complete. Next poll in {POLL_INTERVAL}s.")
            await asyncio.sleep(POLL_INTERVAL)
