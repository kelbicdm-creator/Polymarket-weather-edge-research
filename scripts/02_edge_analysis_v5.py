#!/usr/bin/env python3
"""
02_edge_analysis_v5.py — tests H2, H3, H4 in one pass.

H2: does edge increase at T-48h or T-72h (MM not settled yet)?
H3: does edge exist on thin markets (vol $1k-$5k) where MM doesn't quote?
H4: do precipitation (snow/rain) markets have edge (separate parser)?

Output:
- edge_h2_timehorizon.csv   — same markets, 3 different entry times
- edge_h3_thin.csv          — vol 1k-5k subset
- edge_h4_precip.csv        — precipitation markets
"""

import os, re, json, time, sys, requests
import pandas as pd, numpy as np
from datetime import datetime, timedelta, timezone
from scipy.stats import norm

TG_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TG_CHAT  = os.environ.get("TELEGRAM_CHAT_ID", "")

INPUT_CSV = "weather_markets_v4.csv"
OUT_H2    = "edge_h2_timehorizon.csv"
OUT_H3    = "edge_h3_thin.csv"
OUT_H4    = "edge_h4_precip.csv"

CLOB_HIST  = "https://clob.polymarket.com/prices-history"
OPEN_METEO = "https://archive-api.open-meteo.com/v1/archive"

CITIES = {
    "new york city":(40.7128,-74.0060,"NYC"), "new york":(40.7128,-74.0060,"NYC"),
    "nyc":(40.7128,-74.0060,"NYC"), "central park":(40.7812,-73.9665,"NYC"),
    "chicago":(41.8781,-87.6298,"Chicago"), "los angeles":(34.0522,-118.2437,"LA"),
    "miami":(25.7617,-80.1918,"Miami"), "boston":(42.3601,-71.0589,"Boston"),
    "denver":(39.7392,-104.9903,"Denver"), "seattle":(47.6062,-122.3321,"Seattle"),
    "atlanta":(33.7490,-84.3880,"Atlanta"), "houston":(29.7604,-95.3698,"Houston"),
    "phoenix":(33.4484,-112.0740,"Phoenix"), "dallas":(32.7767,-96.7970,"Dallas"),
    "philadelphia":(39.9526,-75.1652,"Philly"), "washington":(38.9072,-77.0369,"DC"),
    "austin":(30.2672,-97.7431,"Austin"), "san francisco":(37.7749,-122.4194,"SF"),
    "portland":(45.5152,-122.6784,"Portland"),
    "seoul":(37.5665,126.9780,"Seoul"), "shanghai":(31.2304,121.4737,"Shanghai"),
    "beijing":(39.9042,116.4074,"Beijing"), "tokyo":(35.6762,139.6503,"Tokyo"),
    "london":(51.5074,-0.1278,"London"), "paris":(48.8566,2.3522,"Paris"),
    "berlin":(52.5200,13.4050,"Berlin"), "madrid":(40.4168,-3.7038,"Madrid"),
    "rome":(41.9028,12.4964,"Rome"), "moscow":(55.7558,37.6173,"Moscow"),
    "toronto":(43.6532,-79.3832,"Toronto"), "vancouver":(49.2827,-123.1207,"Vancouver"),
    "mexico city":(19.4326,-99.1332,"MexCity"), "dubai":(25.2048,55.2708,"Dubai"),
    "singapore":(1.3521,103.8198,"Singapore"), "hong kong":(22.3193,114.1694,"HK"),
    "sydney":(-33.8688,151.2093,"Sydney"), "mumbai":(19.0760,72.8777,"Mumbai"),
    "tel aviv":(32.0853,34.7818,"TelAviv"), "taipei":(25.0330,121.5654,"Taipei"),
}
US_CITIES = {"new york city","new york","nyc","central park","chicago","los angeles","miami",
             "boston","denver","seattle","atlanta","houston","phoenix","dallas",
             "philadelphia","washington","austin","san francisco","portland"}

# Forecast skill by horizon (std in C)
FCST_STD = {24: 1.7, 48: 2.2, 72: 2.8}
SPREAD = 0.02


def tg(msg):
    if not TG_TOKEN: return
    try: requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
                       json={"chat_id": TG_CHAT, "text": msg}, timeout=10)
    except: pass


def f_to_c(f): return (f - 32) * 5 / 9


def parse_temp(q):
    """Temperature question parser (for H2, H3)."""
    ql = q.lower()
    city = None
    for name in sorted(CITIES, key=len, reverse=True):
        if name in ql: city = name; break
    if not city: return None
    lat, lon, disp = CITIES[city]
    side = "low" if ("lowest" in ql or "minimum" in ql) else "high"
    # Skip precipitation questions here
    if "inch" in ql or "precipitation" in ql or "rainfall" in ql or "snowfall" in ql:
        return None

    rng = re.search(r"between\s+(\d+(?:\.\d+)?)\s*[-–]\s*(\d+(?:\.\d+)?)", ql)
    if rng:
        v1, v2 = float(rng.group(1)), float(rng.group(2))
        is_f = ("°f" in ql) or (("°c" not in ql) and city in US_CITIES)
        if is_f: v1, v2 = f_to_c(v1), f_to_c(v2)
        return {"lat":lat,"lon":lon,"city":disp,"side":side,
                "kind":"RANGE","t1":min(v1,v2),"t2":max(v1,v2)}

    m = re.search(r"(\d+(?:\.\d+)?)\s*°?\s*(c|f)?\b(?:\s*or\s+(higher|above|below|lower))?", ql)
    if not m: return None
    val = float(m.group(1)); unit = (m.group(2) or "").lower(); mod = (m.group(3) or "").lower()
    is_f = unit == "f" or "°f" in ql or (unit == "" and "°c" not in ql and city in US_CITIES)
    tc = f_to_c(val) if is_f else val
    kind = "GT" if mod in ("higher","above") else ("LT" if mod in ("below","lower") else "BUCKET")
    return {"lat":lat,"lon":lon,"city":disp,"side":side,"kind":kind,"threshold_c":tc}


def parse_precip(q):
    """Precipitation (snow/rain) question parser for H4."""
    ql = q.lower()
    if not any(w in ql for w in ["inch", "precipitation", "rainfall", "snowfall"]):
        return None
    city = None
    for name in sorted(CITIES, key=len, reverse=True):
        if name in ql: city = name; break
    if not city: return None
    lat, lon, disp = CITIES[city]

    # Type: snow or rain/precip
    ptype = "snow" if "snow" in ql else "precip"

    # Range: "between 3 and 4 inches"
    rng = re.search(r"between\s+(\d+(?:\.\d+)?)\s*(?:and|-)\s*(\d+(?:\.\d+)?)\s*inch", ql)
    if rng:
        v1, v2 = float(rng.group(1))*25.4, float(rng.group(2))*25.4   # inches -> mm
        return {"lat":lat,"lon":lon,"city":disp,"ptype":ptype,
                "kind":"RANGE","t1":min(v1,v2),"t2":max(v1,v2)}

    # Single threshold: "X inches"
    m = re.search(r"(\d+(?:\.\d+)?)\s*inch(?:es)?\s*(?:of\s+(?:snow|rain|precip))?\b(?:\s*or\s+(more|less|higher|lower|above|below))?", ql)
    if not m: return None
    v_mm = float(m.group(1)) * 25.4
    mod = (m.group(2) or "").lower()
    if mod in ("more", "higher", "above"): kind = "GT"
    elif mod in ("less", "lower", "below"): kind = "LT"
    else: kind = "BUCKET"
    return {"lat":lat,"lon":lon,"city":disp,"ptype":ptype,"kind":kind,"threshold_mm":v_mm}


# Cache
_W_CACHE = {}
def get_weather(lat, lon, date_str, need_precip=False):
    k = (round(lat,3), round(lon,3), date_str, need_precip)
    if k in _W_CACHE: return _W_CACHE[k]
    daily = "temperature_2m_max,temperature_2m_min"
    if need_precip: daily += ",precipitation_sum,snowfall_sum"
    for attempt in range(3):
        try:
            r = requests.get(OPEN_METEO, params={
                "latitude":lat,"longitude":lon,
                "start_date":date_str,"end_date":date_str,
                "daily":daily,"timezone":"auto"}, timeout=30)
            if r.status_code == 429: time.sleep(10*(attempt+1)); continue
            r.raise_for_status()
            d = r.json().get("daily", {})
            tmax = d.get("temperature_2m_max", [None])[0]
            tmin = d.get("temperature_2m_min", [None])[0]
            if tmax is None or tmin is None:
                _W_CACHE[k] = None; return None
            res = {"tmax_c":float(tmax), "tmin_c":float(tmin)}
            if need_precip:
                ps = d.get("precipitation_sum", [None])[0]
                sn = d.get("snowfall_sum", [None])[0]
                res["precip_mm"] = float(ps) if ps is not None else None
                res["snow_cm"]   = float(sn) if sn is not None else None
            _W_CACHE[k] = res
            return res
        except Exception:
            time.sleep(2*(attempt+1))
    _W_CACHE[k] = None
    return None


_P_CACHE = {}
def get_price_at_offset(token_id, end_ts, hours_before):
    """Price at T-<hours_before>h. Cached by (token, hours)."""
    k = (token_id, hours_before)
    if k in _P_CACHE: return _P_CACHE[k]
    start_ts = end_ts - (hours_before + 24) * 3600
    end_ts_q = end_ts
    for attempt in range(3):
        try:
            r = requests.get(CLOB_HIST, params={
                "market":token_id,"startTs":start_ts,"endTs":end_ts_q,"fidelity":60},
                timeout=30)
            if r.status_code == 429: time.sleep(5*(attempt+1)); continue
            r.raise_for_status()
            hist = r.json().get("history", [])
            if not hist: _P_CACHE[k] = None; return None
            target = end_ts - hours_before*3600
            best = min(hist, key=lambda p: abs(p["t"]-target))
            if abs(best["t"]-target) > 8*3600:
                _P_CACHE[k] = None; return None
            v = float(best["p"])
            _P_CACHE[k] = v
            return v
        except Exception:
            time.sleep(2*(attempt+1))
    _P_CACHE[k] = None
    return None


def implied_temp(p, tmax_c, tmin_c, horizon_h):
    fcst = tmax_c if p["side"]=="high" else tmin_c
    s = FCST_STD.get(horizon_h, 1.7)
    if p["kind"]=="GT": return float(1 - norm.cdf((p["threshold_c"]-fcst)/s))
    if p["kind"]=="LT": return float(norm.cdf((p["threshold_c"]-fcst)/s))
    if p["kind"]=="BUCKET":
        lo=(p["threshold_c"]-0.5-fcst)/s; hi=(p["threshold_c"]+0.5-fcst)/s
        return float(norm.cdf(hi)-norm.cdf(lo))
    if p["kind"]=="RANGE":
        lo=(p["t1"]-0.5-fcst)/s; hi=(p["t2"]+0.5-fcst)/s
        return float(norm.cdf(hi)-norm.cdf(lo))


def implied_precip(p, obs):
    """For precipitation: use observed as perfect forecast, assume 30% relative std."""
    actual = obs.get("snow_cm")*10 if p["ptype"]=="snow" and obs.get("snow_cm") else obs.get("precip_mm")
    if actual is None: return None
    # If kind=GT threshold_mm, simple
    if p["kind"]=="GT": return 1.0 if actual >= p["threshold_mm"] else 0.0
    if p["kind"]=="LT": return 1.0 if actual <= p["threshold_mm"] else 0.0
    # Bucket / range: binary approximation (perfect forecast)
    if p["kind"]=="BUCKET":
        return 1.0 if abs(actual - p["threshold_mm"]) <= 6.35 else 0.0   # ±0.25 inch
    if p["kind"]=="RANGE":
        return 1.0 if p["t1"] <= actual <= p["t2"] else 0.0


def pnl_of(ip, mp, outcome):
    if ip > mp:
        return (outcome - mp) - SPREAD, "YES"
    else:
        return ((1 - outcome) - (1 - mp)) - SPREAD, "NO"


def main():
    df = pd.read_csv(INPUT_CSV)
    df["volumeNum"] = pd.to_numeric(df["volumeNum"], errors="coerce")
    df["endDate_parsed"] = pd.to_datetime(df["endDate"], utc=True, errors="coerce")
    df = df[df["endDate_parsed"].notna()].copy()

    # Split into three subsets
    df["parsed_temp"]   = df["question"].astype(str).apply(parse_temp)
    df["parsed_precip"] = df["question"].astype(str).apply(parse_precip)

    temp_good   = df[df["parsed_temp"].notna()].copy()
    precip_good = df[df["parsed_precip"].notna()].copy()

    # H2: vol>5k temp, 500 samples, test 24/48/72
    h2 = temp_good[temp_good["volumeNum"] > 5000].sort_values("volumeNum", ascending=False).head(500)
    # H3: vol 1k-5k
    h3 = temp_good[(temp_good["volumeNum"] >= 1000) & (temp_good["volumeNum"] <= 5000)].sort_values("volumeNum", ascending=False).head(500)
    # H4: precipitation markets (all vols since rare)
    h4 = precip_good.sort_values("volumeNum", ascending=False).head(300)

    print(f"H2 time-horizon sample: {len(h2)}")
    print(f"H3 thin markets sample: {len(h3)}")
    print(f"H4 precipitation sample: {len(h4)}")
    tg(f"🧪 Running H2/H3/H4\nH2:{len(h2)} H3:{len(h3)} H4:{len(h4)}")

    # ========== H2: time horizon ==========
    print("\n" + "="*60 + "\n  H2: TIME HORIZON\n" + "="*60)
    h2_results = []
    t0 = time.time()
    for i, row in h2.iterrows():
        try:
            p = row["parsed_temp"]
            end_ts = int(row["endDate_parsed"].timestamp())
            date_str = row["endDate_parsed"].strftime("%Y-%m-%d")
            obs = get_weather(p["lat"], p["lon"], date_str)
            if obs is None: continue
            yes_final = float(row["yes_final_price"]); outcome = 1.0 if yes_final > 0.5 else 0.0

            prices = {h: get_price_at_offset(row["yes_token_id"], end_ts, h) for h in (24,48,72)}
            if all(v is None for v in prices.values()): continue

            rec = {"question":row["question"][:80], "city":p["city"], "kind":p["kind"],
                   "outcome":outcome, "volume":row["volumeNum"]}
            for h, price in prices.items():
                if price is None:
                    rec[f"mkt_{h}h"]=None; rec[f"pnl_{h}h"]=None; continue
                ip = implied_temp(p, obs["tmax_c"], obs["tmin_c"], h)
                if ip is None: continue
                pnl, side = pnl_of(ip, price, outcome)
                rec[f"mkt_{h}h"] = round(price,3)
                rec[f"fcst_{h}h"] = round(ip,3)
                rec[f"edge_{h}h"] = round(ip-price,3)
                rec[f"pnl_{h}h"] = round(pnl,3)
            h2_results.append(rec)
            if len(h2_results) % 20 == 0:
                pd.DataFrame(h2_results).to_csv(OUT_H2, index=False)
                print(f"  [H2 {len(h2_results)}/{len(h2)}] ({time.time()-t0:.0f}s)")
            time.sleep(0.3)
        except Exception as e:
            print(f"  h2 err: {e}"); continue

    h2df = pd.DataFrame(h2_results)
    h2df.to_csv(OUT_H2, index=False)
    print(f"\nH2 RESULTS (N={len(h2df)}):")
    for h in (24,48,72):
        sub = h2df[h2df[f"pnl_{h}h"].notna()]
        if len(sub) == 0: continue
        print(f"  T-{h}h: n={len(sub)}  mean_pnl={sub[f'pnl_{h}h'].mean()*100:+.2f}%  "
              f"hit={(sub[f'pnl_{h}h']>0).mean()*100:.1f}%  "
              f"|edge|={sub[f'edge_{h}h'].abs().mean()*100:.1f}%")
    tg(f"H2 done N={len(h2df)}\n" + "\n".join(
        f"T-{h}h: pnl={h2df[f'pnl_{h}h'].mean()*100:+.2f}%" for h in (24,48,72)
        if h2df[f'pnl_{h}h'].notna().any()))

    # ========== H3: thin markets ==========
    print("\n" + "="*60 + "\n  H3: THIN MARKETS (vol 1-5k)\n" + "="*60)
    h3_results = []
    t0 = time.time()
    for i, row in h3.iterrows():
        try:
            p = row["parsed_temp"]
            end_ts = int(row["endDate_parsed"].timestamp())
            date_str = row["endDate_parsed"].strftime("%Y-%m-%d")
            obs = get_weather(p["lat"], p["lon"], date_str)
            if obs is None: continue
            yes_final = float(row["yes_final_price"]); outcome = 1.0 if yes_final > 0.5 else 0.0

            price = get_price_at_offset(row["yes_token_id"], end_ts, 24)
            if price is None: continue
            ip = implied_temp(p, obs["tmax_c"], obs["tmin_c"], 24)
            if ip is None: continue
            pnl, side = pnl_of(ip, price, outcome)

            h3_results.append({
                "question":row["question"][:80], "city":p["city"], "kind":p["kind"],
                "volume":row["volumeNum"], "mkt":round(price,3), "fcst":round(ip,3),
                "edge":round(ip-price,3), "outcome":outcome, "pnl":round(pnl,3),
            })
            if len(h3_results) % 20 == 0:
                pd.DataFrame(h3_results).to_csv(OUT_H3, index=False)
                print(f"  [H3 {len(h3_results)}/{len(h3)}] ({time.time()-t0:.0f}s)")
            time.sleep(0.3)
        except Exception as e:
            print(f"  h3 err: {e}"); continue

    h3df = pd.DataFrame(h3_results)
    h3df.to_csv(OUT_H3, index=False)
    print(f"\nH3 RESULTS (N={len(h3df)}):")
    if len(h3df) > 0:
        print(f"  mean_pnl={h3df['pnl'].mean()*100:+.2f}%  "
              f"median={h3df['pnl'].median()*100:+.2f}%  "
              f"hit={(h3df['pnl']>0).mean()*100:.1f}%  "
              f"|edge|={h3df['edge'].abs().mean()*100:.1f}%")
        # Spread cost is main killer on thin markets — show gross
        h3_gross = h3df["pnl"] + SPREAD  # add back
        print(f"  gross (no spread): {h3_gross.mean()*100:+.2f}%")
    tg(f"H3 thin markets N={len(h3df)} pnl={h3df['pnl'].mean()*100:+.2f}%" if len(h3df) else "H3 empty")

    # ========== H4: precipitation ==========
    print("\n" + "="*60 + "\n  H4: PRECIPITATION\n" + "="*60)
    h4_results = []
    for i, row in h4.iterrows():
        try:
            p = row["parsed_precip"]
            end_ts = int(row["endDate_parsed"].timestamp())
            date_str = row["endDate_parsed"].strftime("%Y-%m-%d")
            # Precip markets often cover a month — need different date handling
            # For now use endDate day only (approximate)
            obs = get_weather(p["lat"], p["lon"], date_str, need_precip=True)
            if obs is None: continue
            yes_final = float(row["yes_final_price"]); outcome = 1.0 if yes_final > 0.5 else 0.0

            price = get_price_at_offset(row["yes_token_id"], end_ts, 24)
            if price is None: continue
            ip = implied_precip(p, obs)
            if ip is None: continue
            pnl, side = pnl_of(ip, price, outcome)

            h4_results.append({
                "question":row["question"][:80], "city":p["city"],
                "ptype":p["ptype"], "kind":p["kind"], "volume":row["volumeNum"],
                "mkt":round(price,3), "fcst":round(ip,3),
                "edge":round(ip-price,3), "outcome":outcome, "pnl":round(pnl,3),
            })
            time.sleep(0.3)
        except Exception as e:
            print(f"  h4 err: {e}"); continue

    h4df = pd.DataFrame(h4_results)
    h4df.to_csv(OUT_H4, index=False)
    print(f"\nH4 RESULTS (N={len(h4df)}):")
    if len(h4df) > 0:
        print(f"  mean_pnl={h4df['pnl'].mean()*100:+.2f}%  "
              f"hit={(h4df['pnl']>0).mean()*100:.1f}%  "
              f"|edge|={h4df['edge'].abs().mean()*100:.1f}%")
        print("\n=== H4 BY TYPE ===")
        print(h4df.groupby("ptype").agg(n=("pnl","size"), mean_pnl=("pnl","mean"),
                                          hit=("pnl", lambda x:(x>0).mean())).to_string())

    # FINAL SUMMARY
    print("\n" + "="*60 + "\n  FINAL VERDICT\n" + "="*60)
    for h in (24,48,72):
        if h2df[f"pnl_{h}h"].notna().any():
            m = h2df[f"pnl_{h}h"].mean()*100
            print(f"H2 T-{h}h: mean PnL {m:+.2f}%  "
                  f"({'PASS' if m > 3 else 'FAIL' if m < 1 else 'MARGINAL'})")
    if len(h3df) > 0:
        m = h3df['pnl'].mean()*100
        print(f"H3 thin:   mean PnL {m:+.2f}%  ({'PASS' if m > 3 else 'FAIL' if m < 1 else 'MARGINAL'})")
    if len(h4df) > 0:
        m = h4df['pnl'].mean()*100
        print(f"H4 precip: mean PnL {m:+.2f}%  ({'PASS' if m > 3 else 'FAIL' if m < 1 else 'MARGINAL'})")

    tg("✅ All hypotheses done, see server logs")


if __name__ == "__main__":
    main()
