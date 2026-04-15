# Polymarket Weather Edge Research

Systematic test for retail-scale alpha in Polymarket weather markets using public forecast data.

**Period:** April 2026 | **Duration:** ~5 hours | **Markets analyzed:** 10,464 resolved weather markets | **Result:** no monetizable edge found

---

## TL;DR

Tested 3 hypotheses on 10,464 resolved Polymarket weather markets using observed weather values (Open-Meteo archive) as upper-bound "perfect forecast" proxy, and real T-24h/T-48h/T-72h CLOB prices.

| Hypothesis | Mean PnL per trade | Verdict |
|------------|---------------------|---------|
| H2 T-24h entry | +0.56% | FAIL |
| H2 T-48h entry | -1.87% | FAIL |
| H2 T-72h entry | -1.16% | FAIL |
| H3 thin markets (vol $1-5k) | -1.64% (gross +0.36%) | FAIL |
| H4 precipitation markets | -2.20% | FAIL (small N) |

**Conclusion:** Polymarket weather is structurally efficient for retail. Market makers already use the same public weather models (NWS, ECMWF, Open-Meteo). Even a hypothetical perfect 24h forecast produces ~0.5% gross edge before 2% spread — net zero or negative after costs.

This repo preserves the full methodology, 5 iterations of the edge analysis, and the resulting negative knowledge for future reference.

---

## Repo structure

```
weather-research/
├── README.md                         # this file
├── docs/
│   ├── research_summary.md           # full methodology + results
│   ├── iterations_log.md             # what went wrong in each v1-v5 + fix
│   └── decision_framework.md         # go/no-go criteria used
├── scripts/
│   ├── 01_inventory_v6.py            # final inventory script (stream-filter)
│   ├── 01_finalize_v6.py             # process cached markets into CSV
│   ├── 02_edge_analysis_v4.py        # base T-24h edge analysis
│   ├── 02_edge_analysis_v5.py        # 3-hypothesis test (H2/H3/H4)
│   └── legacy/                       # earlier iterations, kept for reference
│       ├── 01_inventory.py           # v1 (keyword soup, too noisy)
│       ├── 01_inventory_v2.py        # v2 (better filter)
│       ├── 01_inventory_v3.py        # v3 (incremental cache)
│       ├── 01_inventory_v5.py        # v5 (pre-OOM fix)
│       ├── 02_edge_analysis.py       # v1 (Mesonet, US-only)
│       ├── 02_edge_analysis_v2.py    # v2 (TG monitoring, broken parser)
│       └── 02_edge_analysis_v3.py    # v3 (Open-Meteo, no CLOB history)
└── data_samples/
    └── edge_results_sample.csv       # redacted sample (no token_ids)
```

---

## Methodology

### Phase 1 — Inventory

Pull all `closed=true` markets from Polymarket Gamma API, filter by strict weather regex patterns, exclude sports/geopolitics false positives. Gamma caps at offset ~250k; stream-processing required to avoid OOM on 245k+ markets per 30-day window.

Yielded 11,923 raw weather markets → 10,464 with past `endDate` + binary `yes_final_price` (0 or 1) + valid `clobTokenIds`.

### Phase 2 — Edge analysis (3 hypotheses)

For each market:

1. **Market price at T-Xh** via CLOB `prices-history` endpoint (12h fidelity for resolved markets)
2. **Observed weather** via Open-Meteo archive (free, global, no auth)
3. **Implied probability** from "perfect forecast" = observed value, assuming normal PDF with std=1.7°C at T-24h (typical NWS skill)
4. **PnL** = (outcome − entry_price) − 2% spread, direction chosen by implied > market

The use of observed values as forecast is deliberate: it gives **upper bound on edge**. If perfect forecast doesn't beat market + spread, real (imperfect) forecast definitely won't.

### Question patterns supported

- `"X°C or higher"` → GT (P(temp ≥ X))
- `"X°C or below"` → LT (P(temp ≤ X))
- `"X°C"` → BUCKET (P(X−0.5 ≤ temp < X+0.5), narrow ~1°C window)
- `"between X-Y°F"` → RANGE (P(X ≤ temp ≤ Y))

---

## Key results

### Overall edge by question kind

| Kind | N | Mean PnL | Hit rate | Mean \|edge\| |
|------|---|----------|----------|---------------|
| BUCKET | 426 | -1.94% | 43.9% | 9.4% |
| GT | 98 | +8.73% | 36.7% | 17.4% |
| LT | 51 | -2.02% | 17.6% | 7.4% |
| RANGE | 181 | +3.38% | 39.8% | 10.6% |
| **Total** | **756** | **+0.71%** | **40.2%** | **10.6%** |

### Time horizon (H2)

Market makers price correctly across all horizons. No advantage at T-72h vs T-24h.

### Thin markets (H3)

Gross edge +0.36% on vol $1-5k markets. Spread (2%) kills it completely to -1.64%. MMs quote thin markets at essentially the same level as liquid ones.

### Precipitation (H4)

Only 13 markets in sample passed parser — niche underdeveloped on Polymarket. Cannot reject confidently but trend negative.

---

## Why niche is efficient

1. **Public forecast data is the universal input.** MMs use the same Open-Meteo / NWS / ECMWF that retail would. No information asymmetry.
2. **Daily markets with T-24h settlement** — forecast skill is near-observed by then. Atmospheric predictability ceiling is hit.
3. **Narrow buckets (±1°C)** — MMs quote full PDF of forecast distribution, not just the mean. Pricing is calibrated to the model.
4. **Spread 2-3%** absorbs any residual edge.

The niche works for MMs (who collect spread + bet on their calibration) but not for retail forecast-vs-market bets.

---

## What would have made this monetizable

- **Sub-daily forecasts** with real-time update lag (NWS updates every 6h; if Polymarket created intra-day markets there could be a window). None currently exist.
- **Extreme weather events** (hurricanes, blizzards) where model ensemble spread is wide and human judgment can add. Too few markets to be a stable income.
- **Non-weather cross-correlated signals** (e.g. energy futures reacting before weather markets). Out of retail scope.

---

## Tech stack

- Python 3.12, pandas, numpy, scipy, requests
- Polymarket Gamma API (no auth) for market discovery
- Polymarket CLOB `prices-history` (no auth) for T-Xh market prices
- Open-Meteo historical archive API (no auth, free, global) for observed weather
- Telegram bot for progress monitoring during long runs

No paid APIs, no proprietary data. Full pipeline reproducible.

---

## Reproducing results

```bash
# 1. Fetch + filter inventory
python scripts/01_inventory_v6.py         # ~10 minutes, respects Gamma offset cap
python scripts/01_finalize_v6.py          # process cache into CSV

# 2. Run edge analysis
export TELEGRAM_BOT_TOKEN="..."           # optional, for progress notifications
export TELEGRAM_CHAT_ID="..."
python scripts/02_edge_analysis_v4.py     # baseline T-24h, ~30 min
python scripts/02_edge_analysis_v5.py     # H2/H3/H4 hypotheses, ~60 min
```

Output: `edge_results_v4.csv`, `edge_h2_timehorizon.csv`, `edge_h3_thin.csv`, `edge_h4_precip.csv`.

---

## License

MIT. Use this framework for any Polymarket niche — the methodology transfers (tennis, crypto, macro). The weather-specific parsers and models obviously need to be swapped.

## See also

- [Parent repo](https://github.com/kelbicdm-creator/btc-quant-research) — earlier BTC quant research with similar negative-result methodology
- Polymarket Gamma API docs: https://docs.polymarket.com/developers/gamma-markets-api
- Open-Meteo archive: https://open-meteo.com/en/docs/historical-weather-api
