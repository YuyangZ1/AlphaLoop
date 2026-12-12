"""
Scheduled paper trading: calendar, targets on fresh data, ledger, daily run.

The broker and the market-data client are fakes: no request leaves the
process. The fake data client serves a synthetic price panel; the fake
broker records every order and fills nothing until a test says so.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from paper_trading import daily, live
from paper_trading.ledger import Ledger
from paper_trading.rebalance import PlannedOrder
from strategy.portfolio import build_positions
from strategy.signal import compute_filter_volatility, compute_risk_adjusted_momentum

ROOT = Path(__file__).resolve().parent.parent
ET = "America/New_York"


def et(ts: str) -> datetime:
    return pd.Timestamp(ts, tz=ET).to_pydatetime()


# --------------------------------------------------------------------------
# Calendar
# --------------------------------------------------------------------------

@pytest.mark.parametrize("now, session", [
    ("2026-12-07 16:44", "2026-12-04"),   # Monday, before the close has settled
    ("2026-12-07 16:45", "2026-12-07"),   # Monday, 45 minutes after the close
    ("2026-12-05 12:00", "2026-12-04"),   # Saturday
    ("2026-11-26 20:00", "2026-11-25"),   # Thanksgiving: market closed
    ("2026-11-27 13:44", "2026-11-25"),   # early close at 13:00, not yet settled
    ("2026-11-27 13:45", "2026-11-27"),
    ("2026-12-08 09:00", "2026-12-07"),   # before the next open
])
def test_last_completed_session(now, session):
    assert live.last_completed_session(et(now)) == pd.Timestamp(session)


def test_last_completed_session_needs_a_timezone():
    with pytest.raises(ValueError):
        live.last_completed_session(datetime(2026, 12, 7, 22, 0))


@pytest.mark.parametrize("now, is_open", [
    ("2026-12-08 09:29", False), ("2026-12-08 09:30", True), ("2026-12-08 15:59", True),
    ("2026-12-08 16:00", False), ("2026-12-12 12:00", False),      # Saturday
    ("2026-11-27 12:59", True), ("2026-11-27 13:00", False),        # early close after Thanksgiving
    ("2026-07-09 09:45", True), ("2026-12-25 11:00", False),        # summer time; Christmas
])
def test_session_open(now, is_open):
    assert live.session_open(et(now)) is is_open


def test_session_open_needs_a_timezone():
    with pytest.raises(ValueError):
        live.session_open(datetime(2026, 12, 8, 12, 0))


def test_month_end_sessions_use_the_exchange_calendar():
    ends = live.month_end_sessions("2026-01-01", "2026-12-31")
    assert [str(d.date()) for d in ends] == [
        "2026-01-30", "2026-02-27", "2026-03-31", "2026-04-30", "2026-05-29", "2026-06-30",
        "2026-07-31", "2026-08-31", "2026-09-30", "2026-10-30", "2026-11-30", "2026-12-31",
    ]
    # A month counts only once its last session is reached: mid-December gives November.
    assert live.month_end_sessions("2026-11-01", "2026-12-30")[-1] == pd.Timestamp("2026-11-30")


@pytest.mark.parametrize("as_of, latest, upcoming", [
    ("2026-12-04", "2026-11-30", "2026-12-31"),
    ("2026-11-30", "2026-11-30", "2026-12-31"),   # the month-end itself
    ("2026-12-31", "2026-12-31", "2027-01-29"),   # 31 January 2027 is a Sunday
    ("2027-01-04", "2026-12-31", "2027-01-29"),
])
def test_latest_and_next_rebalance(as_of, latest, upcoming):
    assert live.latest_rebalance_date(as_of) == pd.Timestamp(latest)
    assert live.next_rebalance_date(as_of) == pd.Timestamp(upcoming)


def test_panel_sessions():
    s = live.panel_sessions("2026-11-30")
    assert len(s) == live.PANEL_SESSIONS and s[-1] == pd.Timestamp("2026-11-30")
    assert s.is_monotonic_increasing and s.is_unique
    with pytest.raises(ValueError):
        live.panel_sessions("2026-11-29")   # a Sunday


def test_bars_are_dated_in_new_york_time():
    idx = pd.MultiIndex.from_tuples([
        ("AAA", pd.Timestamp("2026-11-30 05:00", tz="UTC")),   # winter: midnight ET
        ("AAA", pd.Timestamp("2026-06-30 04:00", tz="UTC")),   # summer: midnight ET
    ], names=["symbol", "timestamp"])
    bars = pd.DataFrame({c: [1.0, 2.0] for c in
                         ["open", "high", "low", "close", "volume", "vwap", "trade_count"]}, index=idx)
    out = live.bars_to_long(bars)
    assert list(out["date"]) == [pd.Timestamp("2026-11-30"), pd.Timestamp("2026-06-30")]
    assert list(out.columns) == ["ticker", "date", "open", "high", "low", "close", "volume", "vwap"]


# --------------------------------------------------------------------------
# Targets
# --------------------------------------------------------------------------

PARAMS = live.load_params()
N_TICKERS = 300
REBAL = pd.Timestamp("2026-11-30")


def synthetic_panel(end="2026-12-04", n=N_TICKERS, seed=7) -> pd.DataFrame:
    sessions = pd.DatetimeIndex(live.nyse_schedule("2024-06-01", end).index)
    rng = np.random.default_rng(seed)
    drift = rng.normal(0.0004, 0.0006, n)
    rets = rng.normal(drift, rng.uniform(0.01, 0.03, n), (len(sessions), n))
    close = 50 * np.exp(np.cumsum(rets, axis=0))
    return pd.DataFrame(close, index=sessions, columns=[f"T{i:03d}" for i in range(n)])


def _et_day(t) -> pd.Timestamp:
    t = pd.Timestamp(t)
    t = t.tz_localize("UTC") if t.tzinfo is None else t
    return t.tz_convert(ET).tz_localize(None)


class FakeData:
    """Serves daily bars from a wide close panel, and latest trades."""

    def __init__(self, panel: pd.DataFrame, spy: pd.Series | None = None):
        self.panel = panel
        self.spy = spy
        self.requests = []
        self.now = None        # set to refuse queries into the last 15 minutes, as the data plan does

    def get_stock_bars(self, req):
        self.requests.append(req)
        if self.now is not None and pd.Timestamp(req.end, tz="UTC") > pd.Timestamp(self.now) - pd.Timedelta(minutes=15):
            raise RuntimeError("subscription does not permit querying recent SIP data")
        # The request holds naive UTC times, as alpaca-py stores them.
        start = _et_day(req.start).normalize()
        end = _et_day(req.end)
        wide = self.panel.assign(SPY=self.spy) if self.spy is not None else self.panel
        cols = [c for c in req.symbol_or_symbols if c in wide.columns]
        window = wide.loc[(wide.index >= start) & (wide.index <= end), cols]
        long = window.rename_axis(index="timestamp", columns="symbol").stack().dropna().rename("close")
        long = long.reset_index()
        long["timestamp"] = long["timestamp"].dt.tz_localize(ET).dt.tz_convert("UTC")
        df = long.set_index(["symbol", "timestamp"]).sort_index()
        px = df["close"]
        df = pd.DataFrame({"open": px, "high": px, "low": px, "close": px,
                           "volume": 1e6, "vwap": px, "trade_count": 100}, index=df.index)
        return SimpleNamespace(df=df)

    def get_stock_latest_trade(self, req):
        last = self.panel.iloc[-1]
        return {s: SimpleNamespace(price=float(last[s])) for s in req.symbol_or_symbols if s in last}


def expected_targets(panel: pd.DataFrame, date) -> pd.DataFrame:
    p = panel.loc[:date].iloc[-live.PANEL_SESSIONS:]
    pos = build_positions(
        compute_risk_adjusted_momentum(p, PARAMS["lookback_months"], PARAMS["skip_months"]),
        compute_filter_volatility(p, PARAMS["vol_filter_months"]),
        top_pct=PARAMS["top_pct"], vol_filter_pct=PARAMS["vol_filter_pct"],
        max_weight=PARAMS["max_weight"], min_universe_size=PARAMS["min_universe_size"])
    return pos[pos["date"] == pd.Timestamp(date)]


def test_targets_match_the_research_code_on_the_same_prices():
    panel = synthetic_panel()
    targets, info = live.targets_for(FakeData(panel), REBAL, PARAMS, list(panel.columns))
    want = expected_targets(panel, REBAL)
    assert sorted(targets["ticker"]) == sorted(want["ticker"])
    assert np.allclose(targets["weight"], 1 / len(want))
    assert info["panel_end"] == "2026-11-30" and info["tickers_after_cleaning"] == N_TICKERS


def test_prices_after_the_rebalance_date_cannot_change_the_targets():
    panel = synthetic_panel()
    moved = panel.copy()
    moved.loc[moved.index > REBAL] *= np.random.default_rng(1).uniform(0.2, 5.0, moved.shape[1])
    a, _ = live.targets_for(FakeData(panel), REBAL, PARAMS, list(panel.columns))
    b, _ = live.targets_for(FakeData(moved), REBAL, PARAMS, list(panel.columns))
    pd.testing.assert_frame_equal(a, b)


def test_a_name_that_stopped_trading_is_left_out():
    """A name with no trade on the signal date is not ranked, though cleaning fills its price."""
    panel = synthetic_panel()
    before, _ = live.targets_for(FakeData(panel), REBAL, PARAMS, list(panel.columns))
    gone = before["ticker"].iloc[0]
    stopped = panel.copy()
    stopped.loc[stopped.index > pd.Timestamp("2026-11-16"), gone] = np.nan   # last trade 11-16
    after, info = live.targets_for(FakeData(stopped), REBAL, PARAMS, list(panel.columns))
    assert gone not in set(after["ticker"])
    assert info["no_trade_on_date"] == [gone] and gone not in info["dropped"]


def test_missing_bars_on_the_rebalance_date_stop_the_run():
    panel = synthetic_panel(end="2026-11-27")
    with pytest.raises(RuntimeError, match="no bars for 2026-11-30"):
        live.targets_for(FakeData(panel), REBAL, PARAMS, list(panel.columns))


def test_compute_targets_needs_a_panel_ending_on_the_rebalance_date():
    panel = synthetic_panel()
    with pytest.raises(ValueError, match="not on the rebalance date"):
        live.compute_targets(panel, PARAMS, REBAL)


def _targets(n=93, w=None, tickers=None):
    tickers = tickers or [f"T{i:03d}" for i in range(n)]
    return pd.DataFrame({"ticker": tickers, "weight": w if w is not None else 1 / len(tickers),
                         "signal": 1.0})


@pytest.mark.parametrize("targets, msg", [
    (_targets(10), "10 target names"),
    (_targets(250), "250 target names"),
    (_targets(60, w=0.01), "sum to 0.6"),
    (_targets(40), "outside \\(0, max_weight\\]"),
    (_targets(tickers=["T000"] * 60), "duplicate"),
    (_targets(tickers=[f"T{i:03d}" for i in range(59)] + ["ZZZ"]), "outside the universe"),
])
def test_check_targets_refuses_a_portfolio_unlike_the_strategy(targets, msg):
    with pytest.raises(ValueError, match=msg):
        live.check_targets(targets, PARAMS, [f"T{i:03d}" for i in range(N_TICKERS)])


CLEAN = ROOT / "data" / "clean" / "close_wide.parquet"
FROZEN = ROOT / "data" / "strategy" / "positions_oos.parquet"


@pytest.mark.skipif(not (CLEAN.exists() and FROZEN.exists()), reason="research data not present")
def test_live_targets_reproduce_the_frozen_backtest_on_its_own_panel():
    """On the research panel, the live code picks what the backtest held."""
    wide = pd.read_parquet(CLEAN)
    frozen = pd.read_parquet(FROZEN)
    ends = live.month_end_sessions(wide.index[0], wide.index[-1])
    checked = 0
    for date in ends[ends >= frozen["date"].min()]:
        targets = live.compute_targets(wide.loc[:date], PARAMS, date)
        want = frozen[frozen["date"] == date]
        assert sorted(targets["ticker"]) == sorted(want["ticker"]), date
        assert np.allclose(targets["weight"].to_numpy(), want["weight"].to_numpy()[0])
        checked += 1
    assert checked == 6


# --------------------------------------------------------------------------
# Broker fake and daily runs
# --------------------------------------------------------------------------

class FakeBroker:
    def __init__(self, equity=100_000.0, positions=None):
        self.equity = equity
        self.positions = positions or {}      # ticker -> qty
        self.prices = {}
        self.submitted = []
        self.orders = {}                       # id -> state
        self.open = []
        self.reject = set()
        self.history = []                      # (session date, equity)
        self.untradable = set()

    def get_all_assets(self, req):
        symbols = [f"T{i:03d}" for i in range(N_TICKERS)] + ["GONE"]
        return [SimpleNamespace(symbol=s, tradable=s not in self.untradable) for s in symbols]

    def get_account(self):
        return SimpleNamespace(equity=str(self.equity), cash="0", buying_power=str(2 * self.equity))

    def get_all_positions(self):
        return [SimpleNamespace(symbol=t, qty=str(q), market_value=str(q * self.prices.get(t, 50.0)),
                                avg_entry_price="50") for t, q in self.positions.items()]

    def get_orders(self, req):
        return list(self.open)

    def submit_order(self, req):
        if req.symbol in self.reject:
            raise RuntimeError("rejected by the fake broker")
        self.submitted.append(req)
        oid = f"o{len(self.submitted)}"
        self.orders[oid] = SimpleNamespace(
            symbol=req.symbol, side=req.side, status=SimpleNamespace(value="accepted"),
            filled_qty="0", filled_avg_price=None, filled_at=None)
        return SimpleNamespace(id=oid)

    def get_order_by_id(self, oid):
        return self.orders[oid]

    def fill_all(self):
        for o in self.orders.values():
            o.status = SimpleNamespace(value="filled")
            o.filled_qty = "1.5"
            o.filled_avg_price = "50.0"
            o.filled_at = pd.Timestamp("2026-12-08 14:30", tz="UTC")

    def get_portfolio_history(self, req):
        stamps = [int((pd.Timestamp(d, tz=ET) + pd.Timedelta(hours=20)).timestamp()) for d, _ in self.history]
        return SimpleNamespace(timestamp=stamps, equity=[e for _, e in self.history])


@pytest.fixture
def market(monkeypatch):
    panel = synthetic_panel(end="2026-12-08")
    spy = pd.Series(np.linspace(600, 610, len(panel)), index=panel.index)
    monkeypatch.setattr(live, "load_universe", lambda path=None: list(panel.columns))
    return FakeData(panel, spy), panel, spy


def test_a_dry_run_sends_nothing_and_starts_no_record(tmp_path, market):
    data, _, _ = market
    broker = FakeBroker(positions={"T001": 10.0, "T299": 5.0})
    ledger = Ledger(tmp_path)
    s = daily.run(ledger, broker, data, now=et("2026-12-07 18:00"), execute=False)
    assert broker.submitted == []
    assert s["rebalanced"] == "dry-run" and s["rebalance_date"] == "2026-11-30"
    assert ledger.rebalance("2026-11-30")["mode"] == "dry-run"
    assert "start" not in ledger.meta() and not ledger.equity_path.exists()
    assert ledger.meta()["next_rebalance"] == "2026-12-31"


def test_an_executed_run_trades_once_and_records_the_day(tmp_path, market):
    data, panel, spy = market
    broker = FakeBroker(positions={"T001": 10.0, "T299": 3.0, "GONE": 2.0})
    ledger = Ledger(tmp_path)

    s = daily.run(ledger, broker, data, now=et("2026-12-07 18:00"), execute=True)
    rec = ledger.rebalance("2026-11-30")
    assert s["rebalanced"] == "executed" and rec["mode"] == "executed"
    assert rec["session"] == "2026-12-07" and ledger.meta()["start"] == "2026-12-07"

    sides = [o.side.value for o in broker.submitted]
    assert sides == sorted(sides, key=lambda x: x != "sell"), "sells go first"
    sold = {o.symbol: o.qty for o in broker.submitted if o.side.value == "sell"}
    assert "T299" not in {t["ticker"] for t in rec["targets"]}
    assert sold.get("T299") == 3.0, "a name outside the targets is sold in full"
    assert "GONE" not in sold and rec["unpriced"] == ["GONE"], "a holding without a price is reported"
    bought = {o.symbol for o in broker.submitted if o.side.value == "buy"}
    assert bought <= {t["ticker"] for t in rec["targets"]}
    assert sum(o.notional for o in broker.submitted if o.side.value == "buy") <= broker.equity + 1.0  # cents of rounding

    # Same day again: nothing new is sent, and the executed record is kept.
    n = len(broker.submitted)
    daily.run(ledger, broker, data, now=et("2026-12-07 19:00"), execute=True)
    assert len(broker.submitted) == n
    assert ledger.rebalance("2026-11-30")["run_at"] == rec["run_at"]


def test_the_next_day_records_fills_and_equity(tmp_path, market):
    data, panel, spy = market
    broker = FakeBroker()
    ledger = Ledger(tmp_path)
    daily.run(ledger, broker, data, now=et("2026-12-07 18:00"), execute=True)
    broker.fill_all()
    broker.history = [("2026-12-04", 99_000.0), ("2026-12-07", 100_000.0), ("2026-12-08", 101_000.0)]
    n = len(broker.submitted)

    s = daily.run(ledger, broker, data, now=et("2026-12-08 18:00"), execute=True)
    assert len(broker.submitted) == n and s["rebalanced"] is None
    fills = ledger.rebalance("2026-11-30")["fills"]
    assert len(fills["orders"]) == n and {f["status"] for f in fills["orders"]} == {"filled"}
    assert ledger.open_fill_checks() == []

    rows = ledger.equity()
    assert [r["date"] for r in rows] == ["2026-12-07", "2026-12-08"], "history before the start is left out"
    assert rows[0]["spy_return"] is None
    assert rows[1]["spy_return"] == pytest.approx(spy["2026-12-08"] / spy["2026-12-07"] - 1)
    assert rows[1]["equity"] == 101_000.0


def test_a_missed_month_end_is_traded_by_the_next_run(tmp_path, market):
    data, _, _ = market
    broker = FakeBroker()
    ledger = Ledger(tmp_path)
    # Runs on 2026-11-30 and 2026-12-01 never happened; the 2026-12-02 run catches up.
    s = daily.run(ledger, broker, data, now=et("2026-12-02 18:00"), execute=True)
    assert s["rebalance_date"] == "2026-11-30" and s["rebalanced"] == "executed"


def test_a_run_while_the_market_is_open_defers_the_rebalance(tmp_path, market):
    data, _, _ = market
    broker = FakeBroker()
    ledger = Ledger(tmp_path)
    s = daily.run(ledger, broker, data, now=et("2026-12-08 11:00"), execute=True)
    assert s["rebalanced"] == "deferred" and broker.submitted == []
    assert ledger.rebalance("2026-11-30") is None and "start" not in ledger.meta()

    s = daily.run(ledger, broker, data, now=et("2026-12-08 17:00"), execute=True)
    assert s["rebalanced"] == "executed" and broker.submitted


@pytest.mark.parametrize("first, later", [("2026-12-07 17:00", "2026-12-07 23:12"),
                                          ("2026-12-07 16:46", "2026-12-08 00:05")])
def test_runs_never_ask_for_the_last_15_minutes_of_data(tmp_path, market, first, later):
    # Run 8 failed at 23:12 New York time: its SPY query ended at 23:00.
    data, _, _ = market
    broker = FakeBroker()
    broker.history = [("2026-12-07", 100_000.0)]
    ledger = Ledger(tmp_path)
    for t in (first, later):
        data.now = et(t)
        daily.run(ledger, broker, data, now=et(t), execute=True)
    assert ledger.rebalance("2026-11-30")["mode"] == "executed"
    assert [r["date"] for r in ledger.equity()] == ["2026-12-07"]


def test_open_orders_block_a_rebalance(tmp_path, market):
    data, _, _ = market
    broker = FakeBroker()
    broker.open = [SimpleNamespace(id="x")]
    with pytest.raises(daily.RebalanceRefused, match="still open"):
        daily.run(Ledger(tmp_path), broker, data, now=et("2026-12-07 18:00"), execute=True)
    assert broker.submitted == []


def test_rejected_orders_leave_the_rebalance_pending(tmp_path, market):
    data, _, _ = market
    broker = FakeBroker()
    ledger = Ledger(tmp_path)
    targets, _ = live.targets_for(data, REBAL, PARAMS, list(data.panel.columns))
    broker.reject = {targets["ticker"].iloc[0]}
    with pytest.raises(daily.RebalanceRefused, match="not accepted"):
        daily.run(ledger, broker, data, now=et("2026-12-07 18:00"), execute=True)
    assert ledger.rebalance("2026-11-30")["mode"] == "partial"
    assert "start" not in ledger.meta()

    broker.reject = set()
    s = daily.run(ledger, broker, data, now=et("2026-12-08 18:00"), execute=True)
    rec = ledger.rebalance("2026-11-30")
    assert s["rebalanced"] == "executed" and rec["previous_attempts"][0]["mode"] == "partial"


def test_fills_cover_the_orders_of_an_earlier_partial_attempt(tmp_path, market):
    data, _, _ = market
    broker = FakeBroker()
    ledger = Ledger(tmp_path)
    targets, _ = live.targets_for(data, REBAL, PARAMS, list(data.panel.columns))
    broker.reject = {targets["ticker"].iloc[-1]}           # the last buy fails, the rest are sent
    with pytest.raises(daily.RebalanceRefused):
        daily.run(ledger, broker, data, now=et("2026-12-07 18:00"), execute=True)
    first = [o.symbol for o in broker.submitted]
    assert first, "the partial attempt reached the broker"

    broker.reject = set()
    broker.fill_all()
    daily.run(ledger, broker, data, now=et("2026-12-08 18:00"), execute=True)
    broker.fill_all()
    daily.run(ledger, broker, data, now=et("2026-12-09 18:00"), execute=True)

    fills = ledger.rebalance("2026-11-30")["fills"]["orders"]
    assert [f["order_id"] for f in fills] == list(broker.orders), "every accepted order, earlier attempt first"
    assert len(fills) > len(ledger.rebalance("2026-11-30")["orders"])
    assert ledger.open_fill_checks() == []


def test_fills_recorded_for_fewer_orders_than_were_sent_are_checked_again(tmp_path):
    ledger = Ledger(tmp_path)
    order = {"ticker": "AAA", "side": "buy", "order_id": "o2"}
    ledger.write_rebalance({"rebalance_date": "2026-11-30", "mode": "executed", "orders": [order],
                            "previous_attempts": [{"mode": "partial", "orders": [dict(order, order_id="o1")]}],
                            "fills": {"checked_at": "x", "orders": [{"order_id": "o2", "status": "filled"}]}})
    assert len(ledger.open_fill_checks()) == 1


def test_untradable_targets_are_held_as_cash(tmp_path, market):
    data, _, _ = market
    targets, _ = live.targets_for(data, REBAL, PARAMS, list(data.panel.columns))
    # Four of about 60: under the 10% limit, over the 5% allowed for missing prices,
    # so they must be set aside before the price check.
    gone = set(targets["ticker"].iloc[:4])
    held = next(t for t in data.panel.columns if t not in set(targets["ticker"]))   # priced, not a target
    broker = FakeBroker(positions={"T001": 4.0, held: 2.0})
    broker.untradable = gone | {held}
    ledger = Ledger(tmp_path)
    s = daily.run(ledger, broker, data, now=et("2026-12-07 18:00"), execute=True)
    rec = ledger.rebalance("2026-11-30")
    assert s["rebalanced"] == "executed" and rec["mode"] == "executed"
    assert rec["not_tradable"] == sorted(gone) and rec["held_not_tradable"] == [held]
    sent = {o.symbol for o in broker.submitted}
    assert not sent & (gone | {held}), "nothing is sent for a name the broker does not trade"
    weight = float(targets["weight"].iloc[0])
    bought = sum(o.notional for o in broker.submitted if o.side.value == "buy")
    assert bought <= broker.equity * (1 - 4 * weight) + 1.0, "their weight stays in cash"


def test_too_many_untradable_targets_refuse_the_rebalance(tmp_path, market):
    data, _, _ = market
    targets, _ = live.targets_for(data, REBAL, PARAMS, list(data.panel.columns))
    broker = FakeBroker()
    broker.untradable = set(targets["ticker"].iloc[: len(targets) // 10 + 1])
    with pytest.raises(daily.RebalanceRefused, match="not tradable"):
        daily.run(Ledger(tmp_path), broker, data, now=et("2026-12-07 18:00"), execute=True)
    assert broker.submitted == []


def _order(side, ticker="AAA", qty=None, notional=None):
    return PlannedOrder(ticker=ticker, side=side, target_weight=0.01, target_dollars=0,
                        current_dollars=0, delta_dollars=0, last_price=10.0, qty=qty, notional=notional)


@pytest.mark.parametrize("orders, prices, msg", [
    ([_order("sell", qty=11.0)], {"AAA": 10.0}, "against 10.0 held"),
    ([_order("sell", qty=0.0)], {"AAA": 10.0}, "against"),
    ([_order("buy", notional=None)], {"AAA": 10.0}, "positive notional"),
    ([_order("buy", notional=60_000.0), _order("buy", "BBB", notional=40_001.5)],
     {"AAA": 10.0}, "exceed equity"),
    ([], {"AAA": 0.0, "T000": 0.0}, "no price for 2 target"),
])
def test_check_orders_refuses_unsafe_orders(orders, prices, msg):
    account = {"equity": 100_000.0, "positions": {"AAA": {"qty": 10.0}}}
    targets = _targets(tickers=["AAA"] + [f"T{i:03d}" for i in range(19)])
    prices = {**{f"T{i:03d}": 10.0 for i in range(19)}, **prices}
    with pytest.raises(daily.RebalanceRefused, match=msg):
        daily.check_orders(orders, targets, account, prices)


# --------------------------------------------------------------------------
# Ledger
# --------------------------------------------------------------------------

def test_an_executed_rebalance_is_never_overwritten(tmp_path):
    ledger = Ledger(tmp_path)
    ledger.write_rebalance({"rebalance_date": "2026-11-30", "mode": "dry-run", "orders": []})
    ledger.write_rebalance({"rebalance_date": "2026-11-30", "mode": "executed", "orders": []})
    with pytest.raises(RuntimeError, match="never overwritten"):
        ledger.write_rebalance({"rebalance_date": "2026-11-30", "mode": "dry-run", "orders": []})


def test_equity_file_round_trips_and_rejects_bad_rows(tmp_path):
    ledger = Ledger(tmp_path)
    rows = [{"date": "2026-12-07", "equity": 100_000.0, "spy_return": None},
            {"date": "2026-12-08", "equity": 100_512.34, "spy_return": 0.0031234567891234}]
    ledger.write_equity(rows)
    assert ledger.equity() == rows
    with pytest.raises(ValueError, match="increasing"):
        ledger.write_equity(rows[::-1])
    with pytest.raises(ValueError, match="bad equity"):
        ledger.write_equity([{"date": "2026-12-07", "equity": float("nan"), "spy_return": None}])


def test_ledger_files_are_plain_json(tmp_path, market):
    data, _, _ = market
    ledger = Ledger(tmp_path)
    daily.run(ledger, FakeBroker(), data, now=et("2026-12-07 18:00"), execute=True)
    for p in tmp_path.rglob("*.json"):
        json.loads(p.read_text())   # no NaN, no Infinity
    assert not list(tmp_path.rglob("*.tmp"))


def test_the_site_data_builds_from_a_ledger_the_daily_run_wrote(tmp_path, market):
    from scripts import paper_site

    data, _, spy = market
    broker = FakeBroker()
    ledger = Ledger(tmp_path)
    daily.run(ledger, broker, data, now=et("2026-12-07 18:00"), execute=True)
    broker.fill_all()
    broker.history = [("2026-12-07", 100_000.0), ("2026-12-08", 100_500.0)]
    daily.run(ledger, broker, data, now=et("2026-12-08 18:00"), execute=True)

    p = paper_site.build_payload(tmp_path)
    assert p["status"] == "running" and p["dates"] == ["2026-12-07", "2026-12-08"]
    assert p["strategy"][-1] == pytest.approx(0.005)
    assert p["rebalances"][0]["filled"] == p["rebalances"][0]["orders"] == len(broker.submitted)
    assert p["holdings"]["tickers"] == sorted(t["ticker"] for t in ledger.rebalance("2026-11-30")["targets"])


def test_orders_not_yet_final_are_checked_again(tmp_path, market):
    data, _, _ = market
    broker = FakeBroker()
    ledger = Ledger(tmp_path)
    daily.run(ledger, broker, data, now=et("2026-12-07 18:00"), execute=True)
    daily.run(ledger, broker, data, now=et("2026-12-08 08:00"), execute=True)   # before the open
    assert {f["status"] for f in ledger.rebalance("2026-11-30")["fills"]["orders"]} == {"accepted"}
    assert len(ledger.open_fill_checks()) == 1

    broker.fill_all()
    daily.run(ledger, broker, data, now=et("2026-12-08 18:00"), execute=True)
    assert {f["status"] for f in ledger.rebalance("2026-11-30")["fills"]["orders"]} == {"filled"}
    assert ledger.open_fill_checks() == []
