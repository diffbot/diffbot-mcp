"""Bounds on caller-supplied row counts and on the size of a tool response."""

import json
from typing import List

MAX_SIZE = 100  # rows or buckets per Knowledge Graph query
MAX_CRAWL_RESULTS = 1000  # rows per crawl urls/results page
MAX_OUTPUT_CHARS = 100_000  # serialized response budget
_NOTE_ALLOWANCE = 500  # room for the truncation note and flag

DQL_HINT = "Narrow the query, limit fields (get:a,b for json, fields for csv), or reduce size."
CRAWL_HINT = "Reduce max_results and page with offset, or narrow url_process_pattern."


def clamp(value: int, low: int, high: int) -> int:
    return max(low, min(int(value), high))


def clamp_size(size: int) -> int:
    return clamp(size, 1, MAX_SIZE)


def _length(value) -> int:
    return len(json.dumps(value, ensure_ascii=False, default=str))


def cap_rows(response: dict, key: str, *, hint: str, limit: int = MAX_OUTPUT_CHARS) -> dict:
    """Drop trailing rows of response[key] until the serialized response fits under limit; unchanged when it already fits."""
    rows = response.get(key)
    if not isinstance(rows, list) or _length(response) <= limit:
        return response
    budget = limit - _length({**response, key: []}) - _NOTE_ALLOWANCE
    kept: List = []
    used = 0
    for row in rows:
        cost = _length(row) + 2  # ", " separator
        if used + cost > budget:
            break
        kept.append(row)
        used += cost
    capped = {**response, key: kept, "truncated": True}
    if "returned" in capped:
        capped["returned"] = len(kept)
    capped["notes"] = [
        *response.get("notes", []),
        f"Output truncated to {len(kept)} of {len(rows)} rows to stay under {limit:,} characters. {hint}",
    ]
    return capped
