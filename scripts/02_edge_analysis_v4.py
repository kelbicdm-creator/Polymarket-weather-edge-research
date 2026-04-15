#!/usr/bin/env python3
"""
02_edge_analysis_v4.py — real T-24h mid-price from CLOB + resolved outcome.

Key change: uses Polymarket CLOB prices-history endpoint to get mid price
24h before settlement. That is the price at which we would have traded.
Compares it to implied prob from "perfect forecast" (observed via Open-Meteo).

Upper-bound edge test: if even perfect forecast vs real T-24h market price
doesn't give >5% PnL, real forecast will be worse -> no-go.
"""

import os, re, json, time, sys, requests
import pandas as pd, numpy as np
from datetime import datetime, timedelta, timezone
from scipy.stats import norm

TG_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TG_CHAT  = os.environ.get("TELEGRAM_CHAT_ID", "")

INPUT_CSV  = "weather_markets_v4.csv"
OUTPUT_CSV = "edge_results_v4.csv"

CLOB_HISTORY = "https://clob.polymarket.com/prices-history"
OPEN_METEO   = "https://archive-api.open-meteo.com/v1/archive"

CITIES = {
    "new york city": (40.7128, -74.0060, "NYC"),
    "new york":      (40.7128, -74.0060, "NYC"),
    "nyc":           (40.7128, -74.0060, "NYC"),
    "central park":  (40.7812, -73.9665, "NYC"),
    "chicago":       (41.8781, -87.6298, "Chicago"),
    "los angeles":   (34.0522, -118.2437, "LA"),
    "miami":         (25.7617, -80.1918, "Miami"),
    "boston":        (42.3601, -71.0589, "Boston"),
    "denver":        (39.7392, -104.9903, "Denver"),
    "seattle":       (47.6062, -122.3321, "Seattle"),
    "atlanta":       (33.7490, -84.3880, "Atlanta"),
    "houston":       (29.7604, -95.3698, "Houston"),
    "phoenix":       (33.4484, -112.0740, "Phoenix"),
    "dallas":        (32.7767, -96.7970, "Dallas"),
    "philadelphia":  (39.9526, -75.1652, "Philly"),
    "washington":    (38.9072, -77.0369, "DC"),
    "austin":        (30.2672, -97.7431, "Austin"),
    "san francisco": (37.7749, -122.4194, "SF"),
    "portland":      (45.5152, -122.6784, "Portland"),
    "seoul":         (37.5665, 126.9780, "Seoul"),
    "shanghai":      (31.2304, 121.4737, "Shanghai"),
    "beijing":       (39.9042, 116.4074, "Beijing"),
    "tokyo":         (35.6762, 139.6503, "Tokyo"),
    "london":        (51.5074, -0.1278, "London"),
    "paris":         (48.8566, 2.3522, "Paris"),
    "berlin":        (52.5200, 13.4050, "Berlin"),
    "madrid":        (40.4168, -3.7038, "Madrid"),
    "rome":          (41.9028, 12.4964, "Rome"),
    "moscow":        (55.7558, 37.6173, "Moscow"),
    "toronto":       (43.6532, -79.3832, "Toronto"),
    "vancouver":     (49.2827, -123.1207, "Vancouver"),
    "mexico city":   (19.4326, -99.1332, "MexCity"),
    "dubai":         (25.2048, 55.2708, "Dubai"),
    "singapore":     (1.3521, 103.8198, "Singapore"),
    "hong kong":     (22.3193, 114.1694, "HK"),
    "sydney":        (-33.8688, 151.2093, "Sydney"),
    "mumbai":        (19.0760, 72.8777, "Mumbai"),
}
US_CITIES = {"new york city","new york","nyc","central park","chicago","los angeles","miami",
             "boston","denver","seattle","atlanta","houston","phoenix","dallas",
             "philadelphia","washington","austin","san francisco","portland"}

FORECAST_STD_C = 1.7
SPREAD = 0.02


def tg(msg):
    if not TG_TOKEN or not TG_CHAT: return
    try: requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
                       json={"chat_id": TG_CHAT, "text": msg}, timeout=10)
    except: pass


def f_to_c(f): return (f - 32) * 5 / 9


def parse_question(q):
    ql = q.lower()
    city = None
    for name in sorted(CITIES, key=len, reverse=True):
        if name in ql:
            city = name; break
    if not city: return None
    lat, lon, disp = CITIES[city]

    side = "low" if ("lowest" in ql or "minimum" in ql) else "high"

    # RANGE
    rng = re.search(r"between\s+(\d+(?:\.\d+)?)\s*[-–]\s*(\d+(?:\.\d+)?)", ql)
    if rng:
        v1, v2 = float(rng.group(1)), float(rng.group(2))
        is_f = ("°f" in ql) or (("°c" not in ql) and city in US_CITIES)
        if is_f: v1, v2 = f_to_c(v1), f_to_c(v2)
        return {"lat": lat, "lon": lon, "city": disp, "side": side,
                "kind": "RANGE", "t1": min(v1, v2), "t2": max(v1, v2)}

    m = re.search(r"(\d+(?:\.\d+)?)\s*°?\s*(c|f)?\b(?:\s*or\s+(higher|above|below|lower))?", ql)
    if not m: return None
    val = float(m.group(1))
    unit = (m.group(2) or "").lower()
    mod = (m.group(3) or "").lower()
    is_f = unit == "f" or "°f" in ql or (unit == "" and "°c" not in ql and city in US_CITIES)
    tc = f_to_c(val) if is_f else val

    if mod in ("higher", "above"): kind = "GT"
    elif mod in ("below", "lower"): kind = "LT"
    else: kind = "BUCKET"

    return {"lat": lat, "lon": lon, "city": disp, "side": side,
            "kind": kind, "threshold_c": tc}


# Cache
_WEATHER_CACHE = {}
def get_weather(lat, lon, date_str, retries=3):
    k = (round(lat, 3), round(lon, 3), date_str)
    if k in _WEATHER_CACHE: return _WEATHER_CACHE[k]
    for attempt in range(retries):
        try:
            r = requests.get(OPEN_METEO, params={
                "latitude": lat, "longitude": lon,
                "start_date": date_str, "end_date": date_str,
                "daily": "temperature_2m_max,temperature_2m_min",
                "timezone": "auto",
            }, timeout=30)
            if r.status_code == 429: time.sleep(10*(attempt+1)); continue
            r.raise_for_status()
            d = r.json().get("daily", {})
            tmax = d.get("temperature_2m_max", [None])[0]
            tmin = d.get("temperature_2m_min", [None])[0]
            if tmax is None or tmin is None:
                _WEATHER_CACHE[k] = None; return None
            res = (float(tmax), float(tmin))
            _WEATHER_CACHE[k] = res
            return res
        except Exception:
            time.sleep(2*(attempt+1))
    _WEATHER_CACHE[k] = None
    return None


def get_price_at_t24h(token_id, end_ts_unix, retries=3):
    """Fetch CLOB price history, return price closest to T-24h."""
    start_ts = end_ts_unix - 48*3600   # 2-day window before end
    end_ts   = end_ts_unix
    for attempt in range(retries):
        try:
            r = requests.get(CLOB_HISTORY, params={
                "market": token_id,
                "startTs": start_ts,
                "endTs": end_ts,
                "fidelity": 60,   # minutes
            }, timeout=30)
            if r.status_code == 429: time.sleep(5*(attempt+1)); continue
            r.raise_for_status()
            hist = r.json().get("history", [])
            if not hist: return None
            target = end_ts_unix - 24*3600
            # Find closest point to T-24h
            best = min(hist, key=lambda p: abs(p["t"] - target))
            # Only trust if within ±6h of target
            if abs(best["t"] - target) > 6*3600:
                return None
            return float(best["p"])
        except Exception:
            time.sleep(2*(attempt+1))
    return None


def implied_prob(p, tmax_c, tmin_c):
    fcst = tmax_c if p["side"] == "high" else tmin_c
    s = FORECAST_STD_C
    if p["kind"] == "GT":
        return float(1 - norm.cdf((p["threshold_c"] - fcst)/s))
    if p["kind"] == "LT":
        return float(norm.cdf((p["threshold_c"] - fcst)/s))
    if p["kind"] == "BUCKET":
        lo = (p["threshold_c"] - 0.5 - fcst)/s
        hi = (p["threshold_c"] + 0.5 - fcst)/s
        return float(norm.cdf(hi) - norm.cdf(lo))
    if p["kind"] == "RANGE":
        lo = (p["t1"] - 0.5 - fcst)/s
        hi = (p["t2"] + 0.5 - fcst)/s
        return float(norm.cdf(hi) - norm.cdf(lo))
    return None


def main():
    df = pd.read_csv(INPUT_CSV)
    print(f"Loaded {len(df)} markets")

    df["parsed"] = df["question"].astype(str).apply(parse_question)
    df = df[df["parsed"].notna()].copy()
    print(f"Parsed: {len(df)}")

    df["volumeNum"] = pd.to_numeric(df["volumeNum"], errors="coerce")
    df = df[df["volumeNum"] > 5000].copy()
    df = df.sort_values("volumeNum", ascending=False).reset_index(drop=True)
    print(f"Vol > $5k: {len(df)}")

    MAX_N = 800   # cap to respect CLOB rate limits
    df = df.head(MAX_N).copy()
    print(f"Processing {len(df)} markets")
    tg(f"🌤 v4 started: {len(df)} markets")

    results = []
    t0 = time.time()
    skipped_noprice = 0
    skipped_noweather = 0

    for i, row in df.iterrows():
        try:
            p = row["parsed"]
            end_dt = pd.to_datetime(row["endDate"], errors="coerce", utc=True)
            if pd.isna(end_dt): continue
            end_ts = int(end_dt.timestamp())
            date_str = end_dt.strftime("%Y-%m-%d")

            # CLOB T-24h price
            price_t24h = get_price_at_t24h(row["yes_token_id"], end_ts)
            if price_t24h is None:
                skipped_noprice += 1
                continue

            # Weather observed
            obs = get_weather(p["lat"], p["lon"], date_str)
            if obs is None:
                skipped_noweather += 1
                continue
            tmax_c, tmin_c = obs

            ip = implied_prob(p, tmax_c, tmin_c)
            if ip is None: continue

            # Final outcome
            yes_final = float(row["yes_final_price"])
            outcome = 1.0 if yes_final > 0.5 else 0.0

            edge = ip - price_t24h
            if ip > price_t24h:
                pnl = (outcome - price_t24h) - SPREAD
                side = "YES"
            else:
                pnl = ((1 - outcome) - (1 - price_t24h)) - SPREAD
                side = "NO"

            results.append({
                "question": row["question"][:100], "city": p["city"],
                "kind": p["kind"], "endDate": date_str,
                "tmax_c": round(tmax_c, 1), "tmin_c": round(tmin_c, 1),
                "implied_prob": round(ip, 3),
                "market_t24h": round(price_t24h, 3),
                "edge": round(edge, 3),
                "outcome": outcome, "side": side, "pnl": round(pnl, 3),
                "volume": row["volumeNum"],
            })

            if len(results) % 20 == 0:
                pd.DataFrame(results).to_csv(OUTPUT_CSV, index=False)
            if len(results) % 50 == 0:
                r = pd.DataFrame(results)
                tg(f"📊 {len(results)}/{len(df)}  "
                   f"pnl={r['pnl'].mean()*100:+.2f}%  "
                   f"hit={(r['pnl']>0).mean()*100:.0f}%  "
                   f"edge={r['edge'].abs().mean()*100:.1f}%")

            if len(results) % 10 == 0:
                print(f"  [{len(results):4d}] {p['city']:9s} {p['kind']:6s} "
                      f"mkt@24h={price_t24h:.2f} fcst={ip:.2f} edge={edge:+.2f} "
                      f"out={outcome:.0f} pnl={pnl:+.3f}")
            time.sleep(0.3)
        except KeyboardInterrupt:
            print("Interrupted"); break
        except Exception as e:
            print(f"  row {i} err: {e}")
            continue

    print(f"\nSkipped no-price: {skipped_noprice}, no-weather: {skipped_noweather}")

    if not results:
        tg("❌ No results"); sys.exit(1)

    r = pd.DataFrame(results)
    r.to_csv(OUTPUT_CSV, index=False)

    summary = (
        f"✅ v4 done\n"
        f"N: {len(r)}\n"
        f"Mean |edge|: {r['edge'].abs().mean()*100:.2f}%\n"
        f"Mean PnL: {r['pnl'].mean()*100:+.3f}%\n"
        f"Median PnL: {r['pnl'].median()*100:+.3f}%\n"
        f"Hit rate: {(r['pnl']>0).mean()*100:.1f}%\n"
        f"Discounted ×0.7: {r['pnl'].mean()*0.7*100:+.3f}%"
    )
    print("\n" + "="*60); print(summary); print("="*60)
    tg(summary)

    print("\n=== BY KIND ===")
    print(r.groupby("kind").agg(n=("pnl","size"), mean_pnl=("pnl","mean"),
                                  hit=("pnl", lambda x:(x>0).mean()),
                                  mean_abs_edge=("edge", lambda x:x.abs().mean())).to_string())

    print("\n=== BY CITY (top 15) ===")
    bc = r.groupby("city").agg(n=("pnl","size"), mean_pnl=("pnl","mean"),
                                 hit=("pnl", lambda x:(x>0).mean())).sort_values("n", ascending=False)
    print(bc.head(15).to_string())

    # Distribution of T-24h prices (diagnostic)
    print("\n=== T-24h price distribution ===")
    print(f"  P(0.05-0.15): {((r['market_t24h']>=0.05)&(r['market_t24h']<0.15)).sum()}")
    print(f"  P(0.15-0.35): {((r['market_t24h']>=0.15)&(r['market_t24h']<0.35)).sum()}")
    print(f"  P(0.35-0.65): {((r['market_t24h']>=0.35)&(r['market_t24h']<0.65)).sum()}")
    print(f"  P(0.65-0.85): {((r['market_t24h']>=0.65)&(r['market_t24h']<0.85)).sum()}")
    print(f"  P(0.85-0.95): {((r['market_t24h']>=0.85)&(r['market_t24h']<0.95)).sum()}")

    # High-edge subset
    print("\n=== HIGH EDGE (|edge|>0.15) subset ===")
    hi = r[r['edge'].abs() > 0.15]
    if len(hi) > 0:
        print(f"  N: {len(hi)}")
        print(f"  Mean PnL: {hi['pnl'].mean()*100:+.2f}%")
        print(f"  Hit: {(hi['pnl']>0).mean()*100:.1f}%")


if __name__ == "__main__":
    main()
