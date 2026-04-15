#!/usr/bin/env python3
"""
01_inventory.py — Polymarket weather markets inventory

Pulls all closed/settled weather-related markets from Polymarket Gamma API,
filters for weather keywords, saves CSV for next phase.

Run: python 01_inventory.py
Output: weather_markets.csv
"""

import requests
import pandas as pd
import time
import sys
from datetime import datetime

GAMMA_URL = "https://gamma-api.polymarket.com/markets"
PAGE_SIZE = 500

# Keywords to identify weather markets in question/slug/category
WEATHER_KEYWORDS = [
    "temperature", "temp", "snow", "rain", "rainfall", "hurricane",
    "tornado", "weather", "hot", "cold", "freeze", "frost", "warm",
    "wind", "storm", "blizzard", "heat", "cyclone", "precipitation",
    "noaa", "nws", "fahrenheit", "celsius", "inches of snow",
    "highest temp", "lowest temp", "warmest", "coldest", "hottest",
    "nyc weather", "chicago weather", "la weather", "miami weather",
]


def is_weather_market(market: dict) -> bool:
    """Check if market is weather-related by keywords."""
    text = " ".join([
        str(market.get("question", "")),
        str(market.get("slug", "")),
        str(market.get("description", "")),
        str(market.get("category", "")),
    ]).lower()
    return any(kw in text for kw in WEATHER_KEYWORDS)


def fetch_all_closed_markets(max_pages: int = 100) -> list:
    """Paginate through all closed markets."""
    all_markets = []
    offset = 0
    for page in range(max_pages):
        try:
            r = requests.get(
                GAMMA_URL,
                params={
                    "limit": PAGE_SIZE,
                    "offset": offset,
                    "closed": "true",
                    "order": "endDate",
                    "ascending": "false",
                },
                timeout=30,
            )
            r.raise_for_status()
            batch = r.json()
            if not batch:
                print(f"  page {page}: empty, stopping")
                break
            all_markets.extend(batch)
            print(f"  page {page}: {len(batch)} markets, total={len(all_markets)}")
            offset += PAGE_SIZE
            time.sleep(0.3)
        except Exception as e:
            print(f"  page {page}: error {e}")
            time.sleep(2)
            continue
    return all_markets


def main():
    print(f"[{datetime.now()}] Fetching closed markets from Polymarket...")
    markets = fetch_all_closed_markets(max_pages=200)
    print(f"Total markets fetched: {len(markets)}")

    weather = [m for m in markets if is_weather_market(m)]
    print(f"Weather markets identified: {len(weather)}")

    if not weather:
        print("ERROR: No weather markets found. Check API response or keywords.")
        sys.exit(1)

    # Normalize to flat dataframe
    rows = []
    for m in weather:
        rows.append({
            "id": m.get("id"),
            "slug": m.get("slug"),
            "question": m.get("question"),
            "category": m.get("category"),
            "createdAt": m.get("createdAt"),
            "startDate": m.get("startDate"),
            "endDate": m.get("endDate"),
            "closedTime": m.get("closedTime"),
            "volume": m.get("volume"),
            "volumeNum": m.get("volumeNum"),
            "liquidity": m.get("liquidity"),
            "liquidityNum": m.get("liquidityNum"),
            "outcomes": m.get("outcomes"),
            "outcomePrices": m.get("outcomePrices"),
            "umaResolutionStatus": m.get("umaResolutionStatus"),
            "active": m.get("active"),
            "closed": m.get("closed"),
            "conditionId": m.get("conditionId"),
            "description": (m.get("description") or "")[:300],
        })

    df = pd.DataFrame(rows)
    df.to_csv("weather_markets.csv", index=False)
    print(f"\nSaved {len(df)} markets -> weather_markets.csv")

    # Quick stats
    print("\n=== INVENTORY STATS ===")
    df["volumeNum"] = pd.to_numeric(df["volumeNum"], errors="coerce")
    print(f"Markets with volume > $5k:  {(df['volumeNum'] > 5000).sum()}")
    print(f"Markets with volume > $20k: {(df['volumeNum'] > 20000).sum()}")
    print(f"Markets with volume > $50k: {(df['volumeNum'] > 50000).sum()}")
    print(f"Median volume: ${df['volumeNum'].median():.0f}")
    print(f"Total volume: ${df['volumeNum'].sum():.0f}")

    # Sample questions to verify filter quality
    print("\n=== SAMPLE QUESTIONS (top 20 by volume) ===")
    top = df.nlargest(20, "volumeNum")[["question", "volumeNum", "endDate"]]
    for _, row in top.iterrows():
        print(f"  ${row['volumeNum']:>10.0f}  {row['endDate'][:10] if row['endDate'] else 'N/A':>10}  {row['question'][:80]}")

    # Decision signal
    print("\n=== DECISION ===")
    n_tradeable = (df["volumeNum"] > 5000).sum()
    if n_tradeable < 30:
        print(f"⚠  Only {n_tradeable} tradeable markets (vol > $5k). Niche too small.")
        print("   Recommendation: STOP, pivot to different niche")
    elif n_tradeable < 100:
        print(f"⚠  {n_tradeable} tradeable markets. Marginal sample size.")
        print("   Recommendation: PROCEED but expect noisy results")
    else:
        print(f"✓  {n_tradeable} tradeable markets. Sufficient sample.")
        print("   Recommendation: PROCEED to phase 2 (NWS forecast collection)")


if __name__ == "__main__":
    main()
