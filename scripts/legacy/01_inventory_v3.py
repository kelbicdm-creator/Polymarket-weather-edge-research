#!/usr/bin/env python3
"""
01_inventory_v3.py — incremental save, resilient fetch.

Saves raw markets to disk every 10 pages. On crash/interrupt, restart
from last saved offset.
"""

import os
import re
import json
import time
import requests
import pandas as pd
from datetime import datetime

GAMMA_URL = "https://gamma-api.polymarket.com/markets"
PAGE_SIZE = 500
MAX_PAGES = 200
RAW_CACHE = "markets_raw_cache.jsonl"
OUTPUT_CSV = "weather_markets_v2.csv"

STRICT_WEATHER_PATTERNS = [
    r"\bhigh(?:est)?\s+temp(?:erature)?\b",
    r"\blow(?:est)?\s+temp(?:erature)?\b",
    r"\bwarmest\s+(?:day|temp)\b",
    r"\bcoldest\s+(?:day|temp)\b",
    r"\bhottest\s+(?:day|temp)\b",
    r"\binches?\s+of\s+(?:snow|rain|precipitation)\b",
    r"\bsnow(?:fall)?\s+(?:in|at|of)\b",
    r"\brain(?:fall)?\s+(?:in|at|of)\b",
    r"\btemp(?:erature)?\s+(?:in|at|reach|exceed|above|below)\b",
    r"\btornado\s+(?:touch|warning|watch|hit|in)\b",
    r"\bhurricane\s+(?:season|category|landfall|named|form|make landfall)\b",
    r"\bnamed\s+storm\b",
    r"\btropical\s+(?:storm|depression|cyclone)\b",
    r"\bblizzard\s+(?:warning|watch|hit)\b",
    r"\bwildfire\b", r"\bnoaa\b", r"\bnws\b",
    r"\b(?:global|average)\s+temperature\b",
]

EXCLUDE_PATTERNS = [
    r"\bnba\b", r"\bnhl\b", r"\bnfl\b", r"\bmlb\b", r"\bmls\b",
    r"\bvs\.?\b", r"\bspread\b", r"\bmoneyline\b",
    r"\bcarolina hurricanes\b", r"\bmiami heat\b",
    r"\bsenators\b", r"\bflyers\b", r"\bislanders\b", r"\bblackhawks\b",
    r"\biran\b", r"\bceasefire\b",
    r"\belection\b", r"\btrump\b", r"\bbiden\b",
    r"\bsupreme leader\b",
]

RE_STRICT = [re.compile(p, re.IGNORECASE) for p in STRICT_WEATHER_PATTERNS]
RE_EXCLUDE = [re.compile(p, re.IGNORECASE) for p in EXCLUDE_PATTERNS]


def is_weather(m: dict) -> bool:
    text = f"{m.get('question','')} {m.get('slug','')}"
    if any(p.search(text) for p in RE_EXCLUDE):
        return False
    return any(p.search(text) for p in RE_STRICT)


def fetch_page(offset: int, timeout: int = 30):
    r = requests.get(
        GAMMA_URL,
        params={"limit": PAGE_SIZE, "offset": offset, "closed": "true",
                "order": "endDate", "ascending": "false"},
        timeout=timeout,
    )
    r.raise_for_status()
    return r.json()


def main():
    # Resume from cache if exists
    start_page = 0
    if os.path.exists(RAW_CACHE):
        with open(RAW_CACHE) as f:
            cached_lines = sum(1 for _ in f)
        start_page = cached_lines // PAGE_SIZE
        print(f"Resuming from page {start_page} (cached {cached_lines} markets)")
    else:
        open(RAW_CACHE, "w").close()

    t0 = time.time()
    cache_f = open(RAW_CACHE, "a")
    consec_empty = 0

    for page in range(start_page, MAX_PAGES):
        offset = page * PAGE_SIZE
        success = False
        for attempt in range(3):
            try:
                batch = fetch_page(offset, timeout=30 + attempt * 15)
                success = True
                break
            except Exception as e:
                print(f"  page {page} attempt {attempt+1}: {e}")
                time.sleep(3 * (attempt + 1))
        if not success:
            print(f"  page {page}: FAILED after retries, skipping")
            time.sleep(5)
            continue

        if not batch:
            consec_empty += 1
            print(f"  page {page}: empty (consec={consec_empty})")
            if consec_empty >= 2:
                print("  two empty pages, stopping")
                break
            continue
        consec_empty = 0

        for m in batch:
            cache_f.write(json.dumps(m, default=str) + "\n")
        cache_f.flush()

        if page % 5 == 0:
            print(f"  page {page}: +{len(batch)} ({time.time()-t0:.0f}s)")
        time.sleep(0.3)

    cache_f.close()
    print(f"\nFetching done in {time.time()-t0:.0f}s")

    # Load all cached, filter
    print("Loading cache and filtering...")
    markets = []
    with open(RAW_CACHE) as f:
        for line in f:
            try:
                markets.append(json.loads(line))
            except Exception:
                pass
    print(f"Total cached: {len(markets)}")

    weather = [m for m in markets if is_weather(m)]
    print(f"True weather markets: {len(weather)}")

    rows = []
    for m in weather:
        rows.append({
            "id": m.get("id"), "slug": m.get("slug"),
            "question": m.get("question"),
            "createdAt": m.get("createdAt"),
            "endDate": m.get("endDate"),
            "volumeNum": m.get("volumeNum"),
            "outcomes": m.get("outcomes"),
            "outcomePrices": m.get("outcomePrices"),
            "conditionId": m.get("conditionId"),
            "umaResolutionStatus": m.get("umaResolutionStatus"),
        })
    df = pd.DataFrame(rows)
    df["volumeNum"] = pd.to_numeric(df["volumeNum"], errors="coerce")
    df = df.sort_values("volumeNum", ascending=False)
    df.to_csv(OUTPUT_CSV, index=False)

    print(f"\nSaved -> {OUTPUT_CSV}")
    print(f"  vol > $5k:  {(df['volumeNum']>5000).sum()}")
    print(f"  vol > $20k: {(df['volumeNum']>20000).sum()}")
    print(f"  vol > $50k: {(df['volumeNum']>50000).sum()}")

    print("\n=== TOP 30 ===")
    for _, r in df.head(30).iterrows():
        ed = str(r['endDate'])[:10] if r['endDate'] else 'N/A'
        print(f"  ${r['volumeNum']:>10.0f}  {ed}  {str(r['question'])[:90]}")


if __name__ == "__main__":
    main()
