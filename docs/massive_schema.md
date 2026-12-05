# Massive Data Schema (as used in this project)

This document maps out **which parts of the Massive API this project actually
uses** and what fields they return. It is deliberately narrow — Massive
exposes many more endpoints (options, futures, forex, crypto, financials, etc.)
that we do not touch. If we ever extend the pipeline, this doc grows.

The Massive REST API is Polygon-style: same URL structure, same field names.
That means the schema below applies almost 1:1 to Polygon too, so if we ever
switch providers the join keys stay the same.

Reference: https://massive.com/docs/rest/stocks

---

## 1. What we use today

Exactly ONE endpoint — the daily aggregate bars:

```
GET https://api.massive.com/v2/aggs/ticker/{ticker}/range/1/day/{from}/{to}
    ?adjusted=true
    &sort=asc
    &limit=50000
    &apiKey={MASSIVE_API_KEY}
```

Called from `fetcher/fetch_massive.py::_fetch_one`.

### 1.1 Request parameters

| Parameter | Type   | Meaning |
|-----------|--------|---------|
| `ticker`  | str    | Symbol, e.g. `AAPL`. Class shares use dot (`BRK.B`). |
| `from`    | ISO date | Start of window, inclusive. |
| `to`      | ISO date | End of window, inclusive. |
| `adjusted`| bool   | `true` → split- and dividend-adjusted OHLC. We always send `true`. |
| `sort`    | asc/desc | We use `asc` so records land in chronological order. |
| `limit`   | int    | Max rows per response (50 000 = 200 trading years, so effectively unbounded for our window). |
| `apiKey`  | str    | Auth. Read from `MASSIVE_API_KEY` in `.env`. |

### 1.2 Response schema (one bar per trading day)

Massive's raw JSON uses one-letter keys. We rename them on ingest — the
mapping is in `fetcher/fetch_massive.py::_fetch_one`.

| Raw key | Renamed to    | Type   | Meaning |
|---------|---------------|--------|---------|
| `t`     | `timestamp_ms`| int    | Unix ms at bar start (00:00 UTC of the trading day). |
| `o`     | `open`        | float  | Adjusted open. |
| `h`     | `high`        | float  | Adjusted high. |
| `l`     | `low`         | float  | Adjusted low. |
| `c`     | `close`       | float  | Adjusted close. Everything downstream keys off this. |
| `v`     | `volume`      | float  | Total shares traded during the session. |
| `vw`    | `vwap`        | float  | Volume-weighted average price for the session. |
| `n`     | `n_trades`    | int    | Number of individual trades. **We do not persist this.** |

Plus two we inject ourselves during ingest:

| Field   | Type   | Meaning |
|---------|--------|---------|
| `ticker`| str    | Injected from the request path (Massive doesn't echo it in each bar). |
| `date`  | date   | Derived from `timestamp_ms`. This is what everything else joins on. |

### 1.3 The primary key

**`(ticker, date)`**. Every downstream file (`panel_long.parquet`,
`close_wide.parquet`, IS/OOS slices, strategy positions, backtest results) is
keyed on this pair. There is no separate ID column — Massive doesn't hand out
persistent identifiers like PERMNO or CUSIP through this endpoint.

**This is a known limitation.** Ticker symbols get reused when companies
delist and new ones take the symbol, which is exactly how we got burned on
BNY (see §4). If we want a proper join key we need to hit Massive's
`/v3/reference/tickers` endpoint (see §2.1) to pull CUSIP / FIGI per bar, or
switch to CRSP for the master universe.

---

## 2. What Massive exposes but we don't use

Documented so we know where to look if we want to extend.

### 2.1 Reference data — `/v3/reference/tickers`

Ticker master list. Fields typically include: `ticker`, `name`, `market`,
`locale`, `primary_exchange`, `type` (`CS` = common stock, `ETF`, `ADR`, ...),
`active`, `currency_name`, `cik`, `composite_figi`, `share_class_figi`,
`last_updated_utc`.

**Why it matters for us**: the `active` flag + FIGI give us the persistent
identifier we'd need to solve survivorship bias inside Massive (rather than
punting to CRSP). Not confirmed we can access historical inactive tickers on
our tier — Polygon requires a paid plan for that; Massive likely mirrors.

### 2.2 Corporate actions

- `/v3/reference/splits` — split_from / split_to ratio, execution_date, ticker
- `/v3/reference/dividends` — cash_amount, declaration_date, ex_dividend_date,
   pay_date, record_date, ticker, dividend_type

**Why we don't fetch these**: we set `adjusted=true` on the aggregates
endpoint, which folds splits + dividends into the OHLC we already store. Only
worth fetching separately if we want the raw (unadjusted) series or want to
event-study around ex-dividend / split dates.

### 2.3 Financial statements — `/vX/reference/financials`

Quarterly / annual filings pulled from SEC EDGAR: income statement, balance
sheet, cash flow. Keyed by ticker + fiscal period.

**Why we don't use these**: our current strategy is purely price-based.
Fundamentals would unlock value/quality signals but that's a whole other
project.

### 2.4 What Massive does NOT have

- **CRSP-quality delisted stocks** with delisting return.
   Massive keeps history for tickers that later delisted, but the last few
   days of a wind-down are typically messy or missing (see BNY case in §4),
   and there is no delisting-code + delisting-return record like CRSP's.
- **PERMNO** (CRSP's persistent security ID).
- **Historical S&P 500 membership** as a first-class table.
- **Corporate bonds** — see the Mergent add-on task.

---

## 3. Local schema (what we persist)

Files under `data/`:

```
data/raw/{ticker}.parquet
    columns: ticker, date, open, high, low, close, volume, vwap
    key:     (ticker, date)
    source:  one file per Massive API call, one row per trading day

data/clean/panel_long.parquet
    columns: ticker, date, open, high, low, close, volume, vwap
    key:     (ticker, date)
    source:  concat of raw/, aligned to NYSE calendar, forward-filled, filtered

data/clean/close_wide.parquet
    index:   date (DatetimeIndex, NYSE trading days)
    cols:    tickers
    values:  adjusted close
    source:  pivot of panel_long on close

data/clean/panel_long_is.parquet   ← IS slice of panel_long
data/clean/panel_long_oos.parquet  ← OOS slice
data/clean/close_wide_is.parquet   ← IS slice of close_wide
data/clean/close_wide_oos.parquet  ← OOS slice
data/clean/split.json              ← IS/OOS boundary metadata
```

Every join in the whole project is on `(ticker, date)` — there is no other key.

---

## 4. Known data-quality issues with Massive

Populated as we find them. Also encoded in `cleaning/clean.py`.

### 4.1 BNY (BNY Mellon) — stale predecessor series

BNY Mellon renamed from `BK` to `BNY` on 2024-10-28. Massive's `BNY` series is
the **delisted predecessor** that held the ticker before the rename — it sits
at ~$10 with frequent zero-volume days for the whole window. The real BNY
Mellon (which trades ~$60–100) is not accessible under `BNY` on our tier.

**Mitigation**: hardcoded `KNOWN_BAD_TICKERS = {"BNY"}` in
`cleaning/clean.py`, and the zero-volume-fraction filter would have caught it
independently.

**Root cause**: no PERMNO. Massive keys by ticker only, so a symbol reuse
silently swaps the security under us. This is exactly the class of bug CRSP's
PERMNO was designed to prevent.

### 4.2 Survivorship bias in the universe

We seed the universe from Wikipedia's **current** S&P 500 constituents in
`universe/fetch_sp500.py`. Companies that were in the index and later
delisted (Lehman, Bear Stearns, Silicon Valley Bank, ...) are missing.

**Mitigation**: currently just documented as a known limitation. **This is
the CRSP-based fix in Step 3** of the WRDS integration.

### 4.3 Forward-fill masks trading halts

`cleaning/clean.py` forward-fills price on missing days and zero-fills volume.
This makes NaN handling easy downstream but hides genuine trading halts (which
matter for turnover / cost realism). Documented as a known simplification.

---

## 5. Summary

**One-liner**: we use Massive's aggregates endpoint only, key everything on
`(ticker, date)`, and that ticker-only key is the root of both known data
issues (BNY, survivorship bias). The CRSP integration is designed to sidestep
this by pulling from a source that has a proper persistent ID (PERMNO) and
maintains delisted-security history.
