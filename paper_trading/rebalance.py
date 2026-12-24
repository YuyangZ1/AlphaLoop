"""
Compute the buy/sell order list to move the Alpaca paper account from
its current holdings to the latest strategy target portfolio.

Pipeline:
    1. Load the latest rebalance from positions_oos.parquet (or
       positions_is.parquet if OOS doesn't exist yet).
    2. Pull the current account: equity, current positions.
    3. Pull a fresh price for every target ticker from Alpaca.
    4. Compute target $ for each ticker = target_weight * total_equity.
    5. Diff against current $ holding for each ticker.
       - If delta_dollars > 0 → buy notional.
       - If delta_dollars < 0 → sell qty (so we don't accidentally short
         past zero).
    6. Submit market orders (DAY time-in-force; Alpaca will queue them
       until the next market open if submitted off-hours).

This is intentionally a "rebalance to target" model, not an incremental
one — every run brings the account back to the latest strategy spec.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pandas as pd
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockLatestTradeRequest
from alpaca.trading.client import TradingClient
from alpaca.trading.enums import OrderSide, TimeInForce
from alpaca.trading.models import Order, Position, TradeAccount
from alpaca.trading.requests import MarketOrderRequest

ROOT = Path(__file__).resolve().parent.parent
STRAT_DIR = ROOT / "data" / "strategy"

# Below this dollar amount, skip the trade — it's noise and Alpaca
# will reject very small notional orders anyway.
MIN_TRADE_DOLLARS = 1.0


@dataclass
class PlannedOrder:
    ticker: str
    side: str          # "buy" or "sell"
    target_weight: float
    target_dollars: float
    current_dollars: float
    delta_dollars: float
    last_price: float
    qty: float | None = None        # for sells, the shares to sell
    notional: float | None = None   # for buys, the $ amount to buy


def load_latest_target_positions() -> pd.DataFrame:
    """Read the most recent strategy rebalance into (ticker, weight)."""
    candidates = [
        STRAT_DIR / "positions_oos.parquet",
        STRAT_DIR / "positions_is.parquet",
    ]
    src = next((p for p in candidates if p.exists()), None)
    if src is None:
        raise SystemExit(
            "No strategy positions found. Run `python -m strategy.run` "
            "(and ideally `--oos`) first."
        )
    df = pd.read_parquet(src)
    df["date"] = pd.to_datetime(df["date"])
    last_date = df["date"].max()
    latest = df[df["date"] == last_date][["ticker", "weight"]].copy()
    print(
        f"[positions] source: {src.name}   "
        f"rebal date: {last_date.date()}   "
        f"target names: {len(latest)}"
    )
    return latest


def _number(value: str | float | None, what: str) -> float:
    """An Alpaca amount, sent as a string. The SDK declares some optional; a
    missing one is an error, as float(None) always made it, now with a name."""
    if value is None:
        raise ValueError(f"Alpaca returned no {what}")
    return float(value)


def get_current_account(trading: TradingClient) -> dict:
    """Pull cash, equity, and the current position list as a dict."""
    # The SDK declares raw dicts as possible returns; they come only from a
    # client made with raw_data=True, which client.py never does.
    account = cast(TradeAccount, trading.get_account())
    raw_positions = cast(list[Position], trading.get_all_positions())
    current = {
        p.symbol: {
            "qty": float(p.qty),
            "market_value": _number(p.market_value, f"market value for {p.symbol}"),
            "avg_entry_price": float(p.avg_entry_price),
        }
        for p in raw_positions
    }
    return {
        "equity": _number(account.equity, "equity"),
        "cash": _number(account.cash, "cash"),
        "buying_power": _number(account.buying_power, "buying power"),
        "positions": current,
    }


def get_latest_prices(
    data_client: StockHistoricalDataClient, tickers: list[str]
) -> dict[str, float]:
    """Pull the latest trade price for each ticker from Alpaca."""
    if not tickers:
        return {}
    req = StockLatestTradeRequest(symbol_or_symbols=tickers)
    trades = data_client.get_stock_latest_trade(req)
    return {sym: float(t.price) for sym, t in trades.items()}


def plan_orders(
    targets: pd.DataFrame,
    account: dict,
    prices: dict[str, float],
) -> list[PlannedOrder]:
    """
    Return the list of orders that brings the account to the target
    portfolio. Includes both buys (deltas > 0) and sells (deltas < 0),
    PLUS sells for any name we currently hold that is NOT in the
    target list (full-exit).
    """
    equity = account["equity"]
    current = account["positions"]

    target_lookup = dict(zip(targets["ticker"], targets["weight"], strict=True))

    # Build the union of (current holdings) + (target names)
    all_names = set(target_lookup) | set(current)

    orders: list[PlannedOrder] = []
    for ticker in sorted(all_names):
        tgt_w = float(target_lookup.get(ticker, 0.0))
        tgt_dollars = tgt_w * equity
        cur_dollars = float(current.get(ticker, {}).get("market_value", 0.0))
        delta = tgt_dollars - cur_dollars
        last_price = float(prices.get(ticker, 0.0))

        if abs(delta) < MIN_TRADE_DOLLARS:
            continue
        if last_price <= 0:
            # No quote — skip (probably halted or invalid symbol)
            print(f"  [warn] no price for {ticker}, skipping")
            continue

        side = "buy" if delta > 0 else "sell"
        o = PlannedOrder(
            ticker=ticker,
            side=side,
            target_weight=tgt_w,
            target_dollars=tgt_dollars,
            current_dollars=cur_dollars,
            delta_dollars=delta,
            last_price=last_price,
        )
        if side == "buy":
            o.notional = round(delta, 2)
        else:
            # Sell by quantity so we close the position cleanly when the
            # target weight is 0.
            cur_qty = float(current[ticker]["qty"])
            if tgt_w == 0.0:
                o.qty = cur_qty
            else:
                o.qty = round(min(cur_qty, -delta / last_price), 4)
        orders.append(o)

    return orders


def submit_orders(
    trading: TradingClient,
    orders: list[PlannedOrder],
    dry_run: bool = True,
) -> list[dict]:
    """
    Submit (or print) each planned order. Returns a list of result
    dicts suitable for logging.
    """
    results: list[dict] = []
    for o in orders:
        record = {
            "ticker": o.ticker,
            "side": o.side,
            "target_weight": round(o.target_weight, 6),
            "delta_dollars": round(o.delta_dollars, 2),
            "last_price": round(o.last_price, 4),
            "qty": o.qty,
            "notional": o.notional,
            "status": "dry-run",
            "order_id": None,
            "error": None,
        }
        if dry_run:
            results.append(record)
            continue

        try:
            if o.side == "buy":
                req = MarketOrderRequest(
                    symbol=o.ticker,
                    notional=o.notional,
                    side=OrderSide.BUY,
                    time_in_force=TimeInForce.DAY,
                )
            else:
                req = MarketOrderRequest(
                    symbol=o.ticker,
                    qty=o.qty,
                    side=OrderSide.SELL,
                    time_in_force=TimeInForce.DAY,
                )
            resp = cast(Order, trading.submit_order(req))  # an Order unless raw_data=True
            record["status"] = "submitted"
            record["order_id"] = str(resp.id)
        except Exception as e:  # noqa: BLE001 (we want to log + continue)
            record["status"] = "error"
            record["error"] = str(e)
            print(f"  [error] {o.ticker} {o.side}: {e}")
        results.append(record)
    return results


def replay_run(run_id: str, trading: TradingClient) -> list[dict]:
    """
    Re-attempt a previously logged run's orders from the audit trail.

    Reads the (run_id, entity) rows written by submit_orders()/write_audit
    for this run_id and, for each one:
      - "dry-run" rows are never touched — a replay must not turn a safe
        dry-run into a real submission.
      - rows with an order_id are checked live against Alpaca; if that
        order is already filled/accepted (anything other than
        canceled/rejected/expired), it's left alone — replay must never
        double-submit an order that already went through.
      - a canceled/rejected/expired order that nonetheless partially
        filled before that happened is left alone too (marked
        "partial_needs_rebalance") — blindly resubmitting the original
        qty/notional on top of a partial fill would overbuy/oversell;
        the next ordinary /rebalance reconciles against actual holdings
        and corrects it safely.
      - if the live status can't be confirmed at all (lookup raised),
        the row is left alone too (marked "unknown_needs_check") rather
        than guessed at — resubmitting on top of an unconfirmed order is
        exactly the double-submission risk replay exists to avoid.
      - everything else (status == "error" with no order_id, or a
        confirmed canceled/rejected/expired order with zero fill) is
        resubmitted.

    Returns a results list in the same shape as submit_orders(), suitable
    for passing straight to write_audit(run_id=run_id) — which is now
    itself idempotent, so re-tagging with the same run_id just updates
    each entity's row to its latest outcome.
    """
    from db import read_audit

    past = read_audit(run_id=run_id)
    if not past:
        raise ValueError(f"no audit rows found for run_id={run_id}")

    results: list[dict] = []
    for row in past:
        if row.get("status") in ("dry-run", "skipped_dry_run"):
            # Must also match our own output status, not just the
            # original "dry-run": write_audit() persists whatever status
            # this function returns, so after one replay a dry-run row's
            # stored status becomes "skipped_dry_run". Without matching
            # that too, a second replay of the same run_id would no
            # longer recognize it as a dry-run — and since it has no
            # order_id, it would fall through to a real submission.
            results.append({**row, "status": "skipped_dry_run"})
            continue

        order_id = row.get("order_id")
        if order_id:
            try:
                existing = cast(Order, trading.get_order_by_id(order_id))
            except Exception:
                # can't confirm what happened to this order -> do NOT
                # guess and resubmit; that's the exact double-submission
                # risk this function exists to prevent.
                results.append({**row, "status": "unknown_needs_check"})
                continue

            status = existing.status.value  # .value, not str(enum) —
            # str(OrderStatus.CANCELED) is "OrderStatus.CANCELED", which
            # never matches the plain-string comparison below and would
            # make every order look "already done" regardless of status.
            if status not in ("canceled", "rejected", "expired"):
                results.append({**row, "status": "already_done"})
                continue
            if float(existing.filled_qty or 0) > 0:
                results.append({**row, "status": "partial_needs_rebalance"})
                continue

        ticker = row.get("entity")
        side = row.get("side")
        record = {
            "ticker": ticker,
            "side": side,
            "target_weight": None,
            "delta_dollars": row.get("delta_dollars"),
            "last_price": None,
            "qty": row.get("qty"),
            "notional": row.get("notional"),
            "status": "dry-run",
            "order_id": None,
            "error": None,
        }
        try:
            if side == "buy":
                req = MarketOrderRequest(
                    symbol=ticker,
                    notional=row.get("notional"),
                    side=OrderSide.BUY,
                    time_in_force=TimeInForce.DAY,
                )
            else:
                req = MarketOrderRequest(
                    symbol=ticker,
                    qty=row.get("qty"),
                    side=OrderSide.SELL,
                    time_in_force=TimeInForce.DAY,
                )
            resp = cast(Order, trading.submit_order(req))  # an Order unless raw_data=True
            record["status"] = "submitted"
            record["order_id"] = str(resp.id)
        except Exception as e:  # noqa: BLE001
            record["status"] = "error"
            record["error"] = str(e)
            print(f"  [replay error] {ticker} {side}: {e}")
        results.append(record)
    return results
