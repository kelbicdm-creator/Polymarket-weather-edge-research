#!/usr/bin/env python3
"""
01_inventory_v2.py — Polymarket weather markets inventory (cleaner filter)

Fixes v1 issues:
- "hurricane" matched NHL Carolina Hurricanes
- "heat" matched NBA Miami Heat
- "hot"/"cold" matched everything

Strict mode: require explicit weather phrases, exclude sports/geopolitics.
"""

import requests
import pandas as pd
import time
import sys
import re
from datetime import datetime

GAMMA_URL = "https://gamma-api.polymarket.com/markets"
PAGE_SIZE = 500

# Strict positive signals — explicit weather language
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
    r"\b\d+\s*°?\s*f(?:ahrenheit)?\b.*\b(?:in|at)\b",
    r"\btornado\s+(?:touch|warning|watch|hit|in)\b",
    r"\bhurricane\s+(?:season|category|landfall|named|form|make landfall)\b",
    r"\bnamed\s+storm\b",
    r"\btropical\s+(?:storm|depression|cyclone)\b",
    r"\bblizzard\s+(?:warning|watch|hit)\b",
    r"\bwildfire\b",
    r"\bnoaa\b",
    r"\bnws\b",
    r"\bclimate\b.*\b(?:20\d\d)\b",
    r"\b(?:global|average)\s+temperature\b",
]

# Negative signals — if ANY match, reject regardless
EXCLUDE_PATTERNS = [
    r"\bnba\b", r"\bnhl\b", r"\bnfl\b", r"\bmlb\b", r"\bmls\b",
    r"\bvs\.?\b",                    # "Heat vs. Hornets" etc
    r"\bspread\b", r"\bmoneyline\b",
    r"\bcarolina hurricanes\b",
    r"\bmiami heat\b",
    r"\bheat vs\b", r"\bvs\.?\s+heat\b",
    r"\bhurricanes vs\b", r"\bvs\.?\s+hurricanes\b",
    r"\bsenators\b", r"\bflyers\b", r"\bislanders\b", r"\bblackhawks\b",
    r"\biran\b", r"\bceasefire\b", r"\bstrike\b",
    r"\belection\b", r"\btrump\b", r"\bbiden\b",
    r"\bsupreme leader\b",
]

COMPILED_STRICT = [re.compile(p, re.IGNORECASE) for p in STRICT_WEATHER_PATTERNS]
COMPILED_EXCLUDE = [re.compile(p, re.IGNORECASE) for p in EXCLUDE_PATTERNS]


def is_weather_market(market: dict) -> bool:
    q = str(market.get("question", ""))
    slug = str(market.get("slug", ""))
    text = f"{q} {slug}"

    # Exclude first
    for pat in COMPILED_EXCLUDE:
        if pat.search(text):
            return False

    # Require at least one strict pattern
    for pat in COMPILED_STRICT:
        if pat.search(text):
            return True

    return False


def fetch_all_closed_markets(max_pages: int = 250) -> list:
    all_markets = []
    offset = 0
    for page in range(max_pages):
        try:
            r = requests.get(
                GAMMA_URL,
                params={"limit": PAGE_SIZE, "offset": offset, "closed": "true",
                        "order": "endDate", "ascending": "false"},
                timeout=30,
            )
            r.raise_for_status()
            batch = r.json()
            if not batch:
                break
            all_markets.extend(batch)
            if page % 20 == 0:
                print(f"  page {page}: total={len(all_markets)}")
            offset += PAGE_SIZE
            time.sleep(0.3)
        except Exception as e:
            print(f"  page {page}: error {e}")
            time.sleep(2)
    return all_markets


def main():
    print(f"[{datetime.now()}] Fetching closed markets...")
    markets = fetch_all_closed_markets(max_pages=250)
    print(f"Total fetched: {len(markets)}")

    weather = [m for m in markets if is_weather_market(m)]
    print(f"True weather markets: {len(weather)}")

    rows = []
    for m in weather:
        rows.append({
            "id": m.get("id"), "slug": m.get("slug"),
            "question": m.get("question"),
            "createdAt": m.get("createdAt"),
            "endDate": m.get("endDate"),
            "volumeNum": m.get("volumeNum"),
            "liquidityNum": m.get("liquidityNum"),
            "outcomes": m.get("outcomes"),
            "outcomePrices": m.get("outcomePrices"),
            "conditionId": m.get("conditionId"),
            "umaResolutionStatus": m.get("umaResolutionStatus"),
        })
    df = pd.DataFrame(rows)
    df["volumeNum"] = pd.to_numeric(df["volumeNum"], errors="coerce")
    df = df.sort_values("volumeNum", ascending=False)
    df.to_csv("weather_markets_v2.csv", index=False)

    print(f"\nSaved {len(df)} markets -> weather_markets_v2.csv")
    print(f"\n=== STATS ===")
    print(f"  vol > $5k:   {(df['volumeNum'] > 5000).sum()}")
    print(f"  vol > $20k:  {(df['volumeNum'] > 20000).sum()}")
    print(f"  vol > $50k:  {(df['volumeNum'] > 50000).sum()}")
    print(f"  median vol:  ${df['volumeNum'].median():.0f}")

    print(f"\n=== TOP 30 BY VOLUME (verify filter quality) ===")
    for _, r in df.head(30).iterrows():
        ed = str(r['endDate'])[:10] if r['endDate'] else 'N/A'
        print(f"  ${r['volumeNum']:>10.0f}  {ed}  {str(r['question'])[:90]}")

    print(f"\n=== BOTTOM 10 (verify no edge cases missed) ===")
    for _, r in df.tail(10).iterrows():
        ed = str(r['endDate'])[:10] if r['endDate'] else 'N/A'
        print(f"  ${r['volumeNum']:>10.0f}  {ed}  {str(r['question'])[:90]}")


if __name__ == "__main__":
    main()
