import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).parent.parent
DATA_DIR = BASE_DIR / "data"
FILINGS_DIR = DATA_DIR / "filings"
TRANSCRIPTS_DIR = DATA_DIR / "transcripts"
SUMMARIES_DIR = DATA_DIR / "summaries"

for d in [FILINGS_DIR, TRANSCRIPTS_DIR, SUMMARIES_DIR]:
    d.mkdir(parents=True, exist_ok=True)

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "gemini")
POLL_INTERVAL = int(os.getenv("POLL_INTERVAL", "300"))
PORT = int(os.getenv("PORT", "8000"))

# NSE symbol -> BSE code + metadata
WATCHLIST = {
    "HDFCBANK":  {"bse": "500180", "name": "HDFC Bank Ltd",                   "sector": "Banking"},
    "TCS":       {"bse": "532540", "name": "Tata Consultancy Services Ltd",    "sector": "IT"},
    "MARUTI":    {"bse": "532500", "name": "Maruti Suzuki India Ltd",          "sector": "Auto"},
    "SUNPHARMA": {"bse": "524715", "name": "Sun Pharmaceutical Industries Ltd","sector": "Pharma"},
    "RELIANCE":  {"bse": "500325", "name": "Reliance Industries Ltd",          "sector": "Conglomerate"},
    "INFY":      {"bse": "500209", "name": "Infosys Ltd",                      "sector": "IT"},
    "ICICIBANK": {"bse": "532174", "name": "ICICI Bank Ltd",                   "sector": "Banking"},
}

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)

# Omit Accept-Encoding so httpx handles decompression automatically.
# Sending it explicitly caused brotli-encoded responses to arrive undecoded.
NSE_HEADERS = {
    "User-Agent": _UA,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Connection": "keep-alive",
    "Referer": "https://www.nseindia.com/",
}

BSE_HEADERS = {
    "User-Agent": _UA,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.bseindia.com/",
    "Origin": "https://www.bseindia.com",
}

BSE_HOME_HEADERS = {
    "User-Agent": _UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

CONCALL_KEYWORDS = [
    "transcript", "concall", "con call", "conference call",
    "analyst meet", "investor meet", "earnings call",
    "analyst/institutional investor meet",
]
