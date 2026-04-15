# Decision Framework

Criteria used to evaluate edge before committing to production deployment or next iteration.

## Mean PnL thresholds

For retail-scale deployment ($5k-50k capital, Polymarket as primary venue):

| Range | Verdict | Next action |
|-------|---------|-------------|
| ≥ +7% per trade | Strong edge | Build production pipeline, real-money phase |
| +5% to +7% | Deployable | Validate with paper trading, check consistency across subsets |
| +3% to +5% | Marginal | Investigate concentration by city/kind/volume |
| +1% to +3% | Weak | Document + stop, not worth infrastructure cost |
| < +1% | No edge | Stop, explore different niche |

## Supporting metrics (all must pass for "Strong edge")

- **Hit rate > 50%** — otherwise edge is outlier-driven and unstable
- **Median ≈ Mean** — large gap indicates skew, small positive mean hides many losses
- **Positive across ≥ 3 of 4 question kinds** (GT/LT/BUCKET/RANGE)
- **Not concentrated in single city** — top city should contribute < 25% of PnL
- **Stable across time horizons** (T-24h, T-48h, T-72h) — if only works at one horizon, it's curve-fit

## Spread discount

Real Polymarket spreads on weather:
- Liquid markets (vol > $20k): 1-2%
- Medium markets ($5k-20k): 2-3%
- Thin markets ($1k-5k): 3-5%

We used 2% flat as conservative-friendly to finding edge. Real production would need per-market spread measurement.

## Forecast discount

Perfect forecast (observed value) assumes std=0. Real T-24h NWS forecast:
- Std ≈ 3°F (1.7°C) for next-day high temp
- Std ≈ 5°F (2.8°C) at T-72h

When reporting upper-bound edge, discount by factor 0.7 to approximate realistic forecast skill.

## Example discount chain (baseline H1)

```
Observed (perfect) edge:    +0.71% mean PnL
Forecast discount (×0.7):   +0.50% expected real PnL
Spread assumption (-2%):    already baked in
Real-world spread (-1%):    would reduce further to -0.5%
---
Net expected:               near-zero, negative on thin markets
```

## Monetization thresholds

For niche to be worth full-time attention:

- **Direct trading:** needs ≥ 15-20% annualized return on deployed capital to beat stablecoin yield (Aave USDC 4-6%) after crypto risk premium
- **Signal service:** needs Sharpe > 1.5 and 20+ trades/month for subscribers
- **B2B data product:** needs Sharpe > 2.0 on 3+ years walk-forward

Polymarket weather at +0.5% per trade × 500 trades/year = +250% theoretical return on deployed capital per year. But:
- Can't deploy full capital per trade (sizing 1-5%)
- Drawdowns from 40% hit rate strategy are severe
- Effective annual return closer to 5-15% at Kelly-safe sizing
- Below monetization threshold after effort cost

## When to stop vs iterate

**Stop if:**
- All major hypotheses FAIL with tight confidence
- Market structure explains lack of edge (like MMs using same inputs as us)
- Alternative niches have structural edge we don't have here (like cross-platform arb)

**Iterate if:**
- Edge exists in one subset but not others — investigate why
- Results contradict obvious hypothesis — bug likely
- Methodology has known weaknesses not yet patched

## When to declare negative result

A negative result is valid and valuable when:
- Multiple hypotheses tested (≥ 3)
- Upper-bound method used (perfect forecast / perfect information)
- Upper bound still fails
- Economic explanation for failure is consistent

For Polymarket weather, all four conditions met → confident negative result.
