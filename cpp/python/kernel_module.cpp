// Python bindings for the backtest kernel (backtest._kernel).
//
// Conversions only: numpy arrays in, numpy arrays and dicts out. The pandas
// side (dates, tickers, DataFrames) lives in backtest/kernel.py.

#include <pybind11/numpy.h>
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <cstring>
#include <string>
#include <vector>

#include "alphaloop/backtest.hpp"

namespace py = pybind11;
using namespace alphaloop::backtest;

namespace {

using F64 = py::array_t<double, py::array::c_style | py::array::forcecast>;
using I32 = py::array_t<std::int32_t, py::array::c_style | py::array::forcecast>;

Panel make_panel(const F64& close, const I32& month) {
  if (close.ndim() != 2) throw py::value_error("close must be a 2-D array (days x assets)");
  if (month.ndim() != 1) throw py::value_error("month must be a 1-D array");
  const auto days = std::size_t(close.shape(0)), assets = std::size_t(close.shape(1));
  std::vector<double> c(close.data(), close.data() + days * assets);
  std::vector<std::int32_t> m(month.data(), month.data() + month.shape(0));
  return Panel(days, assets, std::move(c), std::move(m));
}

template <class T>
py::array_t<T> to_array(const std::vector<T>& v) {
  py::array_t<T> out(py::ssize_t(v.size()));
  if (!v.empty()) std::memcpy(out.mutable_data(), v.data(), v.size() * sizeof(T));
  return out;
}

Window make_window(std::size_t rebalance_first, std::size_t rebalance_last,
                   std::size_t backtest_first) {
  return Window{rebalance_first, rebalance_last, backtest_first};
}

py::dict metrics_dict(const Metrics& m);

Variant make_variant(const std::string& window_method, bool every_day) {
  Variant v;
  if (window_method == "prefix") v.window = WindowMethod::kPrefix;
  else if (window_method == "direct") v.window = WindowMethod::kDirect;
  else throw py::value_error("window_method must be 'prefix' or 'direct'");
  v.every_day = every_day;
  return v;
}

py::array_t<double> metrics_array(const std::vector<Metrics>& res) {
  py::array_t<double> out({py::ssize_t(res.size()), py::ssize_t(8)});
  auto o = out.mutable_unchecked<2>();
  for (std::size_t i = 0; i < res.size(); ++i) {
    const Metrics& x = res[i];
    const double row[8] = {x.total_return, x.cagr,         x.ann_return, x.ann_vol,
                           x.sharpe,       x.max_drawdown, x.hit_rate,   double(x.n_days)};
    for (int j = 0; j < 8; ++j) o(py::ssize_t(i), j) = row[j];
  }
  return out;
}

py::dict run_result_dict(const RunResult& r) {
  py::list positions;
  for (const Rebalance& reb : r.positions)
    positions.append(py::make_tuple(reb.day, reb.weight, to_array(reb.assets)));
  py::dict daily;
  daily["day"] = to_array(r.daily.day);
  daily["nav"] = to_array(r.daily.nav);
  daily["gross_return"] = to_array(r.daily.gross_return);
  daily["cost"] = to_array(r.daily.cost);
  daily["net_return"] = to_array(r.daily.net_return);
  daily["n_positions"] = to_array(r.daily.n_positions);
  py::dict out;
  out["positions"] = positions;
  out["daily"] = daily;
  out["metrics"] = metrics_dict(r.metrics);
  return out;
}

py::dict metrics_dict(const Metrics& m) {
  py::dict d;
  d["total_return"] = m.total_return;
  d["cagr"] = m.cagr;
  d["ann_return"] = m.ann_return;
  d["ann_vol"] = m.ann_vol;
  d["sharpe"] = m.sharpe;
  d["max_drawdown"] = m.max_drawdown;
  d["hit_rate"] = m.hit_rate;
  d["n_days"] = m.n_days;
  return d;
}

}  // namespace

PYBIND11_MODULE(_kernel, m) {
  m.doc() = "AlphaLoop backtest kernel (C++). See backtest/kernel.py for the pandas interface.";
  m.attr("NO_DAY") = py::int_(kNoDay);
  m.attr("METRICS") = py::make_tuple("total_return", "cagr", "ann_return", "ann_vol", "sharpe",
                                     "max_drawdown", "hit_rate", "n_days");

  py::class_<StrategyParams>(m, "StrategyParams")
      .def(py::init([](int lookback_months, int skip_months, int vol_filter_months, double top_pct,
                       double vol_filter_pct, double max_weight, int min_universe_size) {
             return StrategyParams{lookback_months, skip_months, vol_filter_months, top_pct,
                                   vol_filter_pct, max_weight, min_universe_size};
           }),
           py::arg("lookback_months") = 6, py::arg("skip_months") = 1,
           py::arg("vol_filter_months") = 12, py::arg("top_pct") = 0.20,
           py::arg("vol_filter_pct") = 0.20, py::arg("max_weight") = 0.02,
           py::arg("min_universe_size") = 50)
      .def_readwrite("lookback_months", &StrategyParams::lookback_months)
      .def_readwrite("skip_months", &StrategyParams::skip_months)
      .def_readwrite("vol_filter_months", &StrategyParams::vol_filter_months)
      .def_readwrite("top_pct", &StrategyParams::top_pct)
      .def_readwrite("vol_filter_pct", &StrategyParams::vol_filter_pct)
      .def_readwrite("max_weight", &StrategyParams::max_weight)
      .def_readwrite("min_universe_size", &StrategyParams::min_universe_size);

  py::class_<Panel>(m, "Panel")
      .def(py::init(&make_panel), py::arg("close"), py::arg("month"),
           "close: float64 days x assets (NaN = missing); month: int32 key per day")
      .def_property_readonly("days", &Panel::days)
      .def_property_readonly("assets", &Panel::assets)
      .def("momentum",
           [](const Panel& p, std::size_t day, int lookback_months, int skip_months) {
             if (day >= p.days()) throw py::index_error("day out of range");
             std::vector<double> out(p.assets());
             for (std::size_t a = 0; a < p.assets(); ++a)
               out[a] = momentum_signal(p, day, a, lookback_months, skip_months);
             return to_array(out);
           },
           py::arg("day"), py::arg("lookback_months"), py::arg("skip_months"))
      .def("filter_volatility",
           [](const Panel& p, std::size_t day, int months) {
             if (day >= p.days()) throw py::index_error("day out of range");
             std::vector<double> out(p.assets());
             for (std::size_t a = 0; a < p.assets(); ++a) out[a] = filter_volatility(p, day, a, months);
             return to_array(out);
           },
           py::arg("day"), py::arg("months"));

  m.def("quantile_linear", &quantile_linear, py::arg("values"), py::arg("q"));

  m.def(
      "run_strategy",
      [](const Panel& p, const StrategyParams& params, double cost_bps, std::size_t rebalance_first,
         std::size_t rebalance_last, std::size_t backtest_first) {
        RunResult r;
        {
          py::gil_scoped_release release;
          r = run_strategy(p, params, cost_bps,
                           make_window(rebalance_first, rebalance_last, backtest_first));
        }
        return run_result_dict(r);
      },
      py::arg("panel"), py::arg("params"), py::arg("cost_bps_per_side") = 5.0,
      py::arg("rebalance_first") = 0, py::arg("rebalance_last") = kNoDay,
      py::arg("backtest_first") = 0);

  m.def(
      "sweep",
      [](const Panel& p, const std::vector<StrategyParams>& grid, double cost_bps,
         std::size_t rebalance_first, std::size_t rebalance_last, std::size_t backtest_first) {
        std::vector<Metrics> res;
        {
          py::gil_scoped_release release;
          res = sweep(p, grid, cost_bps, make_window(rebalance_first, rebalance_last, backtest_first));
        }
        return metrics_array(res);
      },
      py::arg("panel"), py::arg("grid"), py::arg("cost_bps_per_side") = 5.0,
      py::arg("rebalance_first") = 0, py::arg("rebalance_last") = kNoDay,
      py::arg("backtest_first") = 0);

  // ---- Ablation variants (scripts/bench_ablation.py) ----------------------
  m.def(
      "run_variant",
      [](const Panel& p, const StrategyParams& params, double cost_bps,
         const std::string& window_method, bool every_day) {
        const Variant v = make_variant(window_method, every_day);
        RunResult r;
        {
          py::gil_scoped_release release;
          r.positions = build_positions(p, params, Window{}, v);
          r.daily = run_backtest(p, r.positions, cost_bps);
          r.metrics = compute_metrics(r.daily.nav);
        }
        return run_result_dict(r);
      },
      py::arg("panel"), py::arg("params"), py::arg("cost_bps_per_side") = 5.0,
      py::arg("window_method") = "prefix", py::arg("every_day") = false,
      "run_strategy over the whole panel with a variant's signal computation");

  m.def(
      "sweep_timed",
      [](const Panel& p, const std::vector<StrategyParams>& grid, double cost_bps,
         const std::string& window_method, bool every_day) {
        const Variant v = make_variant(window_method, every_day);
        std::vector<Metrics> res;
        std::vector<StageTimes> times;
        {
          py::gil_scoped_release release;
          res = sweep_timed(p, grid, cost_bps, v, times);
        }
        py::array_t<double> t({py::ssize_t(times.size()), py::ssize_t(3)});
        auto o = t.mutable_unchecked<2>();
        for (std::size_t i = 0; i < times.size(); ++i) {
          o(py::ssize_t(i), 0) = times[i].signal_ns;
          o(py::ssize_t(i), 1) = times[i].portfolio_ns;
          o(py::ssize_t(i), 2) = times[i].nav_ns;
        }
        return py::make_tuple(metrics_array(res), t);
      },
      py::arg("panel"), py::arg("grid"), py::arg("cost_bps_per_side") = 5.0,
      py::arg("window_method") = "prefix", py::arg("every_day") = false,
      "sweep over the whole panel with a variant; returns (metrics, stage ns per set: "
      "signal, portfolio, nav)");
}
