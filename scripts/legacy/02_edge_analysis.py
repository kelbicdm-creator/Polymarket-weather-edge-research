#!/usr/bin/env python3
"""
02_edge_analysis.py — NWS forecast vs Polymarket close edge analysis

Reads weather_markets.csv from phase 1, parses each question to extract:
  - city
  - metric (high temp, low temp, snowfall, etc.)
  - threshold value
  - settlement date

Fetches historical NWS forecast at T-24h before settlement.
Compares forecast-implied probability vs Polymarket close price.
Outputs edge_results.csv with per-market PnL and aggregate stats.

Run: python 02_edge_analysis.py
Output: edge_results.csv + console summary
"""

import requests
import pandas as pd
import numpy as np
import re
import time
import sys
from datetime import datetime, timedelta
from scipy.stats import norm

# Cities Polymarket commonly uses (extend as needed from inventory output)
CITY_COORDS = {
    "nyc":         (40.7128, -74.0060, "KNYC"),   # Central Park
    "new york":    (40.7128, -74.0060, "KNYC"),
    "chicago":     (41.8781, -87.6298, "KORD"),
    "los angeles": (34.0522, -118.2437, "KLAX"),
    "la":          (34.0522, -118.2437, "KLAX"),
    "miami":       (25.7617, -80.1918, "KMIA"),
    "boston":      (42.3601, -71.0589, "KBOS"),
    "denver":      (39.7392, -104.9903, "KDEN"),
    "seattle":     (47.6062, -122.3321, "KSEA"),
    "atlanta":     (33.7490, -84.3880, "KATL"),
    "houston":     (29.7604, -95.3698, "KIAH"),
    "phoenix":     (33.4484, -112.0740, "KPHX"),
    "dallas":      (32.7767, -96.7970, "KDFW"),
    "philadelphia":(39.9526, -75.1652, "KPHL"),
    "washington":  (38.9072, -77.0369, "KDCA"),
}

# NWS forecast standard deviation by horizon (Fahrenheit, empirical)
# Source: typical NWS forecast skill, can be refined
FORECAST_STD_BY_HOURS = {
    6:   2.0,
    12:  2.5,
    24:  3.0,
    48:  4.0,
    72:  5.0,
    120: 7.0,
}


def parse_question(question: str) -> dict | None:
    """
    Extract structured info from market question.
    Returns dict with city, metric_type, threshold_f, comparator, or None.

    Examples:
      "Will the high temperature in NYC be above 75F on Dec 15?"
      "Will it snow more than 2 inches in Chicago on Jan 10?"
    """
    q = question.lower()

    # Find city
    city = None
    for c in CITY_COORDS:
        if c in q:
            city = c
            break
    if city is None:
        return None

    # Find threshold (e.g. "75F", "75 degrees", "2 inches", "0.5 inch")
    temp_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:°|degrees?|f\b|fahrenheit)", q)
    snow_match = re.search(r"(\d+(?:\.\d+)?)\s*inch(?:es)?(?:\s+of\s+snow)?", q)

    if temp_match:
        threshold = float(temp_match.group(1))
        if "high" in q or "warm" in q or "hot" in q or "max" in q:
            metric = "high_temp"
        elif "low" in q or "cold" in q or "min" in q or "freez" in q:
            metric = "low_temp"
        else:
            metric = "high_temp"  # default
    elif snow_match:
        threshold = float(snow_match.group(1))
        metric = "snow"
    else:
        return None

    # Find comparator
    if any(w in q for w in ["above", "more than", "exceed", "over", "higher than", ">"]):
        comparator = "gt"
    elif any(w in q for w in ["below", "less than", "under", "lower than", "<"]):
        comparator = "lt"
    else:
        comparator = "gt"  # default

    return {
        "city": city,
        "metric": metric,
        "threshold": threshold,
        "comparator": comparator,
    }


def get_nws_forecast(lat: float, lon: float, target_dt: datetime) -> dict | None:
    """
    Get NWS forecast for target datetime.
    NWS API: https://api.weather.gov/points/{lat},{lon}
    Returns dict with forecast values or None.

    NOTE: NWS only provides CURRENT forecast, not historical forecasts.
    For backtest you need archived forecasts. Two options:
      A) Use NOAA NCEI archive (GFS/HRRR GRIB historical)
      B) Use Iowa Mesonet ASOS archive for OBSERVED values, treat
         T-24h forecast skill as constant std

    For phase 1 we use OBSERVED values + assumed forecast std.
    This OVERSTATES edge (perfect forecast) but tells us upper bound.
    If even perfect forecast can't beat market - definitive no-go.
    """
    # Use Iowa Mesonet for historical observations
    # https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py
    pass


def get_iowa_mesonet_obs(station: str, start_dt: datetime, end_dt: datetime) -> pd.DataFrame:
    """Fetch observed weather from Iowa Mesonet ASOS archive."""
    url = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"
    params = {
        "station": station,
        "data": "tmpf",   # temperature in F
        "year1": start_dt.year, "month1": start_dt.month, "day1": start_dt.day,
        "year2": end_dt.year, "month2": end_dt.month, "day2": end_dt.day,
        "tz": "Etc/UTC",
        "format": "onlycomma",
        "latlon": "no",
        "missing": "M",
        "trace": "T",
        "direct": "no",
        "report_type": "3",   # routine hourly
    }
    try:
        r = requests.get(url, params=params, timeout=30)
        r.raise_for_status()
        from io import StringIO
        df = pd.read_csv(StringIO(r.text), skiprows=5)
        df["valid"] = pd.to_datetime(df["valid"])
        df["tmpf"] = pd.to_numeric(df["tmpf"], errors="coerce")
        return df.dropna(subset=["tmpf"])
    except Exception as e:
        print(f"    mesonet error {station}: {e}")
        return pd.DataFrame()


def compute_implied_prob(parsed: dict, observed_high: float, observed_low: float, fcst_std: float) -> float:
    """
    Compute probability of YES outcome given a forecast (we use observed as proxy).
    Forecast = observed value (perfect skill assumption).
    Probability = P(actual > threshold) using normal distribution around forecast.
    """
    if parsed["metric"] == "high_temp":
        forecast_value = observed_high
    elif parsed["metric"] == "low_temp":
        forecast_value = observed_low
    else:
        return None

    if parsed["comparator"] == "gt":
        # P(X > threshold) where X ~ N(forecast, std)
        z = (parsed["threshold"] - forecast_value) / fcst_std
        prob_yes = 1 - norm.cdf(z)
    else:
        z = (parsed["threshold"] - forecast_value) / fcst_std
        prob_yes = norm.cdf(z)

    return float(prob_yes)


def parse_outcome_prices(s: str) -> tuple[float, float] | None:
    """outcomePrices is stored as JSON string like '["0.45", "0.55"]' (YES, NO)."""
    if not s or pd.isna(s):
        return None
    try:
        import json
        prices = json.loads(s) if isinstance(s, str) else s
        return float(prices[0]), float(prices[1])
    except Exception:
        return None


def main():
    df = pd.read_csv("weather_markets.csv")
    print(f"Loaded {len(df)} markets from weather_markets.csv")

    # Parse questions
    df["parsed"] = df["question"].apply(parse_question)
    df_parsable = df[df["parsed"].notna()].copy()
    print(f"Parsable markets: {len(df_parsable)} ({100*len(df_parsable)/len(df):.0f}%)")

    if len(df_parsable) < 20:
        print("\n⚠  Less than 20 parsable markets. Question parser needs more patterns.")
        print("   Sample unparsed questions:")
        for q in df[df["parsed"].isna()]["question"].head(10):
            print(f"     {q}")
        sys.exit(1)

    # Parse outcome prices
    df_parsable["prices"] = df_parsable["outcomePrices"].apply(parse_outcome_prices)
    df_parsable = df_parsable[df_parsable["prices"].notna()].copy()
    df_parsable["yes_price"] = df_parsable["prices"].apply(lambda p: p[0])

    # Determine actual outcome from settled price (>0.5 = YES won)
    # Polymarket settles to 1.0 / 0.0
    df_parsable["actual_yes"] = df_parsable["yes_price"] > 0.5

    # Volume filter
    df_parsable["volumeNum"] = pd.to_numeric(df_parsable["volumeNum"], errors="coerce")
    df_tradeable = df_parsable[df_parsable["volumeNum"] > 5000].copy()
    print(f"Tradeable (vol > $5k): {len(df_tradeable)}")

    # For each market, fetch observed weather at endDate
    results = []
    for idx, row in df_tradeable.iterrows():
        try:
            parsed = row["parsed"]
            end_dt = pd.to_datetime(row["endDate"])
            if pd.isna(end_dt):
                continue

            lat, lon, station = CITY_COORDS[parsed["city"]]

            # Fetch observed temp on settlement day
            obs = get_iowa_mesonet_obs(
                station,
                end_dt - timedelta(days=1),
                end_dt + timedelta(days=1),
            )
            if obs.empty:
                continue

            # Daily high/low
            day_obs = obs[obs["valid"].dt.date == end_dt.date()]
            if day_obs.empty:
                continue
            obs_high = day_obs["tmpf"].max()
            obs_low = day_obs["tmpf"].min()

            # Compute implied prob from "perfect forecast" (observed)
            # T-24h forecast std assumed
            fcst_std = FORECAST_STD_BY_HOURS[24]
            implied_prob = compute_implied_prob(parsed, obs_high, obs_low, fcst_std)
            if implied_prob is None:
                continue

            # Market YES probability (close)
            market_prob = row["yes_price"]

            # Edge
            edge = implied_prob - market_prob

            # Realized: did YES happen?
            actual_yes = bool(row["actual_yes"])
            actual_outcome = 1.0 if actual_yes else 0.0

            # PnL if we bet on side suggested by forecast
            # If implied_prob > market_prob: bet YES, cost market_prob, win 1.0 if yes
            # If implied_prob < market_prob: bet NO, cost (1-market_prob), win 1.0 if no
            spread_assumed = 0.02  # 2% spread cost
            if implied_prob > market_prob:
                pnl = (actual_outcome - market_prob) - spread_assumed
                side = "YES"
            else:
                pnl = ((1 - actual_outcome) - (1 - market_prob)) - spread_assumed
                side = "NO"

            results.append({
                "id": row["id"],
                "question": row["question"][:100],
                "city": parsed["city"],
                "metric": parsed["metric"],
                "threshold": parsed["threshold"],
                "comparator": parsed["comparator"],
                "endDate": str(end_dt.date()),
                "obs_high": obs_high,
                "obs_low": obs_low,
                "implied_prob": implied_prob,
                "market_prob": market_prob,
                "edge": edge,
                "actual_yes": actual_yes,
                "side": side,
                "pnl_per_dollar": pnl,
                "volume": row["volumeNum"],
            })
            print(f"  [{len(results):3d}] {parsed['city']:10s} {parsed['metric']:10s} "
                  f"thr={parsed['threshold']:.0f} mkt={market_prob:.2f} fcst={implied_prob:.2f} "
                  f"edge={edge:+.2f} pnl={pnl:+.3f}")

            time.sleep(0.5)  # be nice to Iowa Mesonet
        except Exception as e:
            print(f"  error on {row.get('id')}: {e}")
            continue

    if not results:
        print("\nNo results computed. Check parsers and data sources.")
        sys.exit(1)

    res = pd.DataFrame(results)
    res.to_csv("edge_results.csv", index=False)

    # Summary
    print("\n" + "=" * 60)
    print("  EDGE ANALYSIS SUMMARY")
    print("=" * 60)
    print(f"  N markets analyzed:       {len(res)}")
    print(f"  Mean abs edge:            {res['edge'].abs().mean()*100:+.2f}%")
    print(f"  Median abs edge:          {res['edge'].abs().median()*100:+.2f}%")
    print(f"  Mean PnL per trade:       ${res['pnl_per_dollar'].mean():+.4f}")
    print(f"  Total PnL ($1 per trade): ${res['pnl_per_dollar'].sum():+.2f}")
    print(f"  Hit rate (PnL > 0):       {(res['pnl_per_dollar'] > 0).mean()*100:.1f}%")
    print(f"  Sharpe (per-trade):       {res['pnl_per_dollar'].mean() / res['pnl_per_dollar'].std() * np.sqrt(len(res)):.2f}")

    print("\n  IMPORTANT CAVEAT:")
    print("  Implied prob uses OBSERVED values as 'perfect forecast'.")
    print("  Real T-24h forecast has skill ~ N(observed, 3F std).")
    print("  Real edge = this edge × forecast_skill_factor (typically 0.6-0.8).")

    print("\n  DECISION:")
    net_pnl = res['pnl_per_dollar'].mean()
    if net_pnl > 0.05:
        print(f"  ✓ Mean PnL +{net_pnl*100:.1f}% per trade. Even discounted by 30% for")
        print(f"    forecast imperfection: ~{net_pnl*0.7*100:.1f}%. PROCEED to production pipeline.")
    elif net_pnl > 0.02:
        print(f"  ⚠ Mean PnL +{net_pnl*100:.1f}% per trade. Marginal.")
        print(f"    After forecast discount: ~{net_pnl*0.7*100:.1f}%. Likely below profit threshold.")
    else:
        print(f"  ✗ Mean PnL {net_pnl*100:+.1f}% per trade. No edge with PERFECT forecast.")
        print(f"    Real forecast will be worse. STOP.")


if __name__ == "__main__":
    main()
