// Backtest kernel: hand-calculated cases, the no-look-ahead properties of the
// signal, and the portfolio rules. Agreement with the Python reference on
// real and random panels is tested from Python (tests/test_kernel.py).

#include <gtest/gtest.h>

#include <algorithm>
#include <cmath>
#include <limits>
#include <random>
#include <stdexcept>
#include <vector>

#include "alphaloop/backtest.hpp"

using namespace alphaloop::backtest;

namespace {

constexpr double kNaN = std::numeric_limits<double>::quiet_NaN();
constexpr double kCost = 5.0 / 10'000;

// The Python tests' four-day panel: A and B both move into day 1.
Panel two_assets() {
  return Panel(4, 2, {80, 120, 100, 100, 110, 100, 121, 90}, {1, 1, 1, 1});
}

// A random-walk panel with one month key per 21 days.
Panel random_panel(std::size_t days, std::size_t assets, std::uint64_t seed) {
  std::mt19937_64 rng(seed);
  std::normal_distribution<double> step(0.0004, 0.02);
  std::vector<double> close(days * assets);
  for (std::size_t a = 0; a < assets; ++a) {
    double px = 50.0 + double(a);
    for (std::size_t d = 0; d < days; ++d) {
      px *= std::exp(step(rng));
      close[d * assets + a] = px;
    }
  }
  std::vector<std::int32_t> month(days);
  for (std::size_t d = 0; d < days; ++d) month[d] = std::int32_t(d / 21);
  return Panel(days, assets, std::move(close), std::move(month));
}

Panel with_close(const Panel& p, std::size_t day, std::size_t asset, double value) {
  std::vector<double> close(p.days() * p.assets());
  std::vector<std::int32_t> month(p.days());
  for (std::size_t d = 0; d < p.days(); ++d) {
    month[d] = std::int32_t(d / 21);
    for (std::size_t a = 0; a < p.assets(); ++a) close[d * p.assets() + a] = p.close(d, a);
  }
  close[day * p.assets() + asset] = value;
  return Panel(p.days(), p.assets(), std::move(close), std::move(month));
}

}  // namespace

// ---- Panel ------------------------------------------------------------------

TEST(BacktestPanel, RejectsMalformedInput) {
  EXPECT_THROW(Panel(2, 2, {1, 2, 3}, {1, 1}), std::invalid_argument);
  EXPECT_THROW(Panel(2, 1, {1, 2}, {1}), std::invalid_argument);
  EXPECT_THROW(Panel(2, 1, {1, 0}, {1, 1}), std::invalid_argument);
  EXPECT_THROW(Panel(2, 1, {1, -3}, {1, 1}), std::invalid_argument);
  EXPECT_THROW(Panel(2, 1, {1, std::numeric_limits<double>::infinity()}, {1, 1}),
               std::invalid_argument);
  EXPECT_THROW(Panel(2, 1, {1, 2}, {2, 1}), std::invalid_argument);
  EXPECT_NO_THROW(Panel(2, 1, {1, kNaN}, {1, 1}));
}

TEST(BacktestPanel, ReturnsNeedBothPrices) {
  const Panel p(3, 1, {100, kNaN, 120}, {1, 1, 1});
  EXPECT_TRUE(std::isnan(p.ret(0, 0)));
  EXPECT_TRUE(std::isnan(p.ret(1, 0)));
  EXPECT_TRUE(std::isnan(p.ret(2, 0)));  // no filling across the gap
  const Panel q = two_assets();
  EXPECT_DOUBLE_EQ(q.ret(1, 0), 0.25);
  EXPECT_DOUBLE_EQ(q.log_ret(2, 0), std::log(110.0) - std::log(100.0));
}

TEST(BacktestPanel, MonthEndIsTheLastDayOfEachMonth) {
  const Panel p(5, 1, {1, 1, 1, 1, 1}, {24'012, 24'012, 24'013, 24'013, 24'014});
  EXPECT_FALSE(p.month_end(0));
  EXPECT_TRUE(p.month_end(1));
  EXPECT_FALSE(p.month_end(2));
  EXPECT_TRUE(p.month_end(3));
  EXPECT_TRUE(p.month_end(4));
}

// ---- Quantile -----------------------------------------------------------------

TEST(BacktestQuantile, LinearInterpolationLikePandas) {
  EXPECT_DOUBLE_EQ(quantile_linear({4, 1, 3, 2}, 0.8), 3.4);
  EXPECT_DOUBLE_EQ(quantile_linear({4, 1, 3, 2}, 0.5), 2.5);
  EXPECT_DOUBLE_EQ(quantile_linear({4, 1, 3, 2}, 0.0), 1.0);
  EXPECT_DOUBLE_EQ(quantile_linear({4, 1, 3, 2}, 1.0), 4.0);
  EXPECT_DOUBLE_EQ(quantile_linear({7}, 0.3), 7.0);
  EXPECT_TRUE(std::isnan(quantile_linear({}, 0.5)));
  // An exact index returns that element exactly, so `>= cutoff` keeps it.
  EXPECT_EQ(quantile_linear({0.1, 0.7, 0.3, 0.9, 0.5}, 0.75), 0.7);
  // Past the midpoint numpy interpolates back from the upper value, which
  // rounds differently; expected value from pandas.Series.quantile.
  EXPECT_EQ(quantile_linear({-0.736, -0.163, -0.482}, 0.85), -0x1.08e8a71de69adp-2);
}

// ---- Signal -------------------------------------------------------------------

TEST(BacktestSignal, MatchesTheFormula) {
  const Panel p = random_panel(200, 1, 3);
  const std::size_t day = 150, len = 2 * 21, skip = 21;
  double cum = 0, sum = 0;
  for (std::size_t d = day - skip - len + 1; d <= day - skip; ++d) {
    cum += std::log(p.close(d, 0)) - std::log(p.close(d - 1, 0));
    sum += p.ret(d, 0);
  }
  double ss = 0;
  const double mean = sum / len;
  for (std::size_t d = day - skip - len + 1; d <= day - skip; ++d)
    ss += (p.ret(d, 0) - mean) * (p.ret(d, 0) - mean);
  const double vol = std::sqrt(ss / (len - 1)) * std::sqrt(252.0);
  EXPECT_NEAR(momentum_signal(p, day, 0, 2, 1), (std::exp(cum) - 1) / vol, 1e-12);
}

TEST(BacktestSignal, NaNUntilTheWindowIsFilled) {
  const Panel p = random_panel(200, 1, 4);
  // 2-month lookback, 1-month skip: the first return is on day 1, so the
  // first full window ends on day 42 and is used on day 63.
  EXPECT_TRUE(std::isnan(momentum_signal(p, 62, 0, 2, 1)));
  EXPECT_FALSE(std::isnan(momentum_signal(p, 63, 0, 2, 1)));
  EXPECT_TRUE(std::isnan(filter_volatility(p, 20, 0, 1)));
  EXPECT_FALSE(std::isnan(filter_volatility(p, 21, 0, 1)));
}

TEST(BacktestSignal, IgnoresFutureAndSkippedPrices) {
  const Panel p = random_panel(200, 1, 5);
  const std::size_t day = 120;
  const double s = momentum_signal(p, day, 0, 3, 1);
  const double v = filter_volatility(p, day, 0, 3);
  // Any price after `day` leaves both unchanged; so does any price in the
  // skipped month for the signal.
  for (std::size_t d : {day + 1, day + 40}) {
    const Panel q = with_close(p, d, 0, p.close(d, 0) * 3);
    EXPECT_EQ(momentum_signal(q, day, 0, 3, 1), s);
    EXPECT_EQ(filter_volatility(q, day, 0, 3), v);
  }
  for (std::size_t d : {day - 20, day}) {
    const Panel q = with_close(p, d, 0, p.close(d, 0) * 3);
    EXPECT_EQ(momentum_signal(q, day, 0, 3, 1), s);
  }
  // A price inside the lookback window does change it.
  const Panel q = with_close(p, day - 40, 0, p.close(day - 40, 0) * 3);
  EXPECT_NE(momentum_signal(q, day, 0, 3, 1), s);
}

TEST(BacktestSignal, MissingPriceInWindowGivesNaN) {
  const Panel p = random_panel(200, 1, 6);
  const Panel q = with_close(p, 100, 0, kNaN);
  EXPECT_TRUE(std::isnan(momentum_signal(q, 130, 0, 2, 1)));
  EXPECT_TRUE(std::isnan(filter_volatility(q, 110, 0, 1)));
  EXPECT_FALSE(std::isnan(filter_volatility(q, 125, 0, 1)));  // window has moved past it
}

TEST(BacktestSignal, ZeroVolatilityGivesNaN) {
  std::vector<double> close(100, 10.0);
  std::vector<std::int32_t> month(100, 0);
  const Panel p(100, 1, close, month);
  EXPECT_TRUE(std::isnan(momentum_signal(p, 80, 0, 2, 1)));
}

// ---- Portfolio ------------------------------------------------------------------

TEST(BacktestPositions, RebalancesOnMonthEndsWithEqualCappedWeights) {
  const Panel p = random_panel(300, 60, 7);
  StrategyParams params;
  params.lookback_months = 2;
  params.vol_filter_months = 3;
  params.vol_filter_pct = 0.2;
  params.min_universe_size = 10;
  params.max_weight = 1.0;
  const auto pos = build_positions(p, params);
  ASSERT_FALSE(pos.empty());
  EXPECT_EQ(pos.front().day, 83u);  // first month end with a 63-day filter window
  for (const auto& r : pos) {
    EXPECT_TRUE(p.month_end(r.day));
    EXPECT_DOUBLE_EQ(r.weight, 1.0 / r.assets.size());
    EXPECT_TRUE(std::is_sorted(r.assets.begin(), r.assets.end()));
  }
  params.max_weight = 0.01;
  for (const auto& r : build_positions(p, params)) EXPECT_EQ(r.weight, 0.01);
}

TEST(BacktestPositions, VolatilityFilterThenTopSignal) {
  const Panel p = random_panel(300, 60, 8);
  StrategyParams params;
  params.lookback_months = 2;
  params.vol_filter_months = 3;
  params.vol_filter_pct = 0.25;
  params.top_pct = 0.3;
  params.min_universe_size = 10;
  const auto pos = build_positions(p, params);
  ASSERT_FALSE(pos.empty());
  for (const auto& r : pos) {
    std::vector<double> vols, sigs;
    for (std::size_t a = 0; a < 60; ++a) vols.push_back(filter_volatility(p, r.day, a, 3));
    const double vcut = quantile_linear(vols, 0.75);
    std::vector<std::size_t> survivors;
    for (std::size_t a = 0; a < 60; ++a)
      if (vols[a] < vcut) { survivors.push_back(a); sigs.push_back(momentum_signal(p, r.day, a, 2, 1)); }
    const double scut = quantile_linear(sigs, 0.7);
    std::vector<std::size_t> expected;
    for (std::size_t i = 0; i < survivors.size(); ++i)
      if (sigs[i] >= scut) expected.push_back(survivors[i]);
    EXPECT_EQ(r.assets, expected) << "day " << r.day;
  }
}

TEST(BacktestPositions, CutoffTiesFollowTheReference) {
  // 11 names: the 80% quantile falls exactly on the 9th-ranked value, so the
  // cutoff equals that name's value. The signal rule keeps it (>=); the
  // volatility filter drops it (<).
  const Panel p = random_panel(300, 11, 11);
  StrategyParams params;
  params.lookback_months = 2;
  params.vol_filter_months = 3;
  params.min_universe_size = 1;
  params.max_weight = 1.0;
  params.vol_filter_pct = 0.0;
  params.top_pct = 0.2;
  for (const auto& r : build_positions(p, params)) EXPECT_EQ(r.assets.size(), 3u) << r.day;
  params.vol_filter_pct = 0.2;
  params.top_pct = 1.0;  // keep every survivor
  for (const auto& r : build_positions(p, params)) EXPECT_EQ(r.assets.size(), 8u) << r.day;
}

TEST(BacktestPositions, SkipsSmallUniversesAndHonoursTheWindow) {
  const Panel p = random_panel(300, 30, 9);
  StrategyParams params;
  params.lookback_months = 2;
  params.vol_filter_months = 3;
  params.min_universe_size = 31;
  EXPECT_TRUE(build_positions(p, params).empty());
  params.min_universe_size = 10;
  const auto all = build_positions(p, params);
  Window w;
  w.rebalance_first = 150;
  w.rebalance_last = 230;
  const auto some = build_positions(p, params, w);
  ASSERT_FALSE(some.empty());
  for (const auto& r : some) EXPECT_TRUE(r.day >= 150 && r.day <= 230);
  std::size_t inside = 0;
  for (const auto& r : all) inside += (r.day >= 150 && r.day <= 230) ? 1 : 0;
  EXPECT_EQ(some.size(), inside);
}

// ---- Backtest -------------------------------------------------------------------

TEST(BacktestRun, NavDriftAndCostsMatchHandCalculation) {
  const Panel p = two_assets();
  const auto bt = run_backtest(p, {{1, 0.5, {0, 1}}, {3, 0.5, {0, 1}}}, 5.0);
  const double nav1 = 1.0 * (1 - 1.0 * kCost);
  const double g2 = 0.5 * 0.10;
  const double nav2 = nav1 * (1 + g2);
  double wa = 0.5 * 1.10 / (1 + g2), wb = 0.5 / (1 + g2);
  const double g3 = wa * 0.10 + wb * -0.10;
  wa = wa * 1.10 / (1 + g3);
  wb = wb * 0.90 / (1 + g3);
  const double turnover3 = std::abs(0.5 - wa) + std::abs(0.5 - wb);
  const double nav3 = nav2 * (1 + g3) * (1 - turnover3 * kCost);

  EXPECT_EQ(bt.day, (std::vector<std::size_t>{1, 2, 3}));
  EXPECT_NEAR(bt.nav[0], nav1, 1e-15);
  EXPECT_NEAR(bt.nav[1], nav2, 1e-15);
  EXPECT_NEAR(bt.nav[2], nav3, 1e-15);
  EXPECT_NEAR(bt.cost[2], turnover3 * kCost, 1e-18);
  EXPECT_EQ(bt.n_positions, (std::vector<int>{2, 2, 2}));
}

TEST(BacktestRun, WeightsSetAtACloseEarnNothingThatDay) {
  const auto bt = run_backtest(two_assets(), {{1, 1.0, {0}}}, 0.0);
  EXPECT_EQ(bt.gross_return[0], 0.0);
  EXPECT_NEAR(bt.gross_return[1], 0.10, 1e-15);
}

TEST(BacktestRun, ExitedNamesStopContributing) {
  const auto bt = run_backtest(two_assets(), {{1, 0.5, {0, 1}}, {2, 1.0, {0}}}, 0.0);
  EXPECT_EQ(bt.n_positions, (std::vector<int>{2, 1, 1}));
  EXPECT_NEAR(bt.gross_return[2], 0.10, 1e-15);
}

TEST(BacktestRun, RejectsEmptyOrOutOfRangePositions) {
  EXPECT_THROW(run_backtest(two_assets(), {}, 5.0), std::invalid_argument);
  EXPECT_THROW(run_backtest(two_assets(), {{9, 1.0, {0}}}, 5.0), std::invalid_argument);
  EXPECT_THROW(run_backtest(two_assets(), {{1, 1.0, {0}}, {1, 1.0, {1}}}, 5.0),
               std::invalid_argument);
}

TEST(BacktestRun, FirstDayOfTheSliceEarnsNothing) {
  // Rebalance on day 1, but the backtest sees the panel from day 2: the
  // rebalance is outside the slice. From day 1, the slice's first day is 1.
  Window w;
  w.backtest_first = 2;
  EXPECT_THROW(run_backtest(two_assets(), {{1, 1.0, {0}}}, 0.0, w), std::invalid_argument);
  const auto bt = run_backtest(two_assets(), {{1, 1.0, {0}}, {2, 1.0, {1}}}, 0.0, w);
  EXPECT_EQ(bt.day.front(), 2u);
  EXPECT_EQ(bt.gross_return[0], 0.0);
  EXPECT_NEAR(bt.gross_return[1], -0.10, 1e-15);
}

// ---- Metrics and sweep --------------------------------------------------------------

TEST(BacktestMetrics, KnownNav) {
  const Metrics m = compute_metrics({1.0, 1.1, 0.99, 1.2});
  EXPECT_NEAR(m.total_return, 0.2, 1e-15);
  EXPECT_NEAR(m.max_drawdown, 0.99 / 1.1 - 1, 1e-15);
  EXPECT_NEAR(m.hit_rate, 2.0 / 3.0, 1e-15);
  EXPECT_EQ(m.n_days, 3u);
  EXPECT_THROW(compute_metrics({1.0}), std::invalid_argument);
  // A single return has no standard deviation: Sharpe falls back to zero.
  const Metrics one = compute_metrics({1.0, 1.01});
  EXPECT_TRUE(std::isnan(one.ann_vol));
  EXPECT_EQ(one.sharpe, 0.0);
}

TEST(BacktestSweep, EqualsOneRunPerParameterSet) {
  const Panel p = random_panel(300, 60, 10);
  std::vector<StrategyParams> grid;
  for (int lb : {1, 2, 3})
    for (double top : {0.1, 0.3}) {
      StrategyParams s;
      s.lookback_months = lb;
      s.vol_filter_months = 3;
      s.top_pct = top;
      s.min_universe_size = 10;
      grid.push_back(s);
    }
  StrategyParams impossible = grid.front();
  impossible.min_universe_size = 61;
  grid.push_back(impossible);

  const auto metrics = sweep(p, grid, 5.0);
  ASSERT_EQ(metrics.size(), grid.size());
  for (std::size_t i = 0; i + 1 < grid.size(); ++i) {
    const Metrics one = run_strategy(p, grid[i], 5.0).metrics;
    EXPECT_EQ(metrics[i].sharpe, one.sharpe);
    EXPECT_EQ(metrics[i].total_return, one.total_return);
    EXPECT_EQ(metrics[i].n_days, one.n_days);
  }
  EXPECT_EQ(metrics.back().n_days, 0u);
  EXPECT_TRUE(std::isnan(metrics.back().sharpe));
}

// ---- Ablation variants -----------------------------------------------------
// The speed-up ablation times other ways of computing the signals. They must
// pick exactly what the production path picks.

namespace {

std::vector<StrategyParams> variant_grid() {
  std::vector<StrategyParams> grid;
  for (int lb : {1, 3}) {
    StrategyParams s;
    s.lookback_months = lb;
    s.vol_filter_months = 4;
    s.top_pct = 0.2;
    s.min_universe_size = 10;
    grid.push_back(s);
  }
  grid.back().skip_months = 0;
  grid.back().vol_filter_pct = 0.0;
  return grid;
}

const Variant kVariants[] = {
    {WindowMethod::kPrefix, false},
    {WindowMethod::kPrefix, true},
    {WindowMethod::kDirect, false},
    {WindowMethod::kDirect, true},
};

}  // namespace

TEST(BacktestVariants, DirectWindowsEqualRunningSums) {
  Panel p = random_panel(260, 30, 21);
  p = with_close(p, 120, 4, kNaN);  // a gap inside some windows
  for (std::size_t d = 0; d < p.days(); d += 7)
    for (std::size_t a = 0; a < p.assets(); ++a) {
      const double s = momentum_signal(p, d, a, 2, 1), sd = momentum_signal_direct(p, d, a, 2, 1);
      const double v = filter_volatility(p, d, a, 3), vd = filter_volatility_direct(p, d, a, 3);
      ASSERT_EQ(std::isnan(s), std::isnan(sd)) << d << " " << a;
      ASSERT_EQ(std::isnan(v), std::isnan(vd)) << d << " " << a;
      if (!std::isnan(s)) EXPECT_NEAR(sd, s, 1e-11 * std::abs(s));
      if (!std::isnan(v)) EXPECT_NEAR(vd, v, 1e-11 * v);
    }
}

TEST(BacktestVariants, EveryVariantPicksWhatProductionPicks) {
  const Panel p = random_panel(320, 60, 22);
  for (const StrategyParams& params : variant_grid()) {
    const auto expected = build_positions(p, params);
    ASSERT_FALSE(expected.empty());
    for (const Variant& v : kVariants) {
      const auto got = build_positions(p, params, Window{}, v);
      ASSERT_EQ(got.size(), expected.size());
      for (std::size_t i = 0; i < got.size(); ++i) {
        EXPECT_EQ(got[i].day, expected[i].day);
        EXPECT_EQ(got[i].weight, expected[i].weight);
        EXPECT_EQ(got[i].assets, expected[i].assets);
      }
    }
  }
}

TEST(BacktestVariants, EveryDayReadsTheSameRows) {
  const Panel p = random_panel(200, 20, 23);
  const StrategyParams params = variant_grid().front();
  for (WindowMethod m : {WindowMethod::kPrefix, WindowMethod::kDirect}) {
    const SignalRows a = compute_signals(p, params, Window{}, Variant{m, false});
    const SignalRows b = compute_signals(p, params, Window{}, Variant{m, true});
    EXPECT_EQ(a.days, b.days);
    ASSERT_EQ(a.signal.size(), b.signal.size());
    for (std::size_t i = 0; i < a.signal.size(); ++i) {
      EXPECT_TRUE(a.signal[i] == b.signal[i] || (std::isnan(a.signal[i]) && std::isnan(b.signal[i])));
      EXPECT_TRUE(a.vol[i] == b.vol[i] || (std::isnan(a.vol[i]) && std::isnan(b.vol[i])));
    }
  }
}

TEST(BacktestVariants, TimedSweepEqualsTheSweep) {
  const Panel p = random_panel(300, 60, 24);
  const auto grid = variant_grid();
  const auto plain = sweep(p, grid, 5.0);
  for (const Variant& v : kVariants) {
    std::vector<StageTimes> times;
    const auto timed = sweep_timed(p, grid, 5.0, v, times);
    ASSERT_EQ(timed.size(), grid.size());
    ASSERT_EQ(times.size(), grid.size());
    for (std::size_t i = 0; i < grid.size(); ++i) {
      EXPECT_EQ(timed[i].sharpe, plain[i].sharpe);
      EXPECT_EQ(timed[i].n_days, plain[i].n_days);
      EXPECT_GE(times[i].signal_ns, 0.0);
      EXPECT_GE(times[i].portfolio_ns, 0.0);
      EXPECT_GE(times[i].nav_ns, 0.0);
    }
  }
}
