import sqlite3
import json
import hashlib
import logging
from pathlib import Path

from pipeline.config import DATA_DIR

logger = logging.getLogger(__name__)
DB_PATH = DATA_DIR / "pipeline.db"


def _conn():
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with _conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS filings (
                id            TEXT PRIMARY KEY,
                symbol        TEXT NOT NULL,
                company       TEXT,
                source        TEXT,
                source_url    TEXT,
                pdf_hash      TEXT,
                pdf_path      TEXT,
                transcript_path TEXT,
                summary_path  TEXT,
                status        TEXT DEFAULT 'detected',
                created_at    TEXT DEFAULT (datetime('now')),
                updated_at    TEXT DEFAULT (datetime('now'))
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS summaries (
                id          TEXT PRIMARY KEY,
                symbol      TEXT,
                company     TEXT,
                quarter     TEXT,
                call_date   TEXT,
                source      TEXT,
                data        TEXT,
                created_at  TEXT DEFAULT (datetime('now'))
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_filings_symbol ON filings(symbol)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_summaries_created ON summaries(created_at DESC)")


def make_id(symbol: str, source: str, announcement_id: str) -> str:
    return hashlib.md5(f"{symbol}:{source}:{announcement_id}".encode()).hexdigest()


def is_seen(fid: str) -> bool:
    with _conn() as conn:
        return conn.execute("SELECT 1 FROM filings WHERE id=?", (fid,)).fetchone() is not None


def mark_downloaded(fid: str, symbol: str, company: str, source: str,
                    source_url: str, pdf_path: str, pdf_hash: str):
    with _conn() as conn:
        conn.execute("""
            INSERT OR IGNORE INTO filings
                (id, symbol, company, source, source_url, pdf_path, pdf_hash, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'downloaded')
        """, (fid, symbol, company, source, source_url, pdf_path, pdf_hash))


def update_status(fid: str, status: str, **kwargs):
    with _conn() as conn:
        sets = ["status=?", "updated_at=datetime('now')"]
        vals = [status]
        for k, v in kwargs.items():
            sets.append(f"{k}=?")
            vals.append(v)
        vals.append(fid)
        conn.execute(f"UPDATE filings SET {', '.join(sets)} WHERE id=?", vals)


def store_summary(fid: str, symbol: str, company: str, quarter: str,
                  call_date: str, source: str, summary: dict):
    with _conn() as conn:
        conn.execute("""
            INSERT OR REPLACE INTO summaries
                (id, symbol, company, quarter, call_date, source, data)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (fid, symbol, company, quarter, call_date, source, json.dumps(summary, ensure_ascii=False)))


def get_all_summaries(limit: int = 50) -> list[dict]:
    with _conn() as conn:
        rows = conn.execute("""
            SELECT id, symbol, company, quarter, call_date, source, data, created_at
            FROM summaries ORDER BY created_at DESC LIMIT ?
        """, (limit,)).fetchall()
        return [dict(r) for r in rows]


def get_summary(sid: str) -> dict | None:
    with _conn() as conn:
        row = conn.execute("SELECT * FROM summaries WHERE id=?", (sid,)).fetchone()
        return dict(row) if row else None


def get_all_filings(limit: int = 100) -> list[dict]:
    with _conn() as conn:
        rows = conn.execute("""
            SELECT id, symbol, company, source, status, created_at, updated_at
            FROM filings ORDER BY created_at DESC LIMIT ?
        """, (limit,)).fetchall()
        return [dict(r) for r in rows]
