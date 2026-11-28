"""Stage 4 — Serve & Stream.

FastAPI application with:
  - REST endpoints for browsing summaries
  - WebSocket endpoint for real-time streaming
  - Static file serving for the frontend UI
"""
import json
import logging
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from pipeline.db import get_all_summaries, get_summary, get_all_filings
from pipeline.config import BASE_DIR

logger = logging.getLogger(__name__)

app = FastAPI(title="Concall Pipeline API", version="1.0.0")


# ── WebSocket manager ─────────────────────────────────────────────────────────

class _WSManager:
    def __init__(self):
        self._clients: list[WebSocket] = []

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self._clients.append(ws)
        logger.info(f"WS client connected ({len(self._clients)} total)")

    def disconnect(self, ws: WebSocket):
        if ws in self._clients:
            self._clients.remove(ws)
        logger.info(f"WS client disconnected ({len(self._clients)} total)")

    async def broadcast(self, payload: dict):
        dead: list[WebSocket] = []
        for ws in list(self._clients):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)

    @property
    def count(self) -> int:
        return len(self._clients)


manager = _WSManager()


# ── WebSocket endpoint ────────────────────────────────────────────────────────

@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await manager.connect(ws)
    # Replay latest 20 summaries so a fresh client sees existing data immediately
    try:
        existing = get_all_summaries(limit=20)
        for row in reversed(existing):
            data = json.loads(row["data"]) if isinstance(row["data"], str) else row["data"]
            await ws.send_json({
                "type": "summary",
                "data": {**data, "_id": row["id"], "_created_at": row["created_at"]},
            })
        await ws.send_json({"type": "ready", "count": len(existing)})
    except Exception as exc:
        logger.warning(f"Error sending history to new client: {exc}")

    try:
        while True:
            await ws.receive_text()  # keep-alive ping/pong
    except WebSocketDisconnect:
        manager.disconnect(ws)


# ── REST endpoints ────────────────────────────────────────────────────────────

@app.get("/api/summaries")
async def list_summaries_endpoint(limit: int = 50):
    rows = get_all_summaries(limit=min(limit, 200))
    result = []
    for r in rows:
        try:
            data = json.loads(r["data"]) if isinstance(r["data"], str) else r["data"]
            result.append({
                "id":              r["id"],
                "symbol":          r["symbol"],
                "company":         r["company"],
                "quarter":         r["quarter"],
                "call_date":       r["call_date"],
                "source":          r["source"],
                "created_at":      r["created_at"],
                "tldr":            data.get("tldr", []),
                "sentiment_score": data.get("sentiment_score", 0.5),
            })
        except Exception:
            pass
    return result


@app.get("/api/summaries/{sid}")
async def get_summary_endpoint(sid: str):
    row = get_summary(sid)
    if not row:
        return JSONResponse({"error": "Not found"}, status_code=404)
    data = json.loads(row["data"]) if isinstance(row["data"], str) else row["data"]
    return data


@app.get("/api/filings")
async def list_filings_endpoint():
    return get_all_filings(limit=100)


@app.get("/api/status")
async def status_endpoint():
    return {
        "status": "ok",
        "ws_clients": manager.count,
        "summaries": len(get_all_summaries(limit=1000)),
    }


# ── Called by pipeline after each summary is produced ────────────────────────

async def broadcast_new_summary(summary: dict):
    await manager.broadcast({"type": "summary", "data": summary})


# ── Frontend static files (mounted last so API routes take priority) ──────────

_frontend = BASE_DIR / "frontend"
if _frontend.exists():
    app.mount("/", StaticFiles(directory=str(_frontend), html=True), name="frontend")
