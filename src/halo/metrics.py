"""Performance and statistical-edge metrics.

The Sharpe/P(SR)/DSR formulas follow Bailey & Lopez de Prado (2012, 2014)
as used by the quant-trading-math repo. A statistical pass is not proof:
it cannot detect look-ahead bias, bad fills, or regime change.
"""

from __future__ import annotations

import math
from statistics import NormalDist

import numpy as np
import pandas as pd

EULER_GAMMA = 0.5772156649015329
REAL_PROB = 0.975
PROMISING_PROB = 0.80
MIN_OBS = 60


def _safe(value: float | int | None) -> float | None:
    if value is None:
        return None
    value = float(value)
    if not math.isfinite(value):
        return None
    return value


def _normal_cdf(z: float) -> float:
    return NormalDist().cdf(z)


def _normal_ppf(p: float) -> float:
    return NormalDist().inv_cdf(p)


def expected_max_sharpe(n_trials: int, sr_std: float) -> float:
    """Expected maximum per-period Sharpe of N worthless trials."""

    if n_trials < 1:
        raise ValueError("n_trials must be at least 1")
    if sr_std < 0:
        raise ValueError("sr_std cannot be negative")
    if n_trials == 1:
        return 0.0
    a = _normal_ppf(1.0 - 1.0 / n_trials)
    b = _normal_ppf(1.0 - 1.0 / (n_trials * math.e))
    return sr_std * ((1.0 - EULER_GAMMA) * a + EULER_GAMMA * b)


def probabilistic_sharpe_ratio(
    sr: float,
    sr_benchmark: float,
    n_obs: int,
    skew: float = 0.0,
    kurtosis: float = 3.0,
) -> float:
    """Probability the true per-period Sharpe exceeds ``sr_benchmark``."""

    if n_obs < 2:
        raise ValueError("n_obs must be at least 2")
    variance = 1.0 - skew * sr + (kurtosis - 1.0) / 4.0 * sr**2
    if variance <= 0:
        raise ValueError("invalid skew/kurtosis for this Sharpe")
    z = (sr - sr_benchmark) * math.sqrt(n_obs - 1) / math.sqrt(variance)
    return _normal_cdf(z)


def min_track_record_length(
    sr: float,
    sr_benchmark: float,
    skew: float = 0.0,
    kurtosis: float = 3.0,
    confidence: float = 0.95,
) -> float | None:
    """Observations needed for PSR to reach ``confidence`` (per-period SR)."""

    if sr <= sr_benchmark:
        return None
    variance = 1.0 - skew * sr + (kurtosis - 1.0) / 4.0 * sr**2
    if variance <= 0:
        return None
    z = _normal_ppf(confidence)
    return 1.0 + variance * (z / (sr - sr_benchmark)) ** 2


def _drawdown_stats(returns: np.ndarray, initial_equity: float) -> tuple[float, int]:
    equity = initial_equity * np.cumprod(1.0 + returns)
    if equity.size == 0:
        return 0.0, 0
    peaks = np.maximum.accumulate(np.concatenate([[initial_equity], equity]))[1:]
    drawdowns = equity / peaks - 1.0
    max_drawdown = float(drawdowns.min())
    longest = 0
    run = 0
    for value, peak in zip(equity, peaks):
        run = run + 1 if value < peak else 0
        longest = max(longest, run)
    return max_drawdown, longest


def compute_metrics(
    returns: pd.Series | np.ndarray | list[float],
    *,
    trades: pd.DataFrame | None = None,
    initial_equity: float = 1.0,
    periods_per_year: float = 365.0,
    risk_free: float = 0.0,
    n_trials: int = 1,
    trials_sharpe_std: float | None = None,
    confidence: float = 0.95,
    turnover: pd.Series | np.ndarray | None = None,
    exposure: pd.Series | np.ndarray | None = None,
) -> dict:
    """Compute return, risk, trade, and statistical-edge metrics."""

    rets = pd.Series(returns, dtype=float).dropna()
    n_obs = int(rets.size)
    if n_obs < 2:
        raise ValueError("need at least two return observations")
    if not np.isfinite(rets.to_numpy()).all():
        raise ValueError("returns contain NaN or inf")
    if (rets <= -1.0).any():
        raise ValueError("a return of -100% or worse breaks the equity curve")
    if initial_equity <= 0:
        raise ValueError("initial_equity must be positive")

    ppy = float(periods_per_year)
    years = n_obs / ppy
    r = rets.to_numpy(dtype=float)
    rf_period = risk_free / ppy
    excess = r - rf_period

    total_return = float(np.prod(1.0 + r) - 1.0)
    final_equity = initial_equity * (1.0 + total_return)
    cagr = (
        (final_equity / initial_equity) ** (1.0 / years) - 1.0
        if years > 0 and final_equity > 0
        else None
    )
    mean_period = float(excess.mean())
    std_period = float(r.std(ddof=1)) if n_obs > 1 else 0.0
    has_variance = bool(np.ptp(r) > 1e-15 and std_period > 1e-15)
    volatility = std_period * math.sqrt(ppy) if has_variance else 0.0
    sharpe = (
        mean_period / std_period * math.sqrt(ppy)
        if has_variance
        else None
    )

    downside = r[r < 0]
    downside_dev = float(np.sqrt(np.mean(np.square(downside)))) if downside.size else 0.0
    sortino = (
        float(r.mean()) * ppy / (downside_dev * math.sqrt(ppy))
        if downside_dev > 0
        else None
    )

    max_drawdown, longest_underwater = _drawdown_stats(r, float(initial_equity))
    calmar = (
        float(cagr) / abs(max_drawdown)
        if cagr is not None and max_drawdown < 0
        else None
    )

    skew = float(rets.skew()) if n_obs > 2 and np.isfinite(rets.skew()) else 0.0
    kurtosis = (
        float(rets.kurt() + 3.0)
        if n_obs > 3 and np.isfinite(rets.kurt())
        else 3.0
    )

    sr_period = mean_period / std_period if has_variance else 0.0
    psr: float | None = None
    min_trl: float | None = None
    min_trl_met = False
    if has_variance:
        try:
            psr = probabilistic_sharpe_ratio(sr_period, 0.0, n_obs, skew, kurtosis)
        except ValueError:
            psr = probabilistic_sharpe_ratio(sr_period, 0.0, n_obs)
        try:
            min_trl = min_track_record_length(
                sr_period, 0.0, skew, kurtosis, confidence
            )
        except ValueError:
            min_trl = None
        min_trl_met = bool(min_trl is not None and n_obs >= min_trl)

    sharpe_t = sr_period * math.sqrt(n_obs) if has_variance else None
    sharpe_p = (
        2.0 * (1.0 - _normal_cdf(abs(sharpe_t)))
        if sharpe_t is not None
        else None
    )

    dsr: float | None = None
    sr0_annual = 0.0
    if n_trials > 1 and has_variance:
        sd_period = (
            trials_sharpe_std / math.sqrt(ppy)
            if trials_sharpe_std is not None
            else 1.0 / math.sqrt(n_obs - 1)
        )
        sr0_period = expected_max_sharpe(n_trials, sd_period)
        sr0_annual = sr0_period * math.sqrt(ppy)
        try:
            dsr = probabilistic_sharpe_ratio(
                sr_period, sr0_period, n_obs, skew, kurtosis
            )
        except ValueError:
            dsr = probabilistic_sharpe_ratio(sr_period, sr0_period, n_obs)
        deflated_prob = dsr
    else:
        deflated_prob = psr

    if sharpe is not None and sharpe > 0 and psr is not None and deflated_prob is not None:
        if (
            psr >= REAL_PROB
            and deflated_prob >= REAL_PROB
            and n_obs >= MIN_OBS
            and min_trl_met
        ):
            verdict = "edge looks real"
        elif deflated_prob >= PROMISING_PROB:
            verdict = "promising but unproven"
        else:
            verdict = "no evidence of edge"
    else:
        verdict = "no evidence of edge"

    trade_stats: dict = {
        "trade_count": 0,
        "win_rate": None,
        "profit_factor": None,
        "avg_trade_return": None,
        "best_trade": None,
        "worst_trade": None,
        "avg_holding_days": None,
        "total_fees": None,
    }
    if trades is not None and len(trades) > 0:
        pnls = pd.to_numeric(trades["pnl"], errors="coerce").dropna()
        trade_returns = pd.to_numeric(trades["return_pct"], errors="coerce").dropna()
        if len(pnls) > 0:
            wins = pnls[pnls > 0]
            losses = pnls[pnls < 0]
            gross_profit = float(wins.sum())
            gross_loss = float(-losses.sum())
            profit_factor = (
                gross_profit / gross_loss
                if gross_loss > 0
                else None
            )
            trade_stats = {
                "trade_count": int(len(pnls)),
                "win_rate": float((pnls > 0).mean()),
                "profit_factor": profit_factor,
                "avg_trade_return": (
                    float(trade_returns.mean()) if len(trade_returns) else None
                ),
                "best_trade": (
                    float(trade_returns.max()) if len(trade_returns) else None
                ),
                "worst_trade": (
                    float(trade_returns.min()) if len(trade_returns) else None
                ),
                "avg_holding_days": (
                    float(pd.to_numeric(trades["holding_days"], errors="coerce").mean())
                    if "holding_days" in trades.columns
                    else None
                ),
                "total_fees": float(pd.to_numeric(trades["fees"], errors="coerce").sum()),
            }

    turnover_series = (
        pd.Series(turnover, dtype=float).dropna() if turnover is not None else None
    )
    exposure_series = (
        pd.Series(exposure, dtype=float).dropna() if exposure is not None else None
    )
    annual_turnover = (
        float(turnover_series.sum() / years)
        if turnover_series is not None and years > 0
        else None
    )
    avg_exposure = (
        float(exposure_series.mean()) if exposure_series is not None and len(exposure_series) else None
    )
    exposure_time = (
        float((exposure_series > 0).mean())
        if exposure_series is not None and len(exposure_series)
        else None
    )

    return {
        "n_obs": n_obs,
        "years": float(years),
        "total_return": total_return,
        "final_equity": float(final_equity),
        "cagr": _safe(cagr),
        "volatility": _safe(volatility),
        "sharpe": _safe(sharpe),
        "sortino": _safe(sortino),
        "max_drawdown": _safe(max_drawdown),
        "longest_underwater_periods": int(longest_underwater),
        "calmar": _safe(calmar),
        "skew": _safe(skew),
        "kurtosis": _safe(kurtosis),
        "sharpe_t": _safe(sharpe_t),
        "sharpe_p": _safe(sharpe_p),
        "psr": _safe(psr),
        "dsr": _safe(dsr),
        "deflated_prob": _safe(deflated_prob),
        "sr0_annual": _safe(sr0_annual),
        "min_track_record_obs": _safe(min_trl),
        "min_track_record_met": min_trl_met,
        "verdict": verdict,
        "annual_turnover": _safe(annual_turnover),
        "avg_exposure": _safe(avg_exposure),
        "exposure_time": _safe(exposure_time),
        **trade_stats,
    }
