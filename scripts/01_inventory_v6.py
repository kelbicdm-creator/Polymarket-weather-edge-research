#!/usr/bin/env python3
"""
01_inventory_v6.py — stream-filter during fetch to avoid OOM.

Problem in v5: 245k markets in 30 days, 3M in 12 months. json.loads of all
lines blows up 2GB RAM.

Fix: filter is_weather() on-the-fly during fetch. Only write weather markets
to cache. Non-weather lines discarded immediately.
"""

import os, re, json, time, requests
import pandas as pd
from datetime import datetime, timedelta, timezone

GAMMA_URL  = "https://gamma-api.polymarket.com/markets"
PAGE_SIZE  = 500
MAX_PAGES  = 10000
WEATHER_CACHE = "weather_cache_v6.jsonl"
OUTPUT_CSV    = "weather_markets_v4.csv"   # same filename for edge v4

STRICT = [
    r"\bhigh(?:est)?\s+temp(?:erature)?\b",
    r"\blow(?:est)?\s+temp(?:erature)?\b",
    r"\bwarmest\s+(?:day|temp)\b", r"\bcoldest\s+(?:day|temp)\b",
    r"\bhottest\s+(?:day|temp)\b",
    r"\binches?\s+of\s+(?:snow|rain|precipitation)\b",
    r"\bsnow(?:fall)?\s+(?:in|at|of)\b",
    r"\btemp(?:erature)?\s+(?:in|at|reach|exceed|above|below)\b",
    r"\btornado\s+(?:touch|warning|watch|hit|in)\b",
    r"\bhurricane\s+(?:season|category|landfall|named|form|make landfall)\b",
    r"\bnamed\s+storm\b", r"\btropical\s+(?:storm|depression|cyclone)\b",
    r"\bblizzard\s+(?:warning|watch|hit)\b",
    r"\bnoaa\b", r"\bnws\b",
]
EXCLUDE = [
    r"\bnba\b", r"\bnhl\b", r"\bnfl\b", r"\bmlb\b",
    r"\bvs\.?\b", r"\bspread\b",
    r"\bcarolina hurricanes\b", r"\bmiami heat\b",
    r"\bsenators\b", r"\bflyers\b", r"\bislanders\b", r"\bblackhawks\b",
    r"\biran\b", r"\bceasefire\b", r"\belection\b", r"\btrump\b", r"\bbiden\b",
]
RE_STRICT  = [re.compile(p, re.I) for p in STRICT]
RE_EXCLUDE = [re.compile(p, re.I) for p in EXCLUDE]


def is_weather(m):
    t = f"{m.get('question','')} {m.get('slug','')}"
    if any(p.search(t) for p in RE_EXCLUDE): return False
    return any(p.search(t) for p in RE_STRICT)


def fetch_page(offset, retries=4):
    backoff = 3
    for attempt in range(retries):
        try:
            r = requests.get(GAMMA_URL, params={
                "limit": PAGE_SIZE, "offset": offset, "closed": "true",
                "order": "endDate", "ascending": "false",
            }, timeout=30 + attempt*15)
            r.raise_for_status()
            return r.json()
        except Exception as e:
            print(f"    offset={offset} try {attempt+1}: {type(e).__name__}")
            time.sleep(backoff); backoff *= 2
    return None


def main():
    # Resume logic: track last offset processed
    state_file = "inventory_v6_state.json"
    start_offset = 0
    weather_count = 0
    if os.path.exists(state_file):
        with open(state_file) as f:
            s = json.load(f)
            start_offset = s.get("next_offset", 0)
            weather_count = s.get("weather_count", 0)
        print(f"Resuming from offset {start_offset} (weather collected: {weather_count})")

    # Append mode so we don't lose partial progress
    f_cache = open(WEATHER_CACHE, "a")

    # Target: at minimum 6 months back. endDate < today - 180 days means old enough.
    today_utc = pd.Timestamp.now(tz="UTC")
    stop_date = today_utc - timedelta(days=365)
    print(f"Target: collect until min endDate < {stop_date.date()}")

    t0 = time.time()
    old_streak = 0
    total_seen = 0
    last_min_date = None

    offset = start_offset
    for _ in range(MAX_PAGES):
        batch = fetch_page(offset)
        if batch is None:
            print(f"  FAILED at offset {offset}, waiting 15s")
            time.sleep(15); continue
        if not batch:
            print(f"  Empty batch at offset {offset}, stopping"); break

        total_seen += len(batch)
        # On-the-fly filter
        batch_weather = 0
        page_dates = []
        for m in batch:
            ed = m.get("endDate")
            if ed:
                try:
                    d = pd.to_datetime(ed, utc=True, errors="coerce")
                    if pd.notna(d): page_dates.append(d)
                except: pass
            if is_weather(m):
                f_cache.write(json.dumps(m, default=str) + "\n")
                batch_weather += 1
        weather_count += batch_weather
        f_cache.flush()

        min_d = min(page_dates) if page_dates else None
        last_min_date = min_d

        # Save state
        with open(state_file, "w") as f:
            json.dump({"next_offset": offset + PAGE_SIZE,
                       "weather_count": weather_count}, f)

        if (offset // PAGE_SIZE) % 20 == 0:
            elapsed = time.time() - t0
            print(f"  offset={offset}  seen={total_seen}  weather={weather_count}  "
                  f"min_end={min_d.date() if min_d else '?'}  ({elapsed:.0f}s)")

        # Early stop
        if min_d and min_d < stop_date:
            old_streak += 1
            if old_streak >= 3:
                print(f"  Reached target date ({min_d.date()} < {stop_date.date()}), stopping")
                break
        else:
            old_streak = 0

        offset += PAGE_SIZE
        time.sleep(0.25)

    f_cache.close()
    print(f"\nDone fetch. Total seen: {total_seen}, weather collected: {weather_count}")
    print(f"Last endDate seen: {last_min_date.date() if last_min_date else '?'}")

    # Process weather cache (should be manageable size now)
    print("Loading weather cache...")
    markets = []
    with open(WEATHER_CACHE) as f:
        for line in f:
            try: markets.append(json.loads(line))
            except: pass
    print(f"Loaded {len(markets)} weather entries (with dupes)")

    # Dedupe
    seen = set(); dedup = []
    for m in markets:
        mid = m.get("id")
        if mid and mid not in seen:
            seen.add(mid); dedup.append(m)
    print(f"Unique: {len(dedup)}")

    # Build rows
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
