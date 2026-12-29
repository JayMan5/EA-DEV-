"""Out-of-sample splits, cost stress, and Phase 1 go/no-go gates."""

from __future__ import annotations

from dataclasses import replace

import pandas as pd

from .backtest import BacktestResult, run_backtest
from .config import BacktestConfig, StrategyConfig
from .metrics import compute_metrics
from .strategy import trend_signal


def split_index(n_rows: int, holdout_fraction: float = 0.30) -> int:
    if n_rows < 3:
        raise ValueError("need at least three rows to split")
    split = int(n_rows * (1.0 - holdout_fraction))
    split = max(1, min(split, n_rows - 1))
    return split


def evaluate_segments(
    result: BacktestResult,
    *,
    holdout_fraction: float = 0.30,
    periods_per_year: float = 365.0,
    n_trials: int = 1,
    skip_first_return: bool = True,
) -> dict:
    """Return full, train, and holdout metrics for one backtest.

    The final ``holdout_fraction`` of bars is never used for fitting or
    parameter selection. Because the baseline is pre-specified, no fitting is
    done at all; the split is still reported as an out-of-sample check.
    """

    ec = result.equity_curve.reset_index(drop=True)
    trades = result.trades.reset_index(drop=True)
    n_rows = len(ec)
    split = split_index(n_rows, holdout_fraction)
    split_date = ec["date"].iloc[split]

    full_initial = float(result.config.initial_cash)
    # For the trading strategy the first daily_return is zero by construction
    # and is excluded. The buy-and-hold benchmark earns a return on bar one.
    first_return = 1 if skip_first_return else 0
    full = compute_metrics(
        ec["daily_return"].iloc[first_return:],
        trades=trades,
        initial_equity=full_initial,
        periods_per_year=periods_per_year,
        n_trials=n_trials,
        turnover=ec["turnover"].iloc[first_return:],
        exposure=ec["exposure"].iloc[first_return:],
    )
    full["start"] = ec["date"].iloc[0].strftime("%Y-%m-%d")
    full["end"] = ec["date"].iloc[-1].strftime("%Y-%m-%d")

    train_trades = trades[trades["exit_date"] < split_date].reset_index(drop=True)
    train_returns = ec["daily_return"].iloc[first_return:split]
    train = compute_metrics(
        train_returns,
        trades=train_trades,
        initial_equity=full_initial,
        periods_per_year=periods_per_year,
        n_trials=n_trials,
        turnover=ec["turnover"].iloc[first_return:split],
        exposure=ec["exposure"].iloc[first_return:split],
    )
    train["start"] = ec["date"].iloc[0].strftime("%Y-%m-%d")
    train["end"] = ec["date"].iloc[split - 1].strftime("%Y-%m-%d")

    holdout_initial = float(ec["equity"].iloc[split - 1])
    holdout_trades = trades[trades["exit_date"] >= split_date].reset_index(drop=True)
    holdout = compute_metrics(
        ec["daily_return"].iloc[split:],
        trades=holdout_trades,
        initial_equity=holdout_initial,
        periods_per_year=periods_per_year,
        n_trials=n_trials,
        turnover=ec["turnover"].iloc[split:],
        exposure=ec["exposure"].iloc[split:],
    )
    holdout["start"] = ec["date"].iloc[split].strftime("%Y-%m-%d")
    holdout["end"] = ec["date"].iloc[-1].strftime("%Y-%m-%d")

    return {
        "split_index": split,
        "split_date": split_date,
        "holdout_fraction": holdout_fraction,
        "full": full,
        "train": train,
        "holdout": holdout,
    }


def run_cost_stress(
    candles: pd.DataFrame,
    strategy_config: StrategyConfig,
    base_config: BacktestConfig,
    *,
    fee_rate: float = 0.0015,
    slippage_rate: float = 0.0010,
    holdout_fraction: float = 0.30,
    periods_per_year: float = 365.0,
    n_trials: int = 1,
) -> dict:
    """Re-run the same strategy with higher fees and slippage."""

    stressed_config = replace(
        base_config,
        fee_rate=fee_rate,
        slippage_rate=slippage_rate,
    )
    signal_frame = trend_signal(candles, strategy_config)
    result = run_backtest(candles, signal_frame["signal"], stressed_config)
    segments = evaluate_segments(
        result,
        holdout_fraction=holdout_fraction,
        periods_per_year=periods_per_year,
        n_trials=n_trials,
    )
    return {
        "config": stressed_config.to_dict(),
        "segments": segments,
    }


def run_train_sensitivity(
    candles: pd.DataFrame,
    base_config: BacktestConfig,
    *,
    ma_windows: tuple[int, ...] = (20, 50, 100, 200),
    holdout_fraction: float = 0.30,
    periods_per_year: float = 365.0,
    n_trials: int = 1,
) -> list[dict]:
    """Diagnostic moving-average sensitivity on the TRAIN segment only.

    The 50-day baseline is pre-specified. These variants are not used to pick
    the baseline and the holdout segment is intentionally not inspected here.
    """

    rows = []
    for window in ma_windows:
        strategy_config = StrategyConfig(ma_window=window)
        signal_frame = trend_signal(candles, strategy_config)
        result = run_backtest(candles, signal_frame["signal"], base_config)
        segments = evaluate_segments(
            result,
            holdout_fraction=holdout_fraction,
            periods_per_year=periods_per_year,
            n_trials=n_trials,
        )
        train = segments["train"]
        rows.append(
            {
                "ma_window": window,
                "total_return": train["total_return"],
                "cagr": train["cagr"],
                "sharpe": train["sharpe"],
                "max_drawdown": train["max_drawdown"],
                "psr": train["psr"],
                "deflated_prob": train["deflated_prob"],
                "trade_count": train["trade_count"],
                "win_rate": train["win_rate"],
                "avg_exposure": train["avg_exposure"],
            }
        )
    return rows


def evaluate_gates(
    segments: dict,
    cost_stress: dict,
    *,
    n_trials: int = 1,
) -> dict:
    """Pre-specified Phase 1 gates. Live trading is always false here."""

    full = segments["full"]
    holdout = segments["holdout"]
    stress_holdout = cost_stress["segments"]["holdout"]

    gates = {
        "positive_full_return": bool(full["total_return"] > 0),
        "positive_holdout_return": bool(holdout["total_return"] > 0),
        "positive_holdout_sharpe": bool(holdout["sharpe"] is not None and holdout["sharpe"] > 0),
        "positive_cost_stress_holdout_return": bool(stress_holdout["total_return"] > 0),
        "sharpe_t_at_least_2": bool(full["sharpe_t"] is not None and full["sharpe_t"] >= 2.0),
        "psr_at_least_0_975": bool(full["psr"] is not None and full["psr"] >= 0.975),
        "deflated_prob_at_least_0_975": bool(
            full["deflated_prob"] is not None and full["deflated_prob"] >= 0.975
        ),
        "at_least_60_observations": bool(full["n_obs"] >= 60),
        "minimum_track_record_met": bool(full["min_track_record_met"]),
        "at_least_20_closed_trades_full_sample": bool(full["trade_count"] >= 20),
    }

    statistically_real = all(
        [
            gates["positive_full_return"],
            gates["sharpe_t_at_least_2"],
            gates["psr_at_least_0_975"],
            gates["deflated_prob_at_least_0_975"],
            gates["at_least_60_observations"],
            gates["minimum_track_record_met"],
        ]
    )
    paper_candidate = bool(
        gates["positive_full_return"]
        and gates["positive_holdout_return"]
        and gates["positive_holdout_sharpe"]
        and gates["positive_cost_stress_holdout_return"]
        and gates["at_least_60_observations"]
        and gates["at_least_20_closed_trades_full_sample"]
        and full["sharpe"] is not None
        and full["sharpe"] > 0
        and full["deflated_prob"] is not None
        and full["deflated_prob"] >= 0.80
    )

    if statistically_real and paper_candidate:
        verdict = (
            "PASS_RESEARCH: statistically significant and positive out of sample; "
            "eligible for paper trading gates"
        )
    elif paper_candidate:
        verdict = (
            "CONDITIONAL_PAPER_ONLY: positive out of sample but statistical "
            "confidence is below the 0.975 bar; paper validation only"
        )
    else:
        verdict = (
            "FAIL_NO_PAPER: the baseline does not clear the Phase 1 gates; "
            "do not deploy or paper-trade it as-is"
        )

    return {
        "gates": gates,
        "statistically_real": statistically_real,
        "paper_candidate": paper_candidate,
        "live_ready": False,
        "n_trials": n_trials,
        "verdict": verdict,
        "notes": [
            "A statistical pass is not proof; it cannot detect look-ahead bias or regime change.",
            "Phase 1 never authorizes live trading. Paper trading and a separate live approval remain required.",
            "Actual Bybit account fee tier, exchange rounding, and Nigeria eligibility still need Phase 0 verification; public instrument filters are recorded separately.",
        ],
    }
