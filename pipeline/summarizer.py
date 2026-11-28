"""Stage 3 — AI Summary.

Sends the extracted transcript text to an LLM and returns a structured
JSON summary + human-readable Markdown. Supports Gemini (default) and Groq.
"""
import json
import logging
import re

from pipeline.config import GEMINI_API_KEY, GROQ_API_KEY, LLM_PROVIDER

logger = logging.getLogger(__name__)

# Max chars to send in a single LLM call.
# Gemini 1.5 Flash supports ~1M tokens (~4M chars) — this is very conservative.
_MAX_CHARS = 800_000
_CHUNK_SIZE = 200_000  # chars per chunk when map-reducing


# ── Prompt templates ──────────────────────────────────────────────────────────

_SYSTEM = """\
You are a senior equity research analyst specializing in Indian listed companies.
Your task: produce a faithful, structured summary of an earnings concall transcript.

STRICT RULES — do not break these:
1. NEVER invent, hallucinate, or infer any fact not explicitly stated in the transcript.
2. If information for a field is absent in the transcript, return an empty list [] or empty string "".
3. Every number, metric, forward-looking statement, and analyst question must come from the transcript verbatim or as a close paraphrase.
4. For sentiment_score: 0.0 = management tone explicitly cautious/negative, 1.0 = explicitly optimistic/bullish. Base it ONLY on what management actually said.
"""

_USER_TEMPLATE = """\
Below is the full transcript of {company} ({symbol}) {quarter} earnings concall.

TRANSCRIPT:
---
{transcript}
---

Return a single valid JSON object with the following schema (no markdown code fences, just raw JSON):

{{
  "company": "full legal name",
  "scrip_code": "BSE code",
  "nse_symbol": "NSE ticker",
  "quarter": "e.g. Q2 FY26",
  "call_date": "YYYY-MM-DD",
  "source": "{source}",
  "source_url": "{source_url}",
  "tldr": ["3-5 short bullet strings summarising the call"],
  "management_commentary": ["key highlights and tone from management"],
  "guidance": ["forward-looking statements and targets mentioned"],
  "segment_performance": [{{"segment": "name", "notes": "performance details"}}],
  "key_metrics": [{{"metric": "name", "value": "figure with unit", "context": "YoY/QoQ or other context"}}],
  "notable_qa": [{{"question": "analyst question", "answer": "management answer", "asked_by": "analyst name or firm if mentioned"}}],
  "risks": ["risk or concern raised on the call"],
  "sentiment_score": 0.0,
  "markdown_summary": "FULL markdown string with these sections:\\n## TL;DR\\n## Management Commentary\\n## Guidance & Outlook\\n## Segment Performance\\n## Key Numbers\\n## Notable Q&A\\n## Risks & Concerns"
}}

Fill every field. Use ONLY information from the transcript above.
"""

_CHUNK_PROMPT = """\
Summarise this SECTION of an earnings concall transcript.
Preserve all numbers, forward-looking statements, analyst questions, and management answers exactly.
Keep it dense — do not drop key facts.

SECTION:
---
{chunk}
---
"""

_MERGE_PROMPT = """\
Below are summaries of consecutive sections of the same concall transcript for {company} ({symbol}) {quarter}.
Merge them into one coherent, non-redundant narrative.
Preserve all numbers, statements, and Q&A details.

SECTION SUMMARIES:
---
{merged_chunks}
---
"""


# ── Public API ────────────────────────────────────────────────────────────────

def summarize(transcript: str, symbol: str, company: str, quarter: str,
              call_date: str, source: str, source_url: str) -> dict:
    """Return a structured summary dict for the given transcript."""
    if not GEMINI_API_KEY and not GROQ_API_KEY:
        raise ValueError(
            "No LLM API key found. Add GEMINI_API_KEY or GROQ_API_KEY to your .env file."
        )

    if len(transcript) > _MAX_CHARS:
        logger.info(f"Transcript is {len(transcript)} chars — using map-reduce")
        transcript = _map_reduce(transcript, symbol, company, quarter)

    prompt = _USER_TEMPLATE.format(
        company=company, symbol=symbol, quarter=quarter,
        transcript=transcript, source=source, source_url=source_url,
    )

    raw = _llm(prompt)
    result = _parse_json(raw)

    # Back-fill metadata in case LLM left fields empty
    result.setdefault("company", company)
    result.setdefault("nse_symbol", symbol)
    result.setdefault("quarter", quarter)
    result.setdefault("call_date", call_date)
    result.setdefault("source", source)
    result.setdefault("source_url", source_url)
    result.setdefault("sentiment_score", 0.5)

    logger.info(f"Summary complete for {symbol} {quarter} — sentiment={result.get('sentiment_score')}")
    return result


# ── LLM backends ──────────────────────────────────────────────────────────────

def _llm(prompt: str) -> str:
    provider = LLM_PROVIDER.lower()
    if provider == "groq" and GROQ_API_KEY:
        return _groq(prompt)
    if GEMINI_API_KEY:
        return _gemini(prompt)
    if GROQ_API_KEY:
        return _groq(prompt)
    raise RuntimeError("No LLM provider available")


def _gemini(prompt: str) -> str:
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=GEMINI_API_KEY)
    response = client.models.generate_content(
        model="gemini-3.5-flash",
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=_SYSTEM,
            temperature=0.1,
            max_output_tokens=8192,
        ),
    )
    return response.text


def _groq(prompt: str) -> str:
    from groq import Groq
    client = Groq(api_key=GROQ_API_KEY)
    completion = client.chat.completions.create(
        model="qwen/qwen3.8-27b",
        messages=[
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": prompt},
        ],
        temperature=0.1,
        max_tokens=8192,
    )
    return completion.choices[0].message.content


# ── Map-reduce for very long transcripts ─────────────────────────────────────

def _map_reduce(transcript: str, symbol: str, company: str, quarter: str) -> str:
    """Chunk → summarise each → merge into single condensed transcript."""
    chunks = [transcript[i:i+_CHUNK_SIZE] for i in range(0, len(transcript), _CHUNK_SIZE)]
    logger.info(f"Map-reduce: {len(chunks)} chunks for {symbol}")

    chunk_summaries = []
    for i, chunk in enumerate(chunks):
        logger.info(f"  Summarising chunk {i+1}/{len(chunks)}")
        try:
            chunk_summaries.append(_llm(_CHUNK_PROMPT.format(chunk=chunk)))
        except Exception as exc:
            logger.warning(f"  Chunk {i+1} failed: {exc}")
            chunk_summaries.append(chunk[:5000])  # fall back to raw excerpt

    merged = "\n\n--- NEXT SECTION ---\n\n".join(chunk_summaries)
    merge_prompt = _MERGE_PROMPT.format(
        company=company, symbol=symbol, quarter=quarter, merged_chunks=merged
    )
    return _llm(merge_prompt)


# ── JSON parsing ──────────────────────────────────────────────────────────────

def _parse_json(text: str) -> dict:
    # Strip markdown code fences the LLM sometimes adds
    text = re.sub(r"^```(?:json)?\s*", "", text.strip())
    text = re.sub(r"\s*```$", "", text.strip())
    # Find the outermost JSON object
    start = text.find("{")
    end = text.rfind("}") + 1
    if start == -1 or end == 0:
        raise ValueError(f"No JSON object found in LLM response:\n{text[:300]}")
    return json.loads(text[start:end])
