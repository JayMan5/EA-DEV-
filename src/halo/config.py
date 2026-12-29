"""Configuration objects for the research engine."""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class BacktestConfig:
    """Execution, cost, and risk assumptions.

    The position fraction is the smaller of the hard exposure cap and the
    fraction implied by the per-trade risk budget and stop distance:

        min(max_exposure, risk_per_trade / stop_loss_pct)

    With the defaults this is min(0.20, 0.01 / 0.10) = 0.10 of equity.
    If no stop is configured, the exposure cap alone applies.
    """

    initial_cash: float = 100.0
    max_exposure: float = 0.20
    risk_per_trade: float = 0.01
    stop_loss_pct: float | None = 0.10
    fee_rate: float = 0.0010
    slippage_rate: float = 0.0005

    def __post_init__(self) -> None:
        if self.initial_cash <= 0:
            raise ValueError("initial_cash must be positive")
        if not 0 < self.max_exposure <= 1:
            raise ValueError("max_exposure must be in (0, 1]")
        if not 0 < self.risk_per_trade <= 1:
            raise ValueError("risk_per_trade must be in (0, 1]")
        if self.stop_loss_pct is not None and not 0 < self.stop_loss_pct < 1:
            raise ValueError("stop_loss_pct must be in (0, 1) or None")
        if self.fee_rate < 0:
            raise ValueError("fee_rate cannot be negative")
        if self.slippage_rate < 0:
            raise ValueError("slippage_rate cannot be negative")

    @property
    def position_fraction(self) -> float:
        if self.stop_loss_pct is None:
            return self.max_exposure
        return min(self.max_exposure, self.risk_per_trade / self.stop_loss_pct)

    def to_dict(self) -> dict:
        data = asdict(self)
        data["position_fraction"] = self.position_fraction
        return data


@dataclass(frozen=True)
class StrategyConfig:
    """Pre-specified trend baseline."""

    ma_window: int = 50

    def __post_init__(self) -> None:
        if self.ma_window < 2:
            raise ValueError("ma_window must be at least 2")

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class ResearchConfig:
    """Top-level research settings."""

    symbol: str = "BTCUSDT"
    interval: str = "D"
    start_date: str = "2021-07-05"
    holdout_fraction: float = 0.30
    periods_per_year: float = 365.0
    n_trials: int = 1

    def __post_init__(self) -> None:
        if not 0 < self.holdout_fraction < 1:
            raise ValueError("holdout_fraction must be in (0, 1)")
        if self.periods_per_year <= 0:
            raise ValueError("periods_per_year must be positive")
        if self.n_trials < 1:
            raise ValueError("n_trials must be at least 1")

    def to_dict(self) -> dict:
        return asdict(self)
