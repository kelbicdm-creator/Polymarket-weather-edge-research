#!/usr/bin/env python3
"""
02_edge_analysis_v3.py — global cities via Open-Meteo, bucket/range parsing.

Fixes v2:
- Open-Meteo historical API (free, global, no auth)
- Parses 4 question patterns:
    * "X°C or higher"  -> GT
    * "X°C or below"   -> LT
    * "X°C" (no mod)   -> BUCKET (narrow, ~1 unit wide)
    * "between X-Y"    -> RANGE
- Handles both Celsius and Fahrenheit
- Intermediate save every 20, TG updates every 50
- Distribution diagnostics before running
"""

import os
import re
import json
import time
import sys
import requests
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from scipy.stats import norm

TG_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TG_CHAT  = os.environ.get("TELEGRAM_CHAT_ID", "")

INPUT_CSV  = "weather_markets_v2.csv"
OUTPUT_CSV = "edge_results.csv"

# city name -> (lat, lon, display)
CITIES = {
    "new york city":  (40.7128, -74.0060, "NYC"),
    "new york":       (40.7128, -74.0060, "NYC"),
    "nyc":            (40.7128, -74.0060, "NYC"),
    "central park":   (40.7812, -73.9665, "NYC"),
    "chicago":        (41.8781, -87.6298, "Chicago"),
    "los angeles":    (34.0522, -118.2437, "LA"),
    "miami":          (25.7617, -80.1918, "Miami"),
    "boston":         (42.3601, -71.0589, "Boston"),
    "denver":         (39.7392, -104.9903, "Denver"),
    "seattle":        (47.6062, -122.3321, "Seattle"),
    "atlanta":        (33.7490, -84.3880, "Atlanta"),
    "houston":        (29.7604, -95.3698, "Houston"),
    "phoenix":        (33.4484, -112.0740, "Phoenix"),
    "dallas":         (32.7767, -96.7970, "Dallas"),
    "philadelphia":   (39.9526, -75.1652, "Philly"),
    "washington":     (38.9072, -77.0369, "DC"),
    "austin":         (30.2672, -97.7431, "Austin"),
    "san francisco":  (37.7749, -122.4194, "SF"),
    "portland":       (45.5152, -122.6784, "Portland"),
    # International
    "seoul":          (37.5665, 126.9780, "Seoul"),
    "shanghai":       (31.2304, 121.4737, "Shanghai"),
    "beijing":        (39.9042, 116.4074, "Beijing"),
    "tokyo":          (35.6762, 139.6503, "Tokyo"),
    "london":         (51.5074, -0.1278, "London"),
    "paris":          (48.8566, 2.3522, "Paris"),
    "berlin":         (52.5200, 13.4050, "Berlin"),
    "madrid":         (40.4168, -3.7038, "Madrid"),
    "rome":           (41.9028, 12.4964, "Rome"),
    "moscow":         (55.7558, 37.6173, "Moscow"),
    "toronto":        (43.6532, -79.3832, "Toronto"),
    "vancouver":      (49.2827, -123.1207, "Vancouver"),
    "mexico city":    (19.4326, -99.1332, "MexCity"),
    "dubai":          (25.2048, 55.2708, "Dubai"),
    "singapore":      (1.3521, 103.8198, "Singapore"),
    "hong kong":      (22.3193, 114.1694, "HK"),
    "sydney":         (-33.8688, 151.2093, "Sydney"),
    "mumbai":         (19.0760, 72.8777, "Mumbai"),
}

FORECAST_STD_C = 1.7   # T-24h std in Celsius (~3F)
SPREAD_COST   = 0.02


def tg_send(msg: str):
    if not TG_TOKEN or not TG_CHAT: return
    try:
        requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
                      json={"chat_id": TG_CHAT, "text": msg}, timeout=10)
    except Exception: pass


def f_to_c(f: float) -> float:
    return (f - 32) * 5 / 9


def parse_question(q: str) -> dict | None:
    """Return dict with city, lat, lon, kind, threshold_c (and threshold2_c for RANGE)."""
    ql = q.lower()

    # find city (longest match first)
    city = None
    for name in sorted(CITIES, key=len, reverse=True):
        if name in ql:
            city = name
            break
    if city is None: return None

    # RANGE pattern: "between 66-67°F" or "between 42-43°F"
    rng = re.search(r"between\s+(\d+(?:\.\d+)?)\s*[-–]\s*(\d+(?:\.\d+)?)\s*°?\s*(c|f|celsius|fahrenheit)?", ql)
    if rng:
        v1 = float(rng.group(1)); v2 = float(rng.group(2))
        unit = (rng.group(3) or "").lower()
        # default: F if US city mentioned, else C — but better trust "°F"/"°C" if present
        is_f = unit.startswith("f") or ("°f" in q.lower()) or (unit == "" and _is_us_city(city))
        if is_f:
            v1, v2 = f_to_c(v1), f_to_c(v2)
        return {"city": city, "kind": "RANGE",
                "t1": min(v1, v2), "t2": max(v1, v2)}

    # Single threshold pattern
    # Match "X°C or higher", "X°C or below", "X°C" (no modifier)
    m = re.search(r"(\d+(?:\.\d+)?)\s*°?\s*(c|f|celsius|fahrenheit)?\b(\s*or\s+(higher|above|more|below|lower|less))?", ql)
    if not m: return None

    value = float(m.group(1))
    unit = (m.group(2) or "").lower()
    modifier = (m.group(4) or "").lower()
    is_f = unit.startswith("f") or "°f" in q.lower() or (unit == "" and _is_us_city(city))
    tc = f_to_c(value) if is_f else value

    if modifier in ("higher", "above", "more"):
        kind = "GT"
    elif modifier in ("below", "lower", "less"):
        kind = "LT"
    else:
        kind = "BUCKET"  # "will temp be X°C" = P(X-0.5 <= t < X+0.5)

    # high/low determination
    if "lowest" in ql or "minimum" in ql:
        side = "low"
    else:
        side = "high"   # default to high since majority of questions

    lat, lon, disp = CITIES[city]
    return {"city": disp, "lat": lat, "lon": lon, "kind": kind,
            "threshold_c": tc, "side": side,
            "threshold2_c": None}


def _is_us_city(name: str) -> bool:
    return name in {"new york city", "new york", "nyc", "central park", "chicago",
                    "los angeles", "miami", "boston", "denver", "seattle", "atlanta",
                    "houston", "phoenix", "dallas", "philadelphia", "washington",
                    "austin", "san francisco", "portland"}


_OBS_CACHE = {}  # (lat,lon,date) -> (tmax_c, tmin_c)

def get_open_meteo(lat: float, lon: float, date_str: str, retries: int = 3):
    """Fetch daily max/min temperature for a specific date from Open-Meteo archive."""
    key = (round(lat, 3), round(lon, 3), date_str)
    if key in _OBS_CACHE: return _OBS_CACHE[key]

    url = "https://archive-api.open-meteo.com/v1/archive"
    params = {"latitude": lat, "longitude": lon,
              "start_date": date_str, "end_date": date_str,
              "daily": "temperature_2m_max,temperature_2m_min",
              "timezone": "auto"}
    for attempt in range(retries):
        try:
            r = requests.get(url, params=params, timeout=30)
            if r.status_code == 429:
                time.sleep(10 * (attempt + 1)); continue
            r.raise_for_status()
            d = r.json().get("daily", {})
            tmax = d.get("temperature_2m_max", [None])[0]
            tmin = d.get("temperature_2m_min", [None])[0]
            if tmax is None or tmin is None:
                _OBS_CACHE[key] = None; return None
            result = (float(tmax), float(tmin))
            _OBS_CACHE[key] = result
            return result
        except Exception:
            time.sleep(2 * (attempt + 1))
    _OBS_CACHE[key] = None
    return None


def implied_prob(parsed: dict, tmax_c: float, tmin_c: float) -> float | None:
    """P(YES) given forecast (=observed) and assumed forecast std."""
    fcst = tmax_c if parsed["side"] == "high" else tmin_c
    std = FORECAST_STD_C

    if parsed["kind"] == "GT":
        z = (parsed["threshold_c"] - fcst) / std
        return float(1 - norm.cdf(z))
    if parsed["kind"] == "LT":
        z = (parsed["threshold_c"] - fcst) / std
        return float(norm.cdf(z))
    if parsed["kind"] == "BUCKET":
        # 1°C window centered on threshold (or 0.5°F ~0.28°C for US but keep 1°C uniform)
        lo = (parsed["threshold_c"] - 0.5 - fcst) / std
        hi = (parsed["threshold_c"] + 0.5 - fcst) / std
        return float(norm.cdf(hi) - norm.cdf(lo))
    if parsed["kind"] == "RANGE":
        lo = (parsed["t1"] - 0.5 - fcst) / std
        hi = (parsed["t2"] + 0.5 - fcst) / std
        return float(norm.cdf(hi) - norm.cdf(lo))
    return None


def parse_prices(s):
    if not s or (isinstance(s, float) and np.isnan(s)): return None
    try:
        p = json.loads(s) if isinstance(s, str) else s
        return float(p[0]), float(p[1])
    except Exception: return None


def main():
    df = pd.read_csv(INPUT_CSV)
    print(f"Loaded {len(df)} markets")

    # Diagnostics first
    df["endDate_parsed"] = pd.to_datetime(df["endDate"], errors="coerce")
    month_dist = df["endDate_parsed"].dt.to_period("M").value_counts().sort_index()
    print("\n=== endDate distribution (last 12 months) ===")
    print(month_dist.tail(12).to_string())

    df["parsed"] = df["question"].astype(str).apply(parse_question)
    n_parsed = df["parsed"].notna().sum()
    print(f"\nParsed: {n_parsed}/{len(df)} ({100*n_parsed/len(df):.0f}%)")

    df = df[df["parsed"].notna()].copy()
    df["prices"] = df["outcomePrices"].apply(parse_prices)
    df = df[df["prices"].notna()].copy()
    df["yes_close"] = df["prices"].apply(lambda p: p[0])
    df["actual_yes"] = df["yes_close"] > 0.5

    df["volumeNum"] = pd.to_numeric(df["volumeNum"], errors="coerce")
    df = df[df["volumeNum"] > 5000].copy()
    df = df.sort_values("volumeNum", ascending=False).reset_index(drop=True)
    print(f"\nTradeable (vol > $5k, parsed): {len(df)}")

    # Kind distribution
    print("Question kinds:", df["parsed"].apply(lambda p: p["kind"]).value_counts().to_dict())

    # Cap processing to avoid hours-long runs
    MAX_MARKETS = 1500
    if len(df) > MAX_MARKETS:
        print(f"Capping at {MAX_MARKETS} highest-volume markets")
        df = df.head(MAX_MARKETS).copy()

    tg_send(f"🌤 Edge v3 started\nMarkets: {len(df)}")

    results = []
    t0 = time.time()
    for i, row in df.iterrows():
        try:
            p = row["parsed"]
            end_dt = pd.to_datetime(row["endDate"], errors="coerce")
            if pd.isna(end_dt): continue
            date_str = end_dt.strftime("%Y-%m-%d")

            obs = get_open_meteo(p["lat"], p["lon"], date_str)
            if obs is None: continue
            tmax_c, tmin_c = obs

            ip = implied_prob(p, tmax_c, tmin_c)
            if ip is None: continue

            mp = row["yes_close"]
            edge = ip - mp
            outcome = 1.0 if bool(row["actual_yes"]) else 0.0
            if ip > mp:
                pnl = (outcome - mp) - SPREAD_COST; side = "YES"
            else:
                pnl = ((1 - outcome) - (1 - mp)) - SPREAD_COST; side = "NO"

            results.append({
                "question": row["question"][:100], "city": p["city"],
                "kind": p["kind"],
                "threshold_c": p["threshold_c"],
                "tmax_c": tmax_c, "tmin_c": tmin_c,
                "implied_prob": ip, "market_prob": mp, "edge": edge,
                "actual_yes": bool(row["actual_yes"]),
                "side_bet": side, "pnl": pnl, "volume": row["volumeNum"],
                "endDate": date_str,
            })

            if len(results) % 20 == 0:
                pd.DataFrame(results).to_csv(OUTPUT_CSV, index=False)
            if len(results) % 50 == 0:
                r = pd.DataFrame(results)
                tg_send(f"📊 {len(results)}/{len(df)}  "
                        f"mean_pnl={r['pnl'].mean()*100:+.2f}%  "
                        f"hit={(r['pnl']>0).mean()*100:.0f}%  "
                        f"|edge|={r['edge'].abs().mean()*100:.1f}%")

            if len(results) % 10 == 0:
                print(f"  [{len(results):4d}] {p['city']:10s} {p['kind']:6s} "
                      f"thr={p['threshold_c']:5.1f}C obs_max={tmax_c:5.1f} "
                      f"mkt={mp:.2f} fcst={ip:.2f} edge={edge:+.2f} pnl={pnl:+.3f}")

            # Open-Meteo: 10k req/day free, so ~0.2s between is safe
            time.sleep(0.2)
        except KeyboardInterrupt:
            print("Interrupted, saving..."); break
        except Exception as e:
            print(f"  row {i} err: {e}"); continue

    if not results:
        print("No results."); tg_send("❌ No results"); sys.exit(1)

    r = pd.DataFrame(results)
    r.to_csv(OUTPUT_CSV, index=False)

    summary = (
        f"✅ Edge analysis v3 done\n"
        f"N: {len(r)}\n"
        f"Mean |edge|: {r['edge'].abs().mean()*100:.2f}%\n"
        f"Mean PnL: {r['pnl'].mean()*100:+.3f}%\n"
        f"Median PnL: {r['pnl'].median()*100:+.3f}%\n"
        f"Hit rate: {(r['pnl']>0).mean()*100:.1f}%\n"
        f"Total: ${r['pnl'].sum():+.2f}\n"
        f"Discounted x0.7: {r['pnl'].mean()*0.7*100:+.3f}%"
    )
    print("\n" + "="*60); print(summary); print("="*60)
    tg_send(summary)

    print("\n=== BY KIND ===")
    print(r.groupby("kind").agg(n=("pnl","size"), mean_pnl=("pnl","mean"),
                                  hit=("pnl", lambda x: (x>0).mean())).to_string())

    print("\n=== BY CITY (top 15) ===")
    by_city = r.groupby("city").agg(n=("pnl","size"), mean_pnl=("pnl","mean"),
                                     hit=("pnl", lambda x: (x>0).mean())).sort_values("n", ascending=False)
    print(by_city.head(15).to_string())


if __name__ == "__main__":
    main()
