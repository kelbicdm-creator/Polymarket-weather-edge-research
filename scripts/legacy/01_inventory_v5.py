#!/usr/bin/env python3
"""
01_inventory_v5.py — simple one-pass with proper early-stop.

Logic:
- order=endDate desc, start offset=0
- Pull page by page, parse endDate on each
- Stop when we encounter markets with endDate < today - 12 months
- Or when pulled more than MAX_PAGES (hard cap)
- Incremental cache, resume-friendly
"""

import os, re, json, time, requests
import pandas as pd
from datetime import datetime, timedelta, timezone

GAMMA_URL  = "https://gamma-api.polymarket.com/markets"
PAGE_SIZE  = 500
MAX_PAGES  = 500   # safety cap (250k markets max)
RAW_CACHE  = "markets_raw_cache_v5.jsonl"
OUTPUT_CSV = "weather_markets_v4.csv"   # keep same name for edge script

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
            print(f"    offset={offset} try {attempt+1} err: {type(e).__name__}")
            time.sleep(backoff); backoff *= 2
    return None


def get_min_end_date(batch):
    dates = []
    for m in batch:
        ed = m.get("endDate")
        if ed:
            try:
                dates.append(pd.to_datetime(ed, utc=True, errors="coerce"))
            except: pass
    dates = [d for d in dates if pd.notna(d)]
    return min(dates) if dates else None


def main():
    # Resume from cache
    start_page = 0
    if os.path.exists(RAW_CACHE):
        with open(RAW_CACHE) as f:
            start_page = sum(1 for _ in f) // PAGE_SIZE
        print(f"Resuming from page {start_page}")
    else:
        open(RAW_CACHE, "w").close()

    today_utc = pd.Timestamp.now(tz="UTC")
    stop_date = today_utc - timedelta(days=380)   # 12.5 months back
    print(f"Will stop when reaching endDate < {stop_date.date()}")

    cache_f = open(RAW_CACHE, "a")
    t0 = time.time()
    empty_streak = 0
    old_streak = 0

    for page in range(start_page, MAX_PAGES):
        offset = page * PAGE_SIZE
        batch = fetch_page(offset)
        if batch is None:
            print(f"  page {page}: FAILED after retries")
            time.sleep(10)
            continue

        if not batch:
            empty_streak += 1
            print(f"  page {page}: empty (streak={empty_streak})")
            if empty_streak >= 3: print("  stopping: empty pages"); break
            continue
        empty_streak = 0

        for m in batch:
            cache_f.write(json.dumps(m, default=str) + "\n")
        cache_f.flush()

        min_ed = get_min_end_date(batch)
        if min_ed and min_ed < stop_date:
            old_streak += 1
            print(f"  page {page}: min endDate={min_ed.date()} < {stop_date.date()} (streak={old_streak})")
            if old_streak >= 2: print("  stopping: reached old markets"); break
        else:
            old_streak = 0

        if page % 10 == 0:
            print(f"  page {page}: +{len(batch)}  min_end={min_ed.date() if min_ed else '?'}  ({time.time()-t0:.0f}s)")
        time.sleep(0.3)

    cache_f.close()
    print(f"\nFetch done in {time.time()-t0:.0f}s")

    # Load all
    print("Loading cache...")
    markets = []
    with open(RAW_CACHE) as f:
        for line in f:
            try: markets.append(json.loads(line))
            except: pass
    print(f"Cached total: {len(markets)}")

    # Dedupe
    seen = set(); dedup = []
    for m in markets:
        mid = m.get("id")
        if mid and mid not in seen:
            seen.add(mid); dedup.append(m)
    print(f"After dedupe: {len(dedup)}")

    # Filter weather
    weather = [m for m in dedup if is_weather(m)]
    print(f"Weather: {len(weather)}")

    # Build rows
    today = pd.Timestamp.now(tz="UTC")
    cutoff_resolved = today - timedelta(days=3)

    rows = []
    for m in weather:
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

    # Must be past, must have token_id, must be cleanly resolved
    df["is_past"] = df["endDate_parsed"] < cutoff_resolved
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
