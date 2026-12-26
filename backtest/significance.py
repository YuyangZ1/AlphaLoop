"""
How precise a Sharpe ratio is, and how much of it a parameter search explains.

All statistics work on daily returns and report annualised Sharpe ratios,
like backtest.engine.compute_metrics (mean over standard deviation, no
risk-free rate, 252 days a year).

  - Standard error with skewness and kurtosis (Mertens 2002; the form used
    by Bailey and López de Prado): returns with fat tails or a skew make a
    Sharpe ratio less precise than the normal formula says.
  - Probabilistic Sharpe ratio, PSR(SR*): the probability that the true
    Sharpe ratio exceeds SR*, given the observed one (Bailey and López de
    Prado 2012).
  - Deflated Sharpe ratio: the PSR against the Sharpe ratio the best of N
    trials would reach by luck alone, from the spread of the trials' Sharpe
    ratios (Bailey and López de Prado 2014).
  - Minimum track record length: the days of returns needed for PSR(SR*)
    to reach a confidence level.
  - A stationary bootstrap (Politis and Romano 1994) of the Sharpe ratio,
    as a check on the formulas that keeps the returns' autocorrelation.
"""

from __future__ import annotations

import math
from statistics import NormalDist

import numpy as np
import pandas as pd

from backtest.engine import TRADING_DAYS_PER_YEAR

_N = NormalDist()
EULER_GAMMA = 0.5772156649015329
ANNUAL = math.sqrt(TRADING_DAYS_PER_YEAR)


def _returns(returns) -> np.ndarray:
    r = np.asarray(pd.Series(returns).dropna(), dtype=float)
    if len(r) < 3:
        raise ValueError("need at least three returns")
    if r.std(ddof=1) <= 1e-12:
        raise ValueError("returns have no variance")
    return r


def moments(returns) -> dict:
    """Daily Sharpe ratio, skewness and kurtosis (not excess), and length."""
    r = _returns(returns)
    mu, sd = r.mean(), r.std(ddof=1)
    z = (r - mu) / r.std(ddof=0)
    return {"sr": float(mu / sd), "skew": float((z ** 3).mean()),
            "kurt": float((z ** 4).mean()), "n": len(r)}


def _variance_term(m: dict) -> float:
    """1 - skew·SR + (kurt - 1)/4 · SR², the non-normal Sharpe variance factor."""
    return max(1.0 - m["skew"] * m["sr"] + (m["kurt"] - 1.0) / 4.0 * m["sr"] ** 2, 1e-12)


def sharpe_se(returns) -> float:
    """Annualised standard error of the annualised Sharpe ratio."""
    m = moments(returns)
    return math.sqrt(_variance_term(m) / (m["n"] - 1)) * ANNUAL


def sharpe_interval(returns, level: float = 0.95) -> tuple[float, float, float]:
    """Annualised Sharpe ratio and its two-sided confidence interval."""
    m = moments(returns)
    sr = m["sr"] * ANNUAL
    half = _N.inv_cdf(0.5 + level / 2) * sharpe_se(returns)
    return sr, sr - half, sr + half


def psr(returns, benchmark_sr: float = 0.0) -> float:
    """P(true Sharpe > benchmark_sr); benchmark_sr is annualised."""
    m = moments(returns)
    sr_star = benchmark_sr / ANNUAL
    return float(_N.cdf((m["sr"] - sr_star) * math.sqrt(m["n"] - 1) / math.sqrt(_variance_term(m))))


def expected_max_sharpe(trial_sharpes, n_trials: int | None = None) -> float:
    """Annualised Sharpe ratio the best of N trials reaches by luck alone.

    trial_sharpes are the trials' annualised Sharpe ratios; their spread
    stands for the spread of Sharpe ratios under no skill.
    """
    s = np.asarray(trial_sharpes, dtype=float)
    n = len(s) if n_trials is None else n_trials
    if n < 2:
        raise ValueError("need at least two trials")
    sd = s.std(ddof=1)
    return float(sd * ((1 - EULER_GAMMA) * _N.inv_cdf(1 - 1 / n)
                       + EULER_GAMMA * _N.inv_cdf(1 - 1 / (n * math.e))))


def deflated_sharpe(returns, trial_sharpes, n_trials: int | None = None) -> dict:
    """PSR of the selected strategy against the best-of-N luck threshold."""
    threshold = expected_max_sharpe(trial_sharpes, n_trials)
    return {"threshold": threshold, "dsr": psr(returns, threshold),
            "n_trials": len(trial_sharpes) if n_trials is None else n_trials}


def min_track_record(returns, benchmark_sr: float = 0.0, level: float = 0.95) -> float:
    """Days of returns needed for PSR(benchmark_sr) to reach `level`.

    Infinite when the observed Sharpe ratio does not exceed the benchmark.
    """
    m = moments(returns)
    gap = m["sr"] - benchmark_sr / ANNUAL
    if gap <= 0:
        return math.inf
    return 1.0 + _variance_term(m) * (_N.inv_cdf(level) / gap) ** 2


def bootstrap_sharpe(returns, *, reps: int = 10_000, mean_block: float = 5.0,
                     level: float = 0.95, seed: int = 0) -> tuple[float, float]:
    """Stationary-bootstrap confidence interval of the annualised Sharpe ratio."""
    r = _returns(returns)
    n = len(r)
    rng = np.random.default_rng(seed)
    p = 1.0 / mean_block
    idx = np.empty((reps, n), dtype=np.int64)
    idx[:, 0] = rng.integers(0, n, reps)
    starts = rng.integers(0, n, (reps, n))
    jump = rng.random((reps, n)) < p
    for t in range(1, n):
        idx[:, t] = np.where(jump[:, t], starts[:, t], (idx[:, t - 1] + 1) % n)
    sample = r[idx]
    sd = sample.std(axis=1, ddof=1)
    sr = np.where(sd > 1e-12, sample.mean(axis=1) / np.where(sd > 1e-12, sd, 1.0), 0.0) * ANNUAL
    lo, hi = np.quantile(sr, [0.5 - level / 2, 0.5 + level / 2])
    return float(lo), float(hi)


def summary(returns, benchmark_sr: float = 0.0) -> dict:
    """The figures reported for one window."""
    sr, lo, hi = sharpe_interval(returns)
    blo, bhi = bootstrap_sharpe(returns)
    m = moments(returns)
    return {"days": m["n"], "sharpe": sr, "ci": [lo, hi], "bootstrap_ci": [blo, bhi],
            "psr": psr(returns, benchmark_sr), "min_track_record_days": min_track_record(returns, benchmark_sr),
            "skew": m["skew"], "kurt": m["kurt"]}
