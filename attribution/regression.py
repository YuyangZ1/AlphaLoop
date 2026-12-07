"""
Ordinary least squares with Newey-West (HAC) standard errors.

Daily strategy returns are mildly autocorrelated and their volatility moves
over time, so plain OLS standard errors would overstate how sure we are about
alpha and the loadings. Newey-West corrects for both:

    cov = (X'X)^-1  S  (X'X)^-1 * n / (n - k)

    S = sum_t u_t^2 x_t x_t'
        + sum_{l=1..L} w_l sum_{t>l} u_t u_{t-l} (x_t x_{t-l}' + x_{t-l} x_t')
    w_l = 1 - l / (L + 1)                                (Bartlett weights)

with u the residuals, k the number of regressors including the intercept, and
L = floor(4 * (n / 100) ** (2 / 9)) lags unless given (the Newey-West 1994 rule
of thumb: 4 lags for about 110 daily observations). The n / (n - k) factor is
the usual small-sample correction; with lags = 0 the result is the
heteroskedasticity-robust HC1 covariance.

NumPy only: the project has no statsmodels dependency. The tests check the
result against hand-computed cases and against statsmodels when it is installed.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


def default_lags(n: int) -> int:
    return int(np.floor(4.0 * (n / 100.0) ** (2.0 / 9.0)))


@dataclass(frozen=True)
class OLSResult:
    params: pd.Series      # "alpha" first, then one coefficient per regressor
    se: pd.Series
    tvalues: pd.Series
    r2: float
    adj_r2: float
    n: int
    lags: int
    resid: pd.Series


def newey_west_cov(X: np.ndarray, resid: np.ndarray, lags: int) -> np.ndarray:
    """HAC covariance of OLS coefficients (with the n / (n - k) correction)."""
    n, k = X.shape
    if lags < 0:
        raise ValueError("lags must be >= 0")
    xu = X * resid[:, None]                  # row t: u_t x_t
    S = xu.T @ xu
    for lag in range(1, min(lags, n - 1) + 1):
        w = 1.0 - lag / (lags + 1.0)
        gamma = xu[lag:].T @ xu[:-lag]       # sum_t u_t u_{t-l} x_t x_{t-l}'
        S += w * (gamma + gamma.T)
    XtX_inv = np.linalg.inv(X.T @ X)
    return XtX_inv @ S @ XtX_inv * (n / (n - k))


def ols_newey_west(y: pd.Series, X: pd.DataFrame, lags: int | None = None) -> OLSResult:
    """Regress y on a constant and the columns of X.

    y and X must share the same index, with no missing values: rows are not
    dropped or aligned silently.
    """
    if not y.index.equals(X.index):
        raise ValueError("y and X must have the same index")
    if y.isna().any() or X.isna().any().any():
        raise ValueError("missing values in the regression inputs")
    n = len(y)
    names = ["alpha", *X.columns]
    k = len(names)
    if n <= k:
        raise ValueError(f"{n} observations for {k} coefficients")

    A = np.column_stack([np.ones(n), X.to_numpy(dtype=float)])
    b = y.to_numpy(dtype=float)
    if np.linalg.matrix_rank(A) < k:
        raise ValueError("regressors are collinear")
    beta, *_ = np.linalg.lstsq(A, b, rcond=None)
    u = b - A @ beta

    L = default_lags(n) if lags is None else lags
    cov = newey_west_cov(A, u, L)
    se = np.sqrt(np.diag(cov))

    ss_res = float(u @ u)
    ss_tot = float(((b - b.mean()) ** 2).sum())
    r2 = 1.0 - ss_res / ss_tot
    adj = 1.0 - (1.0 - r2) * (n - 1) / (n - k)
    return OLSResult(
        params=pd.Series(beta, index=names),
        se=pd.Series(se, index=names),
        tvalues=pd.Series(beta / se, index=names),
        r2=r2,
        adj_r2=adj,
        n=n,
        lags=L,
        resid=pd.Series(u, index=y.index),
    )
