"""
Driver for paper trading on Alpaca.

Pulls the latest target portfolio from the strategy outputs, fetches the
current Alpaca paper-account state and fresh prices, computes the diff,
and either prints the planned orders (--dry-run, default) or submits them.

Every run writes a JSON log of the planned + executed orders to
`paper_trading/logs/{YYYY-MM-DDTHHMMSS}.json`. This is the audit trail
for every rebalance.

Usage:
    python -m paper_trading.run                  # dry-run (default, safe)
    python -m paper_trading.run --execute        # actually submit orders
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from paper_trading.client import get_data_client, get_trading_client
from paper_trading.rebalance import (
    get_current_account,
    get_latest_prices,
    load_latest_target_positions,
    plan_orders,
    submit_orders,
)

ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = ROOT / "paper_trading" / "logs"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Actually submit orders. Without this flag the script runs in "
        "dry-run mode and only prints what it would do.",
    )
    args = parser.parse_args()
    dry_run = not args.execute

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H%M%S")
    log_path = LOG_DIR / f"{timestamp}.json"

    print("=" * 60)
    print(f"Paper-trading rebalance — {'DRY RUN' if dry_run else 'EXECUTING'}")
    print("=" * 60)

    # 1. Connect
    trading = get_trading_client()
    data = get_data_client()

    # 2. Latest targets
    targets = load_latest_target_positions()

    # 3. Current account state
    account = get_current_account(trading)
    print(
        f"\n[account] equity=${account['equity']:,.2f}   "
        f"cash=${account['cash']:,.2f}   "
        f"buying_power=${account['buying_power']:,.2f}   "
        f"positions={len(account['positions'])}"
    )

    # 4. Fresh prices for all tickers we might touch
    needed = set(targets["ticker"]) | set(account["positions"])
    print(f"\n[prices] fetching latest trade for {len(needed)} tickers...")
    prices = get_latest_prices(data, sorted(needed))
    print(f"  got {len(prices)} prices")

    # 5. Plan
    orders = plan_orders(targets, account, prices)
    print(f"\n[plan] {len(orders)} orders planned")
    if orders:
        buys = sum(1 for o in orders if o.side == "buy")
        sells = len(orders) - buys
        buy_dollars = sum(o.notional or 0 for o in orders if o.side == "buy")
        sell_dollars = sum(
            (o.qty or 0) * o.last_price for o in orders if o.side == "sell"
        )
        print(
            f"  buys: {buys} (${buy_dollars:,.2f})   "
            f"sells: {sells} (${sell_dollars:,.2f})"
        )

    # 6. Submit (or just print)
    print(
        f"\n[execute] {'DRY-RUN — no orders sent' if dry_run else 'sending orders to Alpaca'}"
    )
    results = submit_orders(trading, orders, dry_run=dry_run)

    # 7. Log
    log_payload = {
        "timestamp_utc": timestamp,
        "mode": "dry-run" if dry_run else "executed",
        "account_equity": account["equity"],
        "account_cash": account["cash"],
        "target_rebal_date": str(targets.iloc[0].name) if not targets.empty else None,
        "orders": results,
    }
    log_path.write_text(json.dumps(log_payload, indent=2, default=str))
    print(f"\n[log] wrote {log_path}")

    # Print a compact table for the eyes
    print("\n=== Order detail ===")
    for r in results[:30]:
        marker = "BUY " if r["side"] == "buy" else "SELL"
        size = (
            f"${r['notional']:>10,.2f}"
            if r["notional"] is not None
            else f"{r['qty']:>10,.4f} sh"
        )
        print(
            f"  {marker}  {r['ticker']:<6}  {size}  @  ${r['last_price']:>9.2f}  "
            f"weight={r['target_weight']:>6.2%}  status={r['status']}"
        )
    if len(results) > 30:
        print(f"  ... and {len(results) - 30} more (see log file)")


if __name__ == "__main__":
    main()
