# Weather Research — Full Summary

## Timeline

Single session, April 15, 2026. ~5 hours of focused work.

## Goal

Find retail-scale edge on Polymarket weather markets. Definition of edge: mean PnL per trade ≥ +3% after 2% spread, with positive results across multiple market subsets.

## Hypotheses tested

| # | Hypothesis | Method | Result |
|---|------------|--------|--------|
| H1 | Perfect forecast beats T-24h market price on liquid markets | Use observed values as forecast, compute implied prob, compare to CLOB T-24h mid | FAIL — +0.71% mean PnL, below 3% threshold |
| H2 | Edge grows at earlier horizons (T-48h, T-72h) before MM settles | Same as H1 but query CLOB at T-48h, T-72h | FAIL — PnL decreases, not increases |
| H3 | Thin markets (vol $1-5k) are less efficient | Filter to $1-5k volume, run H1 methodology | FAIL — gross +0.36%, net -1.64% |
| H4 | Precipitation markets (snow/rain) are less efficient than temperature | Separate parser for "inches of snow/rain", use Open-Meteo precipitation_sum | FAIL — small N (13) and negative |

## Methodology in detail

### Data sources

All free, no auth required:

- **Polymarket Gamma API** (`gamma-api.polymarket.com/markets`) — market discovery, question text, volume, outcomePrices, clobTokenIds
- **Polymarket CLOB** (`clob.polymarket.com/prices-history`) — historical mid-prices at arbitrary timestamp, 12h fidelity for resolved markets
- **Open-Meteo archive** (`archive-api.open-meteo.com/v1/archive`) — daily temperature_2m_max/min + precipitation_sum globally

### Key methodological choices

**Perfect forecast as upper bound.** We use observed (actual) weather values as our "forecast" when computing implied probability. Real T-24h NWS forecast has std ≈ 3°F (1.7°C); we use that std around the observed value. This deliberately overestimates retail edge. If this doesn't beat the market + spread, real forecast definitely won't.

**Overlap-free market selection.** No two markets from the same city on the same day, no two time horizons on the same market counted separately.

**Strict resolution filter.** Only markets with `yes_final_price < 0.05 or > 0.95` — i.e. fully binary resolved, not disputed or voided.

**Spread assumption.** 2% fixed. Real Polymarket spreads on weather markets are 1-3% typical, spikes to 5%+ on thin markets. Using 2% as average is conservative-friendly to finding edge.

### Metrics computed

- **Mean PnL** per trade (after spread)
- **Median PnL** — skew detector; if median << mean, edge comes from outliers and is unstable
- **Hit rate** — fraction of trades with positive PnL
- **Mean |edge|** — absolute difference between implied_prob and market_prob
- **Gross PnL** (without spread) — shows whether spread is killer or edge is simply absent
- **By kind** (GT/LT/BUCKET/RANGE) breakdown
- **By city** breakdown
- **T-24h price distribution** diagnostic

## Results — Phase 1 (H1 baseline)

```
N: 756 markets
Mean |edge|: 10.58%
Mean PnL: +0.711%
Median PnL: -1.700%        <- negative, outliers carry the mean
Hit rate: 40.2%            <- below 50%, "pay spread and lose"
Discounted ×0.7: +0.498%   <- real forecast would yield this
```

### Breakdown by question kind

| Kind | N | Mean PnL | Hit | \|edge\| | Interpretation |
|------|---|----------|-----|----------|----------------|
| BUCKET | 426 | -1.94% | 43.9% | 9.4% | MMs price narrow buckets correctly |
| GT | 98 | +8.73% | 36.7% | 17.4% | Low hit, outlier-driven, not stable |
| LT | 51 | -2.02% | 17.6% | 7.4% | Catastrophic — MMs are correct on tail |
| RANGE | 181 | +3.38% | 39.8% | 10.6% | Best but still below threshold |

### Breakdown by city (top 15)

Seoul, Shanghai, London, NYC, Paris, HK, Tokyo, Miami, Chicago, Toronto, Dallas, Atlanta, Seattle, Beijing, Madrid.

No concentration. Best city (Dallas) had +5.8% on n=26. Worst (Madrid) had -12.5% on n=19. Within noise range.

### T-24h price distribution

| Price range | N |
|-------------|---|
| 0.05-0.15 | 142 (19%) |
| 0.15-0.35 | 231 (31%) |
| 0.35-0.65 | 88 (12%) |
| 0.65-0.85 | 4 (1%) |
| 0.85-0.95 | 8 (1%) |

Most markets trade at low probability (< 0.35) — because most questions are narrow buckets or unlikely GT. This is where MMs focus their calibration.

## Results — Phase 2 (H2/H3/H4)

### H2: Time horizon

```
T-24h: n=480  mean_pnl=+0.56%  hit=42.3%  |edge|=11.2%
T-48h: n=475  mean_pnl=-1.87%  hit=45.5%  |edge|=9.8%
T-72h: n=444  mean_pnl=-1.16%  hit=51.1%  |edge|=9.7%
```

**Interpretation:** No improvement at earlier horizons. MMs quote correctly from market creation. |edge| decreases slightly — meaning MM prices move toward implied prob over time, not away.

### H3: Thin markets ($1-5k volume)

```
N: 482
Mean PnL: -1.64%
Median: -2.00%
Hit rate: 15.1%        <- extreme tail outcome distribution
|edge|: 3.3%           <- lower than H2 (MMs quote tighter here, not looser)
Gross (no spread): +0.36%
```

**Interpretation:** Thin markets have smaller absolute edge, not larger. Spread kills the small gross completely. Hit rate 15% is an artifact of the few markets that trade at extreme probs.

### H4: Precipitation

```
N: 13 (too few for significance)
Mean PnL: -2.20%
Hit rate: 15.4%
|edge|: 15.2%
```

**Interpretation:** Niche underdeveloped. Cannot reject edge hypothesis with N=13, but no signal suggests presence either. Would need dedicated monthly precipitation markets to test properly, which don't exist in our sample.

## Why niche is efficient

Three structural reasons:

1. **No information asymmetry.** All participants use the same public forecast data (NWS, ECMWF, Open-Meteo). Retail brings no edge vs sophisticated MM.

2. **Atmospheric predictability ceiling.** T-24h temperature forecast skill (std ~3°F) is close to inherent predictability limit. Market prices incorporate this, leaving nothing for forecast model improvement.

3. **Market maker calibration on narrow buckets.** Quote distribution is consistent with full probability density function (PDF), not just central estimate. BUCKET markets (the majority by count) are priced to PDF quantiles.

## Cost of research

| Item | Time |
|------|------|
| Initial inventory scripts (v1-v5) | ~1.5h |
| Fixing OOM, Gamma pagination caps | ~1h |
| Edge analysis v1-v5 (parser, CLOB, Open-Meteo integration) | ~2h |
| Three-hypothesis test (H2/H3/H4) | ~1h |
| Runtime (non-interactive) | ~2h background |

No API costs. Server resources: negligible on existing VPS.

## What's reusable

1. **Pipeline is niche-agnostic.** Swap `is_weather()` filter + weather fetching for any other Polymarket category (tennis, crypto prices, election markets).
2. **CLOB price-history client** with retry, caching, and ±6h tolerance windowing.
3. **Multi-format question parser** handles GT/LT/BUCKET/RANGE patterns — transferable to sports spreads, crypto price thresholds.
4. **Three-hypothesis test structure** — time horizon, thin markets, alternative metric — applicable to any market class to confirm lack of edge.

## What we learned about Polymarket

- Gamma API has hard offset cap at ~250k markets (HTTPError afterward)
- CLOB prices-history returns 12h fidelity minimum for resolved markets (GitHub issue #216)
- `outcomePrices` on Gamma API reflects current state, not settlement price — need separate resolution check
- Polymarket generates ~8k markets/day (many low-volume, automated weather + sports lines)

## Decision framework used

| Scenario | Mean PnL threshold | Action |
|----------|---------------------|--------|
| Strong edge | > +7% | Build production pipeline |
| Marginal | +3% to +7% | Deeper investigation of subsets |
| Weak | +1% to +3% | Stop and document |
| No edge | < +1% | Stop and document |

All three hypotheses in phase 2 ended in the "No edge" bucket. Documentation (this repo) was the final deliverable.

## References

- Polymarket Gamma API: https://docs.polymarket.com/developers/gamma-markets-api
- CLOB prices-history endpoint: https://docs.polymarket.com/developers/CLOB/timeseries
- Open-Meteo archive: https://open-meteo.com/en/docs/historical-weather-api
- CLOB 12h fidelity issue: https://github.com/Polymarket/py-clob-client/issues/216
