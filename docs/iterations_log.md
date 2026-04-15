# Iterations Log — What Went Wrong and How It Was Fixed

Honest postmortem of each version. Saved here because future research on Polymarket niches will hit the same walls.

## v1 — Keyword soup + Mesonet-only

**Files:** `01_inventory.py`, `02_edge_analysis.py`

**What it did:** Fetched all closed markets, filtered by broad keyword list (`heat`, `cold`, `hot`, `snow`, `hurricane`, ...), tried to pull observed values from Iowa Mesonet ASOS.

**Problems:**
1. Keyword filter matched 7,581 "weather" markets from 100k fetched — but top-20 were all NBA Miami Heat, NHL Carolina Hurricanes, US-Iran geopolitics. "hurricane" and "heat" as team names poisoned the sample
2. Iowa Mesonet only covers US stations — most Polymarket weather markets are Seoul, Shanghai, London, Tokyo
3. Mesonet CSV parser broken by metadata lines starting with `#`
4. No proper resolution filter — used `outcomePrices[0] > 0.5` as "outcome", but this was live mid-price, not settlement

**Lesson:** Never trust keyword lists without validating top-N by volume. Always sanity-check filter output.

## v2 — Strict regex filter + TG monitoring

**Files:** `01_inventory_v2.py`, `02_edge_analysis_v2.py`

**What it did:** Replaced keywords with explicit weather regex patterns (`high temperature in`, `inches of snow`, `NOAA`). Added exclude patterns for sports and Iran. Added Telegram progress bot.

**Problems:**
1. Inventory script silently stuck at page 120 (of MAX 250) — likely network glitch, no retry logic
2. CSV never written because script didn't reach save statement
3. Edge analysis CSV parser still broken for Mesonet
4. Still assumed US-only cities

**Lesson:** Always write intermediate results. `try/finally` save is mandatory for multi-hour scripts.

## v3 — Incremental cache + Open-Meteo global

**Files:** `01_inventory_v3.py`, `02_edge_analysis_v3.py`

**What it did:** Added resumable cache (`markets_raw_cache.jsonl`) written every page. Switched weather source to Open-Meteo (global, no auth). Added 4 question pattern types (GT/LT/BUCKET/RANGE) with Celsius/Fahrenheit detection.

**Problems:**
1. `endDate` distribution showed 100% markets in April 2026 — pagination stopped at the first month due to early-stop trigger on empty page
2. `parse_question` had `'lat'` KeyError on some paths — function didn't always return full dict
3. **Critical:** Used `outcomePrices` as "outcome" proxy — for unresolved markets this is current mid-price, not final. Hit rate came out at 0%
4. Processed 1,500 markets; got mean PnL = -2.000% because all "outcomes" were False

**Lesson:** `endDate < today` filter is mandatory before treating `outcomePrices` as settlement. Also: if a result looks mathematically impossible (100% loss), there's a bug, not a market finding.

## v4 — Real T-24h from CLOB + proper resolved filter

**Files:** `01_inventory_v4.py`, `02_edge_analysis_v4.py`

**What it did:** Added CLOB `prices-history` fetching to get real T-24h mid-price. Filter `yes_final_price < 0.05 or > 0.95` for truly binary resolved markets. Monthly date-window pagination on Gamma.

**Problems:**
1. Date window parameters `end_date_min`/`end_date_max` on Gamma API **don't work** as documented — ignored, returned all markets regardless
2. Script continued pagination to offset 60k+ before SSL errors hit
3. Eventually hit Gamma's hard cap at ~250k offset

**Lesson:** Don't trust API docs without testing. Always verify filter parameters return expected subsets.

## v5 — Simple single-pass with kill-switch

**Files:** `01_inventory_v5.py`

**What it did:** Reverted to simple `order=endDate desc` pagination. Added early-stop when min endDate < target cutoff. Retry with exponential backoff. Incremental cache resume.

**Problems:**
1. Script ran 490 pages, collecting 245,000 markets in RAM before dumping to cache
2. `Killed` by OOM (2GB VPS) when loading cache into pandas
3. Early stop never triggered because 30 days of Polymarket generates 245k markets (too dense to reach cutoff in MAX_PAGES)

**Lesson:** Polymarket market density is much higher than intuition suggests (~8k/day). Must stream-filter during fetch, never load all markets into memory.

## v6 — Stream-filter during fetch (final)

**Files:** `01_inventory_v6.py`, `01_finalize_v6.py`

**What it did:** Apply `is_weather()` filter during batch processing, only write matching markets to cache. Separate finalize step reads the smaller weather cache and builds CSV. Added `inventory_v6_state.json` for resume.

**Problems:**
- Hit Gamma's ~250k offset cap (HTTPError loop)
- But by then had 11,923 weather markets cached — enough for analysis

**Lesson:** Gamma offset cap is a real constraint. Future niches may need alternative discovery (tags, categories, event-based pagination).

---

## CLOB price-history iterations

**Problem encountered:** `prices-history` returns 12h fidelity minimum for resolved markets (confirmed by GitHub issue #216 on py-clob-client). T-24h is obtainable. T-6h or T-1h are not.

**Workaround used:** `get_price_at_offset()` queries 48h window before settlement and picks point nearest to target timestamp, rejects if gap > 6h (or 8h for earlier horizons).

## Edge metric iterations

**v1-v3:** Used `outcomePrices[0] > 0.5` as outcome — wrong for unresolved markets.

**v4:** Used `yes_final_price < 0.05 or > 0.95` to identify truly resolved markets, then outcome = 1.0 if > 0.5 else 0.0.

**v5:** Same, applied to 3 hypotheses in one pass with shared cache.

## Summary of failed assumptions

| Assumption | Reality |
|------------|---------|
| "Weather keywords unambiguously identify weather markets" | Sports teams (Heat, Hurricanes) polluted 60% of matches |
| "Most Polymarket weather is US (NWS coverage)" | Majority is Asia (Seoul, Shanghai, Tokyo), some EU |
| "Gamma date filters work" | They don't |
| "30-day window means 1000-5000 markets" | Means 245,000 markets |
| "outcomePrices = settlement outcome" | Only for resolved markets (need explicit filter) |
| "2GB RAM is enough for filtering market JSON" | No — stream-process or OOM |
| "CLOB prices-history supports hourly fidelity" | Only for active markets, 12h for resolved |
