# Scheduled Paper Trading

The strategy trades an Alpaca paper account on a schedule, with no manual steps. No real money is involved.

```bash
python -m paper_trading.daily --ledger _ledger              # dry run: plans, sends nothing
python -m paper_trading.daily --ledger _ledger --execute    # sends orders to the paper account
```

## How a run works

1. **Dates.** Find the last completed NYSE session and the last month-end.
2. **Fills.** Look up earlier orders and record what filled.
3. **Rebalance**, once a month. Download fresh daily bars, clean them with the research rules, compute the target weights, and send the orders for the next open.
4. **Record.** Save the account, every order and every fill to the ledger.

GitHub Actions runs this on every trading day. The site is then rebuilt through the same CI checks as any code change.

## Safeguards

- Only the paper endpoint is accepted.
- Targets are checked before trading: number of names, total weight, weight cap.
- Orders are checked too: no sale larger than the holding, no buying beyond the account's value.
- An executed month is never traded twice, and a missed month is picked up by the next run.
- No orders are sent while the market is open or while earlier orders are still working.
- A separate daily check alerts the maintainer if a session is missing from the ledger.

## Ledger

Every run is one commit on the [`paper-ledger`](https://github.com/YuyangZ1/AlphaLoop/tree/paper-ledger) branch: targets, orders, fills and daily account values. Executed records are never overwritten.

## Code

| File | Role |
|---|---|
| `paper_trading/live.py` | Trading calendar, fresh bars, target weights |
| `paper_trading/daily.py` | One daily run |
| `paper_trading/rebalance.py` | Order planner and submission |
| `paper_trading/ledger.py` | Ledger files |
| `paper_trading/watchdog.py` | Daily check of the ledger |
