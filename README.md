# Concall Pipeline

Real-time earnings conference-call transcript ingestion, extraction, and AI summarisation for NSE/BSE-listed Indian companies.

## What it does

```
[ NSE / BSE APIs ] → [ PDF Download ] → [ Text Extraction ] → [ AI Summary ] → [ WebSocket + UI ]
```

1. **Watch & Ingest** — polls NSE and BSE every 5 minutes for new concall transcript filings, downloads PDFs, deduplicates across both exchanges
2. **Extract** — converts PDFs to clean text using pdfplumber (PyMuPDF fallback, OCR fallback for scanned PDFs)
3. **AI Summary** — sends the full transcript to Gemini 1.5 Flash and returns a structured JSON summary + Markdown
4. **Serve & Stream** — FastAPI backend with REST endpoints and a WebSocket feed; minimal UI shows summaries live

## Setup

### 1. Clone & install

```bash
git clone <repo>
cd concall-pipeline
python -m venv venv

# Windows
venv\Scripts\pip install -r requirements.txt

# Mac / Linux
venv/bin/pip install -r requirements.txt
```

### 2. Configure

```bash
cp .env.example .env
# Edit .env and set your GEMINI_API_KEY
```

Get a free Gemini API key at https://aistudio.google.com/app/apikey (no credit card required).

Optionally set `GROQ_API_KEY` and `LLM_PROVIDER=groq` to use Llama 3.3 70B via Groq instead.

### 3. Run

```bash
# Windows
start.bat

# Mac / Linux
bash start.sh

# Or directly
python -m pipeline.main
```

Open http://localhost:8001 in your browser.

### 4. Backfill (optional)

Process historical concalls for a company without waiting for a new filing:

```bash
# Fetch last 4 quarters from BSE
python -m pipeline.backfill --symbol HDFCBANK --quarters 4

# Process a local PDF you already have
python -m pipeline.backfill --symbol TCS --file path/to/tcs_q2fy26.pdf
```

## API

| Endpoint | Description |
|---|---|
| `GET /api/summaries` | List all processed summaries (latest first) |
| `GET /api/summaries/{id}` | Full JSON summary for one filing |
| `GET /api/filings` | Pipeline status for all downloaded filings |
| `GET /api/status` | Server health + connected WebSocket clients |
| `WS  /ws` | WebSocket feed — delivers each new summary as `{"type":"summary","data":{...}}` |

## Companies watched

| NSE Symbol | Company | Sector | BSE Code |
|---|---|---|---|
| HDFCBANK | HDFC Bank Ltd | Banking | 500180 |
| TCS | Tata Consultancy Services | IT | 532540 |
| MARUTI | Maruti Suzuki India | Auto | 532500 |
| SUNPHARMA | Sun Pharmaceutical Industries | Pharma | 524715 |
| RELIANCE | Reliance Industries | Conglomerate | 500325 |
| INFY | Infosys Ltd | IT | 500209 |
| ICICIBANK | ICICI Bank Ltd | Banking | 532174 |

Add more companies to `pipeline/config.py` → `WATCHLIST`.

## Summary schema

```json
{
  "company": "HDFC Bank Ltd",
  "scrip_code": "500180",
  "nse_symbol": "HDFCBANK",
  "quarter": "Q2 FY26",
  "call_date": "2025-10-19",
  "source": "NSE",
  "source_url": "https://...",
  "tldr": ["Revenue grew 11% YoY to ₹37,200 Cr", "..."],
  "management_commentary": ["..."],
  "guidance": ["Targeting 14–16% loan growth for FY26", "..."],
  "segment_performance": [{"segment": "Retail", "notes": "CASA ratio at 38.2%"}],
  "key_metrics": [{"metric": "Net Revenue", "value": "₹37,200 Cr", "context": "+11% YoY"}],
  "notable_qa": [{"question": "...", "answer": "...", "asked_by": "Kotak Securities"}],
  "risks": ["Elevated credit costs in MFI segment"],
  "sentiment_score": 0.72,
  "markdown_summary": "## TL;DR\n..."
}
```

Schema improvements over the assignment template:
- **`sentiment_score`** (0–1 float): LLM-grounded management tone signal — immediately actionable for downstream trading systems
- **`markdown_summary`** as a schema field rather than a separate file: keeps the JSON self-contained and simpler to consume
- Both JSON and `.md` are also written to `data/summaries/` for offline use

## Design decisions & trade-offs

### Scraping NSE / BSE
Both exchanges block naive scrapers. NSE requires a session cookie from visiting the homepage first; we refresh it every 15 minutes. BSE is simpler but needs a `Referer` header. We use `httpx` with `follow_redirects=True` and exponential back-off on failures. Rate is capped at ~1 request/1.5 seconds per exchange.

Deduplication uses a SQLite table keyed on `sha256(symbol:source:announcement_id)`. Since the same transcript can appear on both NSE and BSE, the table also stores the PDF hash — if a file with the same hash is already in the cache, it is skipped even if the exchange ID differs.

### LLM choice — Gemini 3.5 Flash
Gemini 3.5 Flash has a large context window (free tier). A full 40-page concall transcript is ~25,000 tokens — well within the limit, so we avoid the complexity of chunking in the common case. A map-reduce path exists as a fallback for unusually large documents (>800K chars). Groq (llama/qwen) is configured as a fallback if Gemini is unavailable.

We set `temperature=0.1` and use a strict system prompt that explicitly forbids invention. All fields default to `[]`/`""` if the LLM finds no relevant data, rather than making up content.

### Real-time architecture
Everything runs in a single Python process using `asyncio`. The watcher loop, the pipeline coroutines, and the FastAPI server all share the same event loop via `asyncio.gather()`. This avoids the complexity of message queues while being sufficient for the polling-based workload. A WebSocket `ConnectionManager` fans out each new summary to all connected browsers.

### What I'd do with more time
- **Replace polling with XBRL push feeds** — both exchanges expose XBRL RSS-style feeds that would let us react in seconds instead of minutes
- **Persistent WebSocket reconnection with sequence IDs** — currently a client that disconnects misses events; a sequence counter + replay would fix this
- **Vector search over summaries** — embed each summary and let users search "who mentioned margin compression in Q2" across all companies
- **Automated PDF → audio** — when only an audio link is filed, use a speech-to-text API (Whisper) and feed the transcript into the existing pipeline
- **Confidence scoring** — flag fields where the LLM had low confidence or where numbers appear only once (vs. repeated by multiple participants)

## Known limitations

- NSE and BSE occasionally change their API response shapes or add anti-bot measures. If scraping suddenly stops working, check the response from `https://www.nseindia.com/api/corporate-announcements?index=equities&symbol=TCS` manually with fresh cookies.
- The PDF URL extraction from NSE announcements relies on the `attchmntFile` field — a minority of filings use a different field name and may be missed.
- OCR quality depends on scan resolution; very low-quality scans may produce garbled text.
- Gemini free tier is rate-limited to 15 RPM — running more than ~15 companies simultaneously will trigger 429 errors. The retry logic handles this, but initial backfill of many companies will be slow.
