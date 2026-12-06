#include "alphaloop/backtest.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>
#include <string>
#include <utility>

namespace alphaloop::backtest {

namespace {

constexpr double kNaN = std::numeric_limits<double>::quiet_NaN();

// Sample standard deviation (ddof = 1), two-pass. NaN for fewer than two
// values, and NaN if any value is NaN (it propagates through the sums).
double sample_std(const double* x, std::size_t n) {
  if (n < 2) return kNaN;
  double sum = 0.0;
  for (std::size_t i = 0; i < n; ++i) sum += x[i];
  if (std::isnan(sum)) return kNaN;
  const double mean = sum / double(n);
  double ss = 0.0;
  for (std::size_t i = 0; i < n; ++i) {
    const double d = x[i] - mean;
    ss += d * d;
  }
  return std::sqrt(ss / double(n - 1));
}

}  // namespace

Panel::Panel(std::size_t days, std::size_t assets, std::vector<double> close,
             std::vector<std::int32_t> month)
    : days_(days), assets_(assets), close_(std::move(close)) {
  if (close_.size() != days_ * assets_)
    throw std::invalid_argument("close must hold days * assets values");
  if (month.size() != days_) throw std::invalid_argument("month must hold one key per day");
  for (double c : close_)
    if (!std::isnan(c) && !(std::isfinite(c) && c > 0.0))
      throw std::invalid_argument("prices must be positive and finite, or NaN when missing");
  for (std::size_t d = 1; d < days_; ++d)
    if (month[d] < month[d - 1]) throw std::invalid_argument("month keys must not decrease");

  ret_.assign(close_.size(), kNaN);
  log_ret_.assign(close_.size(), kNaN);
  for (std::size_t a = 0; a < assets_; ++a) {
    for (std::size_t d = 1; d < days_; ++d) {
      const double prev = close_[(d - 1) * assets_ + a];
      const double cur = close_[d * assets_ + a];
      // NaN propagates, so a missing price on either day gives NaN.
      ret_[a * days_ + d] = cur / prev - 1.0;
      log_ret_[a * days_ + d] = std::log(cur) - std::log(prev);
    }
  }
  const std::size_t stride = days_ + 1;
  run_log_.assign(assets_ * stride, 0.0);
  run_ret_.assign(assets_ * stride, 0.0);
  run_ret_sq_.assign(assets_ * stride, 0.0);
  run_missing_.assign(assets_ * stride, 0);
  for (std::size_t a = 0; a < assets_; ++a) {
    const std::size_t base = a * stride;
    for (std::size_t d = 0; d < days_; ++d) {
      const double r = ret_[a * days_ + d], lr = log_ret_[a * days_ + d];
      const bool missing = std::isnan(r);
      run_log_[base + d + 1] = run_log_[base + d] + (missing ? 0.0 : lr);
      run_ret_[base + d + 1] = run_ret_[base + d] + (missing ? 0.0 : r);
      run_ret_sq_[base + d + 1] = run_ret_sq_[base + d] + (missing ? 0.0 : r * r);
      run_missing_[base + d + 1] = run_missing_[base + d] + (missing ? 1 : 0);
    }
  }

  month_end_.assign(days_, 0);
  for (std::size_t d = 0; d < days_; ++d)
    month_end_[d] = (d + 1 == days_ || month[d + 1] != month[d]) ? 1 : 0;
}

double quantile_linear(std::vector<double> values, double q) {
  const std::size_t n = values.size();
  if (n == 0) return kNaN;
  std::sort(values.begin(), values.end());
  const double qq = (q * 100.0) / 100.0;
  const double virt = double(n - 1) * qq;
  if (virt >= double(n - 1)) return values[n - 1];
  if (virt < 0.0) return values[0];
  const double prev = std::floor(virt);
  const std::size_t i = std::size_t(prev);
  const double gamma = virt - prev;
  const double a = values[i], b = values[i + 1];
  const double diff = b - a;
  // numpy's _lerp: interpolate from the nearer end.
  return gamma >= 0.5 ? b - diff * (1.0 - gamma) : a + diff * gamma;
}

Panel::WindowSums Panel::window_sums(std::size_t asset, std::size_t first,
                                     std::size_t last) const {
  const std::size_t base = asset * (days_ + 1);
  const std::size_t lo = base + first, hi = base + last + 1;
  return {run_missing_[hi] == run_missing_[lo], run_log_[hi] - run_log_[lo],
          run_ret_[hi] - run_ret_[lo], run_ret_sq_[hi] - run_ret_sq_[lo]};
}

namespace {

// Annualised sample volatility (ddof = 1) from a window's sums.
double annualised_vol(const Panel::WindowSums& w, std::size_t n) {
  const double var = (w.ret_sq - w.ret * w.ret / double(n)) / double(n - 1);
  return std::sqrt(std::max(var, 0.0)) * std::sqrt(double(kTradingDaysPerYear));
}

}  // namespace

double momentum_signal(const Panel& p, std::size_t day, std::size_t asset,
                       int lookback_months, int skip_months) {
  const std::size_t len = std::size_t(lookback_months) * kTradingDaysPerMonth;
  const std::size_t skip = std::size_t(skip_months) * kTradingDaysPerMonth;
  // The window is the `len` returns ending on day - skip; returns start on day 1.
  if (len < 2 || day < skip || day - skip < len) return kNaN;
  const std::size_t last = day - skip;
  const Panel::WindowSums w = p.window_sums(asset, last - len + 1, last);
  if (!w.complete) return kNaN;
  const double vol = annualised_vol(w, len);
  if (!(vol > 1e-6)) return kNaN;
  return (std::exp(w.log_ret) - 1.0) / vol;
}

double filter_volatility(const Panel& p, std::size_t day, std::size_t asset, int months) {
  const std::size_t len = std::size_t(months) * kTradingDaysPerMonth;
  if (len < 2 || day < len) return kNaN;
  const Panel::WindowSums w = p.window_sums(asset, day - len + 1, day);
  return w.complete ? annualised_vol(w, len) : kNaN;
}

std::vector<Rebalance> build_positions(const Panel& p, const StrategyParams& params,
                                       const Window& window) {
  if (params.lookback_months < 1 || params.skip_months < 0 || params.vol_filter_months < 1)
    throw std::invalid_argument("lookback and filter windows must be at least one month");
  std::vector<Rebalance> out;
  const std::size_t n_assets = p.assets();
  const std::size_t min_size = std::size_t(std::max(params.min_universe_size, 0));
  std::vector<double> signal(n_assets), vol(n_assets);
  std::vector<std::size_t> cross, survivors;
  std::vector<double> scratch;

  const std::size_t last = std::min(window.rebalance_last, p.days() ? p.days() - 1 : 0);
  for (std::size_t d = window.rebalance_first; d < p.days() && d <= last; ++d) {
    if (!p.month_end(d)) continue;

    // Names with both a signal and a filter volatility.
    cross.clear();
    for (std::size_t a = 0; a < n_assets; ++a) {
      signal[a] = momentum_signal(p, d, a, params.lookback_months, params.skip_months);
      if (std::isnan(signal[a])) continue;
      vol[a] = filter_volatility(p, d, a, params.vol_filter_months);
      if (std::isnan(vol[a])) continue;
      cross.push_back(a);
    }
    if (cross.size() < min_size) continue;

    // Low-volatility filter: drop names at or above the cutoff quantile.
    if (params.vol_filter_pct > 0) {
      scratch.clear();
      for (std::size_t a : cross) scratch.push_back(vol[a]);
      const double cutoff = quantile_linear(scratch, 1.0 - params.vol_filter_pct);
      survivors.clear();
      for (std::size_t a : cross)
        if (vol[a] < cutoff) survivors.push_back(a);
    } else {
      survivors = cross;
    }
    if (survivors.size() < min_size) continue;

    // Top names by signal, ties at the cutoff included.
    scratch.clear();
    for (std::size_t a : survivors) scratch.push_back(signal[a]);
    const double cutoff = quantile_linear(scratch, 1.0 - params.top_pct);
    Rebalance r{d, 0.0, {}};
    for (std::size_t a : survivors)
      if (signal[a] >= cutoff) r.assets.push_back(a);
    if (r.assets.empty()) continue;
    r.weight = std::min(1.0 / double(r.assets.size()), params.max_weight);
    out.push_back(std::move(r));
  }
  return out;
}

DailyResult run_backtest(const Panel& p, const std::vector<Rebalance>& positions,
                         double cost_bps_per_side, const Window& window) {
  if (positions.empty()) throw std::invalid_argument("positions are empty");
  const double cost_rate = cost_bps_per_side / 10000.0;

  // Rebalances inside the panel slice, in day order; one per day.
  std::vector<const Rebalance*> rebal;
  for (const Rebalance& r : positions)
    if (r.day >= window.backtest_first && r.day < p.days()) rebal.push_back(&r);
  if (rebal.empty())
    throw std::invalid_argument("no rebalance day falls inside the price panel");
  std::sort(rebal.begin(), rebal.end(),
            [](const Rebalance* a, const Rebalance* b) { return a->day < b->day; });
  for (std::size_t i = 1; i < rebal.size(); ++i)
    if (rebal[i]->day == rebal[i - 1]->day)
      throw std::invalid_argument("two rebalances on day " + std::to_string(rebal[i]->day));

  const std::size_t n_assets = p.assets();
  std::vector<double> w(n_assets, 0.0), target(n_assets, 0.0);
  std::vector<std::size_t> held;  // assets with a non-zero weight, ascending
  std::vector<std::uint8_t> in_union(n_assets, 0);
  std::vector<std::size_t> both;

  DailyResult out;
  const std::size_t start = rebal.front()->day;
  const std::size_t n = p.days() - start;
  out.day.reserve(n);
  out.nav.reserve(n);
  out.gross_return.reserve(n);
  out.cost.reserve(n);
  out.net_return.reserve(n);
  out.n_positions.reserve(n);

  double nav = 1.0;
  std::size_t next = 0;
  for (std::size_t d = start; d < p.days(); ++d) {
    // 1. Mark to market and let the weights drift. A missing return counts
    //    as zero.
    auto r_of = [&](std::size_t a) {
      const double r = p.ret(d, a);
      return std::isnan(r) ? 0.0 : r;
    };
    double gross = 0.0;
    for (std::size_t a : held) gross += w[a] * r_of(a);
    const double nav_drift = nav * (1.0 + gross);
    if (1.0 + gross > 1e-12)
      for (std::size_t a : held) w[a] = w[a] * (1.0 + r_of(a)) / (1.0 + gross);

    // 2. Rebalance to the target at today's close, paying for turnover.
    double cost = 0.0;
    if (next < rebal.size() && rebal[next]->day == d) {
      const Rebalance& r = *rebal[next++];
      both.clear();
      for (std::size_t a : held) { in_union[a] = 1; both.push_back(a); }
      for (std::size_t a : r.assets) {
        target[a] = r.weight;
        if (!in_union[a]) { in_union[a] = 1; both.push_back(a); }
      }
      std::sort(both.begin(), both.end());
      double turnover = 0.0;
      for (std::size_t a : both) turnover += std::abs(target[a] - w[a]);
      cost = turnover * cost_rate;
      nav = nav_drift * (1.0 - cost);
      for (std::size_t a : both) { w[a] = target[a]; target[a] = 0.0; in_union[a] = 0; }
      held.clear();
      for (std::size_t a : both)
        if (w[a] != 0.0) held.push_back(a);
    } else {
      nav = nav_drift;
    }

    int n_pos = 0;
    for (std::size_t a : held) n_pos += w[a] > 1e-9 ? 1 : 0;
    out.day.push_back(d);
    out.nav.push_back(nav);
    out.gross_return.push_back(gross);
    out.cost.push_back(cost);
    out.net_return.push_back(gross - cost);
    out.n_positions.push_back(n_pos);
  }
  return out;
}

Metrics compute_metrics(const std::vector<double>& nav) {
  if (nav.size() < 2) throw std::invalid_argument("NAV series too short to compute metrics");
  const std::size_t n = nav.size() - 1;
  std::vector<double> r(n);
  for (std::size_t i = 0; i < n; ++i) r[i] = nav[i + 1] / nav[i] - 1.0;

  Metrics m{};
  m.n_days = n;
  const double n_years = double(n) / kTradingDaysPerYear;
  const double growth = nav.back() / nav.front();
  m.total_return = growth - 1.0;
  m.cagr = n_years > 0 ? std::pow(growth, 1.0 / n_years) - 1.0 : 0.0;
  double sum = 0.0;
  int up = 0;
  for (double x : r) { sum += x; up += x > 0 ? 1 : 0; }
  m.ann_return = sum / double(n) * kTradingDaysPerYear;
  m.ann_vol = sample_std(r.data(), n) * std::sqrt(double(kTradingDaysPerYear));
  m.sharpe = m.ann_vol > 1e-12 ? m.ann_return / m.ann_vol : 0.0;
  double peak = nav.front(), dd = 0.0;
  for (double v : nav) {
    peak = std::max(peak, v);
    dd = std::min(dd, v / peak - 1.0);
  }
  m.max_drawdown = dd;
  m.hit_rate = double(up) / double(n);
  return m;
}

RunResult run_strategy(const Panel& p, const StrategyParams& params,
                       double cost_bps_per_side, const Window& window) {
  RunResult out;
  out.positions = build_positions(p, params, window);
  out.daily = run_backtest(p, out.positions, cost_bps_per_side, window);
  out.metrics = compute_metrics(out.daily.nav);
  return out;
}

std::vector<Metrics> sweep(const Panel& p, const std::vector<StrategyParams>& grid,
                           double cost_bps_per_side, const Window& window) {
  std::vector<Metrics> out;
  out.reserve(grid.size());
  const Metrics none{kNaN, kNaN, kNaN, kNaN, kNaN, kNaN, kNaN, 0};
  for (const StrategyParams& params : grid) {
    const auto positions = build_positions(p, params, window);
    bool any = false;
    for (const Rebalance& r : positions) any = any || r.day >= window.backtest_first;
    if (!any) { out.push_back(none); continue; }
    const auto daily = run_backtest(p, positions, cost_bps_per_side, window);
    out.push_back(daily.nav.size() < 2 ? none : compute_metrics(daily.nav));
  }
  return out;
}

}  // namespace alphaloop::backtest
