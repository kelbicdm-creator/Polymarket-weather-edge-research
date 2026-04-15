#!/usr/bin/env python3
"""
02_edge_analysis_v2.py — Edge analysis with monitoring + robust fetching

Fixes v1:
- Mesonet CSV parser robust to header variations
- 503 retries with exponential backoff
- Saves intermediate CSV every 20 markets (no progress loss)
- Telegram status bot: posts progress every 50 markets
- Works only on parsable + high-volume subset to save time

Usage:
  export TELEGRAM_BOT_TOKEN="..."
  export TELEGRAM_CHAT_ID="..."
  python 02_edge_analysis_v2.py
"""

import os
import re
import time
import json
import sys
import requests
import pandas as pd
import numpy as np
from io import StringIO
from datetime import datetime, timedelta
from scipy.stats import norm

TG_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TG_CHAT  = os.environ.get("TELEGRAM_CHAT_ID", "")

INPUT_CSV  = "weather_markets_v2.csv"
OUTPUT_CSV = "edge_results.csv"

CITY_COORDS = {
    "nyc": ("KNYC", "New York"),
    "new york": ("KNYC", "New York"),
    "central park": ("KNYC", "New York"),
    "chicago": ("KORD", "Chicago"),
    "los angeles": ("KLAX", "LA"),
    "la ": ("KLAX", "LA"),
    "miami": ("KMIA", "Miami"),
    "boston": ("KBOS", "Boston"),
    "denver": ("KDEN", "Denver"),
    "seattle": ("KSEA", "Seattle"),
    "atlanta": ("KATL", "Atlanta"),
    "houston": ("KIAH", "Houston"),
    "phoenix": ("KPHX", "Phoenix"),
    "dallas": ("KDFW", "Dallas"),
    "philadelphia": ("KPHL", "Philly"),
    "philly": ("KPHL", "Philly"),
    "washington": ("KDCA", "DC"),
    "dc ": ("KDCA", "DC"),
    "austin": ("KAUS", "Austin"),
    "san francisco": ("KSFO", "SF"),
    "portland": ("KPDX", "Portland"),
}

FORECAST_STD_F = 3.0     # T-24h typical skill
SPREAD_COST   = 0.02     # 2% assumed bid-ask


def tg_send(msg: str):
    if not TG_TOKEN or not TG_CHAT:
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
            json={"chat_id": TG_CHAT, "text": msg, "parse_mode": "HTML"},
            timeout=10,
        )
    except Exception:
        pass


def parse_question(q: str) -> dict | None:
    ql = q.lower()
    city = None
    for c in CITY_COORDS:
        if c in ql:
            city = c.strip()
            break
    if city is None:
        return None

    m_temp = re.search(r"(\d+(?:\.\d+)?)\s*(?:°|degrees?|\bf\b|fahrenheit)", ql)
    m_snow = re.search(r"(\d+(?:\.\d+)?)\s*inch(?:es)?", ql)

    if m_temp:
        threshold = float(m_temp.group(1))
        if any(w in ql for w in ["low", "cold", "min", "freez"]):
            metric = "low_temp"
        else:
            metric = "high_temp"
    elif m_snow:
        threshold = float(m_snow.group(1))
        metric = "snow"
    else:
        return None

    if any(w in ql for w in ["below", "less than", "under", "lower than"]):
        comparator = "lt"
    else:
        comparator = "gt"

    return {"city": city, "metric": metric, "threshold": threshold, "comparator": comparator}


def get_mesonet(station: str, start_dt: datetime, end_dt: datetime, retries: int = 3) -> pd.DataFrame:
    """Robust Iowa Mesonet fetch with retries + flexible parser."""
    url = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"
    params = {
        "station": station, "data": "tmpf",
        "year1": start_dt.year, "month1": start_dt.month, "day1": start_dt.day,
        "year2": end_dt.year, "month2": end_dt.month, "day2": end_dt.day,
        "tz": "Etc/UTC", "format": "onlycomma", "latlon": "no",
        "missing": "M", "trace": "T", "direct": "no", "report_type": "3",
    }
    backoff = 2
    for attempt in range(retries):
        try:
            r = requests.get(url, params=params, timeout=45)
            if r.status_code == 503:
                time.sleep(backoff)
                backoff *= 2
                continue
            r.raise_for_status()
            text = r.text
            # Skip metadata lines (start with #)
            lines = [l for l in text.split("\n") if l and not l.startswith("#")]
            if len(lines) < 2:
                return pd.DataFrame()
            df = pd.read_csv(StringIO("\n".join(lines)))
            # normalize column names
            df.columns = [c.strip().lower() for c in df.columns]
            # find time column
            time_col = next((c for c in df.columns if c in ("valid", "time", "datetime")), None)
            temp_col = next((c for c in df.columns if c in ("tmpf", "temp", "temperature")), None)
            if not time_col or not temp_col:
                return pd.DataFrame()
            df["valid"] = pd.to_datetime(df[time_col], errors="coerce")
            df["tmpf"] = pd.to_numeric(df[temp_col], errors="coerce")
            return df.dropna(subset=["valid", "tmpf"])
        except requests.HTTPError:
            time.sleep(backoff); backoff *= 2
        except Exception:
            return pd.DataFrame()
    return pd.DataFrame()


def implied_prob(parsed: dict, obs_high: float, obs_low: float) -> float | None:
    if parsed["metric"] == "high_temp":
        fcst = obs_high
    elif parsed["metric"] == "low_temp":
        fcst = obs_low
    else:
        return None
    z = (parsed["threshold"] - fcst) / FORECAST_STD_F
    p_yes = 1 - norm.cdf(z) if parsed["comparator"] == "gt" else norm.cdf(z)
    return float(p_yes)


def parse_prices(s) -> tuple[float, float] | None:
    if not s or (isinstance(s, float) and np.isnan(s)):
        return None
    try:
        prices = json.loads(s) if isinstance(s, str) else s
        return float(prices[0]), float(prices[1])
    except Exception:
        return None


def main():
    df = pd.read_csv(INPUT_CSV)
    print(f"Loaded {len(df)} markets")

    df["parsed"] = df["question"].astype(str).apply(parse_question)
    df = df[df["parsed"].notna()].copy()

    df["prices"] = df["outcomePrices"].apply(parse_prices)
    df = df[df["prices"].notna()].copy()
    df["yes_close"] = df["prices"].apply(lambda p: p[0])
    df["actual_yes"] = df["yes_close"] > 0.5

    df["volumeNum"] = pd.to_numeric(df["volumeNum"], errors="coerce")
    # Only temp markets for phase 1 (snow requires different obs data)
    df = df[df["parsed"].apply(lambda p: p["metric"] in ("high_temp", "low_temp"))]
    df = df[df["volumeNum"] > 5000].copy()
    df = df.sort_values("volumeNum", ascending=False).reset_index(drop=True)

    print(f"Filtered to {len(df)} temp markets with vol > $5k")
    tg_send(f"🌤 Edge analysis started\nMarkets to process: {len(df)}")

    results = []
    t_start = time.time()
    for i, row in df.iterrows():
        try:
            parsed = row["parsed"]
            end_dt = pd.to_datetime(row["endDate"], errors="coerce")
            if pd.isna(end_dt):
                continue
            station, city_name = CITY_COORDS[parsed["city"]]

            obs = get_mesonet(station, end_dt - timedelta(days=1), end_dt + timedelta(days=1))
            if obs.empty:
                continue

            day_obs = obs[obs["valid"].dt.date == end_dt.date()]
            if len(day_obs) < 4:
                continue
            obs_high = day_obs["tmpf"].max()
            obs_low  = day_obs["tmpf"].min()

            ip = implied_prob(parsed, obs_high, obs_low)
            if ip is None:
                continue
            mp = row["yes_close"]
            edge = ip - mp
            outcome = 1.0 if bool(row["actual_yes"]) else 0.0

            if ip > mp:
                pnl = (outcome - mp) - SPREAD_COST
                side = "YES"
            else:
                pnl = ((1 - outcome) - (1 - mp)) - SPREAD_COST
                side = "NO"

            results.append({
                "question": row["question"][:100], "city": city_name,
                "metric": parsed["metric"], "threshold": parsed["threshold"],
                "comparator": parsed["comparator"],
                "endDate": str(end_dt.date()),
                "obs_high": obs_high, "obs_low": obs_low,
                "implied_prob": ip, "market_prob": mp, "edge": edge,
                "actual_yes": bool(row["actual_yes"]),
                "side": side, "pnl": pnl, "volume": row["volumeNum"],
            })

            # Save intermediate every 20
            if len(results) % 20 == 0 and results:
                pd.DataFrame(results).to_csv(OUTPUT_CSV, index=False)

            # Telegram status every 50
            if len(results) % 50 == 0 and results:
                rdf = pd.DataFrame(results)
                elapsed = time.time() - t_start
                rate = len(results) / elapsed * 60
                tg_send(
                    f"📊 Progress: {len(results)}/{len(df)}\n"
                    f"Rate: {rate:.1f}/min\n"
                    f"Mean PnL: {rdf['pnl'].mean()*100:+.2f}%\n"
                    f"Hit rate: {(rdf['pnl']>0).mean()*100:.0f}%\n"
                    f"Abs edge: {rdf['edge'].abs().mean()*100:.1f}%"
                )

            print(f"  [{len(results):4d}/{len(df)}] {city_name:8s} {parsed['metric']:10s} "
                  f"thr={parsed['threshold']:5.1f} mkt={mp:.2f} fcst={ip:.2f} "
                  f"edge={edge:+.2f} pnl={pnl:+.3f}")
            time.sleep(0.8)
        except KeyboardInterrupt:
            print("\nInterrupted, saving partial results...")
            break
        except Exception as e:
            print(f"  row {i} error: {e}")
            continue

    if not results:
        print("No results."); tg_send("❌ Edge analysis: no results"); sys.exit(1)

    rdf = pd.DataFrame(results)
    rdf.to_csv(OUTPUT_CSV, index=False)

    summary = (
        f"✅ Edge analysis DONE\n"
        f"N: {len(rdf)}\n"
        f"Mean |edge|: {rdf['edge'].abs().mean()*100:.2f}%\n"
        f"Mean PnL: {rdf['pnl'].mean()*100:+.3f}%\n"
        f"Median PnL: {rdf['pnl'].median()*100:+.3f}%\n"
        f"Hit rate: {(rdf['pnl']>0).mean()*100:.1f}%\n"
        f"Total $: ${rdf['pnl'].sum():+.2f}\n"
        f"Discounted (×0.7): {rdf['pnl'].mean()*0.7*100:+.3f}%"
    )
    print("\n" + "=" * 60)
    print(summary)
    print("=" * 60)
    tg_send(summary)

    # By city
    print("\n=== BY CITY ===")
    by_city = rdf.groupby("city").agg(n=("pnl","size"), mean_pnl=("pnl","mean"),
                                       hit=("pnl", lambda x: (x>0).mean())).sort_values("n", ascending=False)
    print(by_city.to_string())


if __name__ == "__main__":
    main()
