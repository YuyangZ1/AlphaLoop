#pragma once

// Backtest kernel: the research pipeline in C++.
//
// Computes the same thing as the Python reference, step for step:
//   strategy/signal.py     risk-adjusted momentum and the volatility filter
//   strategy/portfolio.py  monthly rebalance dates and equal-weight picks
//   backtest/engine.py     daily NAV with drifting weights and turnover cost
//
// The reference is the specification. Where pandas has a convention (a
// rolling window needs every value present, quantiles interpolate linearly
// in numpy's exact arithmetic), the kernel follows it, and the Python tests
// check the two against each other on every result: rebalance dates, picks,
// weights, and each day's NAV, return, cost and position count.
//
// Signals are computed only on rebalance days. The reference builds full
// rolling matrices for every day, then reads about one row a month.

#include <cstddef>
#include <cstdint>
#include <limits>
#include <vector>

namespace alphaloop::backtest {

constexpr int kTradingDaysPerMonth = 21;
constexpr int kTradingDaysPerYear = 252;
constexpr std::size_t kNoDay = std::numeric_limits<std::size_t>::max();

// Defaults are those of strategy.portfolio.build_positions.
struct StrategyParams {
  int lookback_months = 6;
  int skip_months = 1;
  int vol_filter_months = 12;
  double top_pct = 0.20;
  double vol_filter_pct = 0.20;
  double max_weight = 0.02;
  int min_universe_size = 50;
};

// Daily close prices for a fixed set of assets.
class Panel {
 public:
  // `close` is days x assets, row-major; NaN marks a missing price. Prices
  // must otherwise be finite and positive. `month` holds one key per day
  // (year * 12 + month, for example) and must not decrease. Throws
  // std::invalid_argument on bad input.
  Panel(std::size_t days, std::size_t assets, std::vector<double> close,
        std::vector<std::int32_t> month);

  std::size_t days() const { return days_; }
  std::size_t assets() const { return assets_; }
  double close(std::size_t day, std::size_t asset) const { return close_[day * assets_ + asset]; }

  // Simple and log return into `day`; NaN on day 0 or when either price is
  // missing (pandas pct_change(fill_method=None) and log(close).diff()).
  double ret(std::size_t day, std::size_t asset) const { return ret_[asset * days_ + day]; }
  double log_ret(std::size_t day, std::size_t asset) const { return log_ret_[asset * days_ + day]; }

  // One asset's returns, day 0 first. Stored asset by asset, so a rolling
  // window is a contiguous run of memory.
  const double* ret_series(std::size_t asset) const { return ret_.data() + asset * days_; }
  const double* log_ret_series(std::size_t asset) const { return log_ret_.data() + asset * days_; }

  // True on the last day of each month present in the panel.
  bool month_end(std::size_t day) const { return month_end_[day] != 0; }

  // Sums over the returns into days first..last (inclusive), from running
  // sums built once per panel, so a window costs the same at any length.
  // `complete` is false if any return in the window is missing; the sums are
  // then meaningless.
  struct WindowSums {
    bool complete;
    double log_ret, ret, ret_sq;
  };
  WindowSums window_sums(std::size_t asset, std::size_t first, std::size_t last) const;

 private:
  std::size_t days_, assets_;
  std::vector<double> close_, ret_, log_ret_;
  // (days + 1) x assets, day-major: row d sums each asset's returns into days
  // 0..d-1 (missing returns count as zero, and are counted in run_missing_).
  // Day-major because a rebalance day reads one row across all assets.
  std::vector<double> run_log_, run_ret_, run_ret_sq_;
  std::vector<std::uint32_t> run_missing_;
  std::vector<std::uint8_t> month_end_;
};

// pandas Series.quantile(q) with linear interpolation, reproducing numpy's
// arithmetic (pandas passes q * 100 to np.percentile, which divides by 100).
// NaN for an empty input.
double quantile_linear(std::vector<double> values, double q);

// Risk-adjusted momentum on `day`: return over the lookback window, which
// ends `skip_months` before `day`, divided by its annualised volatility.
// NaN while the window is incomplete or the volatility is below 1e-6.
double momentum_signal(const Panel& p, std::size_t day, std::size_t asset,
                       int lookback_months, int skip_months);

// Annualised volatility of daily returns over the window ending on `day`.
double filter_volatility(const Panel& p, std::size_t day, std::size_t asset, int months);

// One target portfolio: equal weight on each asset (ascending column order).
struct Rebalance {
  std::size_t day;
  double weight;
  std::vector<std::size_t> assets;
};

// Rebalance days considered by build_positions and the backtest.
struct Window {
  std::size_t rebalance_first = 0;      // first day a rebalance may fall on
  std::size_t rebalance_last = kNoDay;  // last such day (inclusive)
  std::size_t backtest_first = 0;       // the backtest sees the panel from here on
};

std::vector<Rebalance> build_positions(const Panel& p, const StrategyParams& params,
                                       const Window& window = {});

// ---- Variants, for the speed-up ablation (docs/cpp/BENCHMARKS.md) ----------
//
// The production path computes each window from running sums, and only on
// rebalance days. The ablation measures what each of those choices is worth
// by switching them off one at a time. Every variant must produce the same
// picks as the production path; only the time differs.

enum class WindowMethod {
  kPrefix,  // a window is a difference of running sums: O(1) per window
  kDirect,  // a window is summed from its returns, two-pass: O(window length)
};

struct Variant {
  WindowMethod window = WindowMethod::kPrefix;
  // Compute the signal and the filter volatility for every day and asset, as
  // the pandas reference's rolling matrices do, then read the rebalance days.
  bool every_day = false;
};

// The same quantities as momentum_signal and filter_volatility, each window
// summed directly from its returns (sample standard deviation, two-pass).
double momentum_signal_direct(const Panel& p, std::size_t day, std::size_t asset,
                              int lookback_months, int skip_months);
double filter_volatility_direct(const Panel& p, std::size_t day, std::size_t asset, int months);

// Signal and filter volatility on each candidate rebalance day (month-ends in
// the window), row-major: row r holds all assets for days[r].
struct SignalRows {
  std::vector<std::size_t> days;
  std::vector<double> signal, vol;
};
SignalRows compute_signals(const Panel& p, const StrategyParams& params, const Window& window,
                           const Variant& variant);

// The portfolio rules of build_positions applied to precomputed signals.
std::vector<Rebalance> select_positions(const SignalRows& rows, std::size_t assets,
                                        const StrategyParams& params);

std::vector<Rebalance> build_positions(const Panel& p, const StrategyParams& params,
                                       const Window& window, const Variant& variant);

struct DailyResult {
  std::vector<std::size_t> day;
  std::vector<double> nav, gross_return, cost, net_return;
  std::vector<int> n_positions;
};

// Starts on the first rebalance at or after window.backtest_first and runs to
// the end of the panel. The reference is given the panel sliced from
// backtest_first, so its first return is zero; nothing is held before the
// first rebalance, so that return never counts here either. Throws
// std::invalid_argument when no rebalance falls in range.
DailyResult run_backtest(const Panel& p, const std::vector<Rebalance>& positions,
                         double cost_bps_per_side, const Window& window = {});

struct Metrics {
  double total_return, cagr, ann_return, ann_vol, sharpe, max_drawdown, hit_rate;
  std::size_t n_days;
};

// backtest.engine.compute_metrics. Throws std::invalid_argument for fewer
// than two NAV values.
Metrics compute_metrics(const std::vector<double>& nav);

struct RunResult {
  std::vector<Rebalance> positions;
  DailyResult daily;
  Metrics metrics;
};

// Signal, portfolio, backtest and metrics for one parameter set.
RunResult run_strategy(const Panel& p, const StrategyParams& params,
                       double cost_bps_per_side, const Window& window = {});

// Metrics for each parameter set. A set whose backtest would be empty or a
// single day (no rebalance in the window, or only on the last day) gets
// n_days = 0 and NaN metrics instead of an exception.
std::vector<Metrics> sweep(const Panel& p, const std::vector<StrategyParams>& grid,
                           double cost_bps_per_side, const Window& window = {});

// Time spent in each stage of one parameter set, in nanoseconds.
struct StageTimes {
  double signal_ns = 0, portfolio_ns = 0, nav_ns = 0;
};

// sweep() with a variant, timing each stage of each set (steady_clock).
// `times` receives one entry per set.
std::vector<Metrics> sweep_timed(const Panel& p, const std::vector<StrategyParams>& grid,
                                 double cost_bps_per_side, const Variant& variant,
                                 std::vector<StageTimes>& times, const Window& window = {});

}  // namespace alphaloop::backtest
