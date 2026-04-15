#!/usr/bin/env python3
"""
01_finalize_v6.py — process existing weather_cache_v6.jsonl, build CSV.

Gamma API caps at ~250k offset. We already collected 11.9k weather markets.
Process them into the final CSV for edge analysis.
"""

import os, json
import pandas as pd
from datetime import datetime, timedelta

WEATHER_CACHE = "weather_cache_v6.jsonl"
OUTPUT_CSV    = "weather_markets_v4.csv"


def main():
    if not os.path.exists(WEATHER_CACHE):
        print(f"ERROR: {WEATHER_CACHE} not found"); return

    print("Loading weather cache...")
    markets = []
    with open(WEATHER_CACHE) as f:
        for line in f:
            try: markets.append(json.loads(line))
            except: pass
    print(f"Loaded {len(markets)} entries")

    seen = set(); dedup = []
    for m in markets:
        mid = m.get("id")
        if mid and mid not in seen:
            seen.add(mid); dedup.append(m)
    print(f"Unique: {len(dedup)}")

    today = pd.Timestamp.now(tz="UTC")
    cutoff = today - timedelta(days=3)

    rows = []
    for m in dedup:
        ctids = m.get("clobTokenIds")
        if isinstance(ctids, str):
            try: ctids = json.loads(ctids)
            except: ctids = None
        op = m.get("outcomePrices")
        if isinstance(op, str):
            try: op = json.loads(op)
            except: op = None
        yes_final = None
        if op and len(op) > 0:
            try: yes_final = float(op[0])
            except: pass
        rows.append({
            "id": m.get("id"), "slug": m.get("slug"),
            "question": m.get("question"),
            "endDate": m.get("endDate"),
            "volumeNum": m.get("volumeNum"),
            "yes_token_id": ctids[0] if ctids and len(ctids) > 0 else None,
            "no_token_id":  ctids[1] if ctids and len(ctids) > 1 else None,
            "yes_final_price": yes_final,
            "umaResolutionStatus": m.get("umaResolutionStatus"),
        })

    df = pd.DataFrame(rows)
    df["volumeNum"] = pd.to_numeric(df["volumeNum"], errors="coerce")
    df["yes_final_price"] = pd.to_numeric(df["yes_final_price"], errors="coerce")
    df["endDate_parsed"] = pd.to_datetime(df["endDate"], utc=True, errors="coerce")
    df["is_past"] = df["endDate_parsed"] < cutoff
    df["is_resolved"] = (df["yes_final_price"] < 0.05) | (df["yes_final_price"] > 0.95)
    df["has_token"] = df["yes_token_id"].notna()

    print(f"\n  is_past:      {df['is_past'].sum()}/{len(df)}")
    print(f"  is_resolved:  {df['is_resolved'].sum()}/{len(df)}")
    print(f"  has_token:    {df['has_token'].sum()}/{len(df)}")

    df_good = df[df["is_past"] & df["is_resolved"] & df["has_token"]].copy()
    df_good = df_good.sort_values("volumeNum", ascending=False)
    df_good.to_csv(OUTPUT_CSV, index=False)

    print(f"\nSaved {len(df_good)} usable markets -> {OUTPUT_CSV}")
    print(f"  vol > $5k:   {(df_good['volumeNum']>5000).sum()}")
    print(f"  vol > $20k:  {(df_good['volumeNum']>20000).sum()}")

    print("\n=== endDate distribution ===")
    print(df_good["endDate_parsed"].dt.to_period("M").value_counts().sort_index().to_string())

    print("\n=== TOP 20 ===")
    for _, r in df_good.head(20).iterrows():
        ed = str(r['endDate'])[:10]
        yf = r['yes_final_price']
        print(f"  ${r['volumeNum']:>10.0f}  {ed}  YES={yf:.0f}  {str(r['question'])[:80]}")


if __name__ == "__main__":
    main()
