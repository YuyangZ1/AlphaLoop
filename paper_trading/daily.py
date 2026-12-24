"""
Scheduled paper trading: one run per trading day, after the close.

    python -m paper_trading.daily --ledger ledger            # dry run
    python -m paper_trading.daily --ledger ledger --execute  # send orders

The GitHub Actions workflow .github/workflows/paper.yml runs this on
weekdays after the US close, against the Alpaca paper account only
(paper_trading/client.py refuses any other endpoint). Each run:

  1. Finds the last completed NYSE session, D, and the latest month-end
     session on or before it, T.
  2. Records the fills of orders sent earlier that had not reached a final
     state.
  3. If the T rebalance has not been executed: rebuilds the strategy's
     target weights from fresh bars ending on T (paper_trading/live.py),
     checks them, plans the orders that move the account to those weights
     and sends them, sells first. Orders sent after the close are market
     orders for the next open. A missed run is made up by the next one,
     since T stays pending until it is executed.
  4. Records the account's daily equity from Alpaca's portfolio history and
     SPY's daily total return, from the first executed rebalance on.

Nothing is sent without --execute. A rebalance is refused while orders are
still open, or when the targets or orders fail their checks; the run then
exits with an error so the workflow shows it.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from paper_trading import live
from paper_trading.ledger import Ledger, sent_orders
from paper_trading.rebalance import get_current_account, get_latest_prices, plan_orders, submit_orders

# Planned orders may skip at most this share of target names for want of a price.
MAX_MISSING_PRICE_SHARE = 0.05
# At most this share of target names may be untradable at the broker (taken
# over or delisted after the signal date); their weight is held in cash.
MAX_UNTRADABLE_SHARE = 0.10


class RebalanceRefused(RuntimeError):
    pass


def order_state(trading, order_id: str) -> dict:
    o = trading.get_order_by_id(order_id)
    status = getattr(o.status, "value", o.status)
    filled_at = getattr(o, "filled_at", None)
    price = getattr(o, "filled_avg_price", None)
    return {
        "order_id": str(order_id),
        "ticker": o.symbol,
        "side": getattr(o.side, "value", o.side),
        "status": str(status),
        "filled_qty": float(o.filled_qty or 0),
        "filled_avg_price": None if price is None else float(price),
        "filled_at": None if filled_at is None else pd.Timestamp(filled_at).isoformat(),
    }


def tradable_symbols(trading) -> set[str]:
    """Symbols the broker will currently accept orders for."""
    from alpaca.trading.enums import AssetClass, AssetStatus
    from alpaca.trading.requests import GetAssetsRequest

    assets = trading.get_all_assets(GetAssetsRequest(status=AssetStatus.ACTIVE,
                                                     asset_class=AssetClass.US_EQUITY))
    return {a.symbol for a in assets if a.tradable}


def open_orders(trading) -> list:
    from alpaca.trading.enums import QueryOrderStatus
    from alpaca.trading.requests import GetOrdersRequest

    return list(trading.get_orders(GetOrdersRequest(status=QueryOrderStatus.OPEN)))


def check_orders(orders, targets: pd.DataFrame, account: dict, prices: dict) -> None:
    """Refuse orders that could leave the account short, levered or half-built."""
    missing = [t for t in targets["ticker"] if prices.get(t, 0) <= 0]
    if len(missing) > MAX_MISSING_PRICE_SHARE * len(targets):
        raise RebalanceRefused(f"no price for {len(missing)} target names: {missing[:10]}")
    for o in orders:
        if o.side == "sell":
            held = account["positions"].get(o.ticker, {}).get("qty", 0.0)
            if o.qty is None or o.qty <= 0 or o.qty > held + 1e-9:
                raise RebalanceRefused(f"sell of {o.qty} {o.ticker} against {held} held")
        elif o.notional is None or o.notional <= 0:
            raise RebalanceRefused(f"buy of {o.ticker} without a positive notional")
    buys = sum(o.notional for o in orders if o.side == "buy")
    if buys > account["equity"] + 1.0:
        raise RebalanceRefused(f"buys of ${buys:,.2f} exceed equity ${account['equity']:,.2f}")


def update_fills(ledger: Ledger, trading, checked_at: str) -> int:
    n = 0
    for record in ledger.open_fill_checks():
        fills = [order_state(trading, o["order_id"]) for o in sent_orders(record)]
        ledger.update_fills(record["rebalance_date"], fills, checked_at)
        n += 1
    return n


def rebalance(ledger: Ledger, trading, data, *, rebalance_date: pd.Timestamp,
              session: pd.Timestamp, execute: bool, run_at: str) -> dict:
    """Plan (and with execute, send) the orders for one month-end rebalance."""
    pending = open_orders(trading)
    if pending:
        raise RebalanceRefused(f"{len(pending)} orders are still open; not rebalancing over them")

    params = live.load_params()
    targets, info = live.targets_for(data, rebalance_date, params)
    account = get_current_account(trading)

    # A target the broker no longer trades (taken over or delisted after the
    # signal date) keeps its weight in cash until the next rebalance; a
    # holding it no longer trades is left as it is.
    tradable = tradable_symbols(trading)
    not_tradable = sorted(set(targets["ticker"]) - tradable)
    if len(not_tradable) > MAX_UNTRADABLE_SHARE * len(targets):
        raise RebalanceRefused(f"{len(not_tradable)} target names are not tradable: {not_tradable[:10]}")
    held_not_tradable = sorted(set(account["positions"]) - tradable)
    to_trade = targets[~targets["ticker"].isin(not_tradable)]

    # Prices only for tradable names: the planner skips a name without a
    # price, so an untradable holding gets no order.
    names = sorted((set(to_trade["ticker"]) | set(account["positions"])) & tradable)
    prices = get_latest_prices(data, names)
    unpriced = [t for t in names if prices.get(t, 0) <= 0]
    orders = plan_orders(to_trade, account, prices)
    check_orders(orders, to_trade, account, prices)
    orders.sort(key=lambda o: (o.side != "sell", o.ticker))   # sells first

    results = submit_orders(trading, orders, dry_run=not execute)
    errors = [r for r in results if r["status"] == "error"]
    mode = "dry-run" if not execute else ("partial" if errors else "executed")

    record = {
        "rebalance_date": str(rebalance_date.date()),
        "session": str(session.date()),
        "run_at": run_at,
        "mode": mode,
        "params": params,
        "data": info,
        "targets": [
            {"ticker": r.ticker, "weight": float(r.weight), "signal": float(r.signal)}
            for r in targets.itertuples()
        ],
        "account_before": {
            "equity": account["equity"],
            "cash": account["cash"],
            "positions": len(account["positions"]),
        },
        "not_tradable": not_tradable,
        "held_not_tradable": held_not_tradable,
        "unpriced": unpriced,
        "orders": results,
        "fills": None,
    }
    previous = ledger.rebalance(record["rebalance_date"])
    if previous is not None and previous["mode"] == "partial":
        record["previous_attempts"] = previous.pop("previous_attempts", []) + [previous]
    ledger.write_rebalance(record)
    return record


def equity_rows(trading, data, start: str, session: pd.Timestamp) -> list[dict]:
    """Daily equity from Alpaca's portfolio history and SPY's total return."""
    from alpaca.trading.requests import GetPortfolioHistoryRequest

    start_ts = pd.Timestamp(start)
    hist = trading.get_portfolio_history(GetPortfolioHistoryRequest(
        start=start_ts.tz_localize(live.EXCHANGE_TZ).to_pydatetime(), timeframe="1D"))
    points = {}
    for ts, eq in zip(hist.timestamp, hist.equity, strict=True):
        if eq is None or not eq > 0:
            continue
        day = pd.Timestamp(ts, unit="s", tz="UTC").tz_convert(live.EXCHANGE_TZ).normalize().tz_localize(None)
        if start_ts <= day <= session:
            points[day] = float(eq)
    if not points:
        return []
    spy = live.spy_returns(data, start_ts - pd.Timedelta(days=10), session)
    rows = []
    for i, day in enumerate(sorted(points)):
        ret = None
        if i > 0:
            if day not in spy.index:
                raise RuntimeError(f"no SPY return for {day.date()}")
            ret = float(spy[day])
        rows.append({"date": str(day.date()), "equity": points[day], "spy_return": ret})
    return rows


def run(ledger: Ledger, trading, data, *, now: datetime, execute: bool) -> dict:
    run_at = pd.Timestamp(now).tz_convert("UTC").isoformat()
    session = live.last_completed_session(now)
    target_date = live.latest_rebalance_date(session)
    meta = ledger.meta()
    summary = {"session": str(session.date()), "rebalance_date": str(target_date.date()),
               "fills_checked": update_fills(ledger, trading, run_at), "rebalanced": None}

    if live.session_open(now) and not ledger.executed(str(target_date.date())):
        # Orders sent now would fill at intraday prices; a run after the close
        # or before the next open sends them instead.
        summary["rebalanced"] = "deferred"
    elif not ledger.executed(str(target_date.date())):
        record = rebalance(ledger, trading, data, rebalance_date=target_date,
                           session=session, execute=execute, run_at=run_at)
        summary["rebalanced"] = record["mode"]
        summary["orders"] = len(record["orders"])
        if record["mode"] == "executed" and "start" not in meta:
            meta["start"] = str(session.date())

    if "start" in meta:
        rows = equity_rows(trading, data, meta["start"], session)
        if rows:
            ledger.write_equity(rows)
        summary["equity_rows"] = len(rows)

    meta.update({
        "as_of": str(session.date()),
        "next_rebalance": str(live.next_rebalance_date(session).date()),
        "last_run_utc": run_at,
    })
    ledger.write_meta(meta)
    if summary["rebalanced"] == "partial":
        raise RebalanceRefused("some orders were not accepted; see the rebalance record")
    return summary


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--ledger", type=Path, required=True, help="ledger directory")
    parser.add_argument("--execute", action="store_true", help="send orders (default: dry run)")
    args = parser.parse_args(argv)

    from paper_trading.client import get_data_client, get_trading_client

    now = datetime.now(timezone.utc)
    print(f"[paper] {'EXECUTE' if args.execute else 'dry run'} at {now.isoformat()}")
    try:
        summary = run(Ledger(args.ledger), get_trading_client(), get_data_client(),
                      now=now, execute=args.execute)
    except RebalanceRefused as e:
        print(f"[paper] refused: {e}", file=sys.stderr)
        return 1
    for k, v in summary.items():
        print(f"  {k}: {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

