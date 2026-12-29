"""Phase 2 paper-only broker logic for the frozen baseline.

This module is deliberately exchange-integration agnostic: it contains the
deterministic sizing/rounding, daily planning, state machine, ledger, and
fail-closed reconciliation logic. The only exchange adapter currently provided
is ``halo.bybit_demo.BybitDemoClient`` (demo trading only).

No live trading, live keys, or real orders are implemented here.
"""

from __future__ import annotations

import csv
import json
import os
import tempfile
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Protocol

import pandas as pd

from .config import BacktestConfig, StrategyConfig
from .strategy import trend_signal

MAX_PAPER_TAKER_FEE_RATE = 0.0015
STOP_FILE_NAME = "STOP"
PAPER_TRADE_COLUMNS = [
    "trade_id",
    "entry_date",
    "exit_date",
    "entry_order_link_id",
    "exit_order_link_id",
    "entry_price",
    "exit_price",
    "qty",
    "entry_notional",
    "exit_notional",
    "entry_fee",
    "exit_fee",
    "fees",
    "pnl",
    "return_pct",
    "exit_reason",
    "stop_price",
    "holding_days",
]


class PaperError(RuntimeError):
    """Base error for fail-closed paper-trading behavior."""


class OrderSizingError(PaperError):
    """Order sizing/rounding failed a pre-submit safety check."""


class StateError(PaperError):
    """Persistent paper state is missing, corrupt, or inconsistent."""


class ScheduleError(PaperError):
    """The daily closed-candle schedule was missed or is out of window."""


class DemoBrokerClient(Protocol):
    """Minimal adapter interface used by the paper engine."""

    def get_fee_rates(self) -> dict[str, Any]: ...

    def get_available_balances(self) -> dict[str, float]: ...

    def get_open_orders(self) -> list[dict[str, Any]]: ...

    def get_order_status(self, order_link_id: str) -> dict[str, Any] | None: ...

    def place_spot_market_order(
        self, *, side: str, qty_str: str, order_link_id: str
    ) -> dict[str, Any]: ...

    def get_executions(self, order_link_id: str) -> list[dict[str, Any]]: ...


def _dec(value: Any) -> Decimal:
    try:
        if isinstance(value, Decimal):
            return value
        return Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise PaperError(f"Invalid decimal value: {value!r}") from exc


def _step(precision: str) -> Decimal:
    step = _dec(precision)
    if step <= 0:
        raise OrderSizingError(f"Precision/tick must be positive, got {precision!r}")
    return step


def quantize_down(value: Any, precision: str) -> Decimal:
    """Round a quantity down to the exchange precision step."""

    step = _step(precision)
    units = (_dec(value) / step).to_integral_value(rounding=ROUND_DOWN)
    return units * step


def round_to_tick(value: Any, tick_size: str) -> Decimal:
    """Round a price to the nearest exchange tick."""

    step = _step(tick_size)
    units = (_dec(value) / step).to_integral_value(rounding=ROUND_HALF_UP)
    return units * step


def format_step_value(value: Any, precision: str) -> str:
    """Format a Decimal/price using the same number of decimals as precision."""

    step = _step(precision)
    exponent = step.normalize().as_tuple().exponent
    decimals = max(0, -int(exponent)) if exponent is not None else 0
    return f"{_dec(value):.{decimals}f}"


def _filters(instrument_info: dict[str, Any]) -> dict[str, str]:
    filters = instrument_info.get("filters") or {}
    required = [
        "base_precision",
        "min_order_amt",
        "min_order_qty",
        "tick_size",
    ]
    missing = [key for key in required if filters.get(key) is None]
    if missing:
        raise OrderSizingError(f"Instrument filters missing required fields: {missing}")
    return {
        "base_precision": str(filters["base_precision"]),
        "min_order_amt": str(filters["min_order_amt"]),
        "min_order_qty": str(filters["min_order_qty"]),
        "tick_size": str(filters["tick_size"]),
    }


def size_entry_order(
    *,
    cash: float,
    position_fraction: float,
    fee_rate: float,
    reference_price: float,
    instrument_info: dict[str, Any],
) -> dict[str, Any]:
    """Size a spot market buy with fee-inclusive budget and exchange rounding."""

    filters = _filters(instrument_info)
    price = _dec(reference_price)
    if price <= 0:
        raise OrderSizingError("Reference price must be positive")
    budget = _dec(cash) * _dec(position_fraction)
    if budget <= 0 or _dec(cash) <= 0:
        raise OrderSizingError("Paper cash/position budget must be positive")

    raw_qty = budget / (price * (Decimal("1") + _dec(fee_rate)))
    qty = quantize_down(raw_qty, filters["base_precision"])
    min_qty = _dec(filters["min_order_qty"])
    min_amt = _dec(filters["min_order_amt"])
    if qty <= 0 or qty < min_qty:
        raise OrderSizingError(
            f"Rounded entry quantity {qty} is below minOrderQty {min_qty}"
        )

    notional = qty * price
    if notional < min_amt:
        raise OrderSizingError(
            "Entry order fails Bybit spot minOrderAmt: "
            f"estimated notional ${float(notional):.6f} < ${float(min_amt):.2f}. "
            "With the default 10% sizing, $50 is just below the minimum and $100 clears it."
        )

    fee = notional * _dec(fee_rate)
    total = notional + fee
    if total > _dec(cash) + Decimal("0.00000001"):
        raise OrderSizingError(
            f"Entry total cost ${float(total):.6f} exceeds paper cash ${float(_dec(cash)):.2f}"
        )

    return {
        "qty": float(qty),
        "qty_str": format_step_value(qty, filters["base_precision"]),
        "reference_price": float(price),
        "estimated_notional": float(notional),
        "estimated_fee": float(fee),
        "estimated_total": float(total),
        "min_order_amt": float(min_amt),
        "base_precision": filters["base_precision"],
    }


def size_exit_order(
    *,
    qty: float,
    reference_price: float,
    instrument_info: dict[str, Any],
) -> dict[str, Any]:
    """Round and validate a full spot sell order."""

    filters = _filters(instrument_info)
    price = _dec(reference_price)
    if price <= 0:
        raise OrderSizingError("Reference price must be positive")
    rounded_qty = quantize_down(qty, filters["base_precision"])
    min_qty = _dec(filters["min_order_qty"])
    min_amt = _dec(filters["min_order_amt"])
    if rounded_qty <= 0 or rounded_qty < min_qty:
        raise OrderSizingError(
            f"Rounded exit quantity {rounded_qty} is below minOrderQty {min_qty}"
        )
    notional = rounded_qty * price
    if notional < min_amt:
        raise OrderSizingError(
            "Exit order fails Bybit spot minOrderAmt: "
            f"estimated notional ${float(notional):.6f} < ${float(min_amt):.2f}"
        )
    return {
        "qty": float(rounded_qty),
        "qty_str": format_step_value(rounded_qty, filters["base_precision"]),
        "reference_price": float(price),
        "estimated_notional": float(notional),
        "min_order_amt": float(min_amt),
        "base_precision": filters["base_precision"],
    }


def make_order_link_id(execution_date: date | str, action: str) -> str:
    """Deterministic Bybit orderLinkId for one daily paper action."""

    if isinstance(execution_date, str):
        parsed = date.fromisoformat(execution_date)
    else:
        parsed = execution_date
    clean_action = "".join(ch for ch in action.lower() if ch.isalnum() or ch in "-_")
    if not clean_action:
        raise PaperError("action must contain letters or digits")
    link_id = f"halo-{parsed.strftime('%Y%m%d')}-{clean_action}"
    if len(link_id) > 36:
        raise PaperError(f"orderLinkId exceeds Bybit 36-character limit: {link_id}")
    return link_id


def ensure_utc(value: datetime | pd.Timestamp) -> datetime:
    if isinstance(value, pd.Timestamp):
        value = value.to_pydatetime()
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _utc_iso(value: datetime) -> str:
    return ensure_utc(value).replace(microsecond=0).isoformat()


def new_paper_state(
    *,
    symbol: str = "BTCUSDT",
    initial_cash: float = 100.0,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    if initial_cash <= 0:
        raise StateError("initial_cash must be positive")
    now = ensure_utc(now_utc or datetime.now(timezone.utc))
    return {
        "version": 1,
        "mode": "bybit_demo",
        "live_ready": False,
        "symbol": symbol,
        "initial_cash": float(initial_cash),
        "cash": float(initial_cash),
        "qty": 0.0,
        "entry": None,
        "last_processed_signal_date": None,
        "last_signal": None,
        "pending_intent": None,
        "realized_pnl": 0.0,
        "trade_count": 0,
        "trades": [],
        "last_mark_price": None,
        "last_equity": float(initial_cash),
        "updated_at_utc": _utc_iso(now),
    }


def validate_paper_state(state: dict[str, Any]) -> None:
    required = [
        "version",
        "mode",
        "symbol",
        "initial_cash",
        "cash",
        "qty",
        "entry",
        "pending_intent",
        "trades",
    ]
    missing = [key for key in required if key not in state]
    if missing:
        raise StateError(f"Paper state missing fields: {missing}")
    if state.get("mode") != "bybit_demo":
        raise StateError("Paper state mode must be 'bybit_demo'")
    if state.get("live_ready") is not False:
        state["live_ready"] = False
    if float(state["initial_cash"]) <= 0:
        raise StateError("Paper state initial_cash must be positive")
    if float(state["cash"]) < -1e-9:
        raise StateError("Paper state cash cannot be negative")
    qty = float(state["qty"])
    if qty < 0:
        raise StateError("Paper state qty cannot be negative")
    entry = state.get("entry")
    if qty > 0 and not isinstance(entry, dict):
        raise StateError("Paper state holds qty without a matching entry record")
    if qty == 0 and entry is not None:
        raise StateError("Paper state has an entry record but zero qty")
    pending = state.get("pending_intent")
    if pending is not None:
        if not isinstance(pending, dict) or not pending.get("order_link_id"):
            raise StateError("Paper state pending_intent is malformed")
    if not isinstance(state.get("trades"), list):
        raise StateError("Paper state trades must be a list")


def load_state(state_dir: str | Path) -> dict[str, Any]:
    path = Path(state_dir) / "state.json"
    if not path.exists():
        raise StateError(f"Paper state not found: {path}")
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise StateError(f"Failed to read paper state {path}: {exc}") from exc
    if not isinstance(state, dict):
        raise StateError("Paper state JSON must be an object")
    validate_paper_state(state)
    return state


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def save_state(state_dir: str | Path, state: dict[str, Any]) -> None:
    validate_paper_state(state)
    directory = Path(state_dir)
    directory.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(
        directory / "state.json",
        json.dumps(state, indent=2, sort_keys=False) + "\n",
    )
    _atomic_write_text(
        directory / "trades.csv",
        _render_trades_csv(state.get("trades") or []),
    )


def _render_trades_csv(trades: list[dict[str, Any]]) -> str:
    from io import StringIO

    buffer = StringIO()
    writer = csv.DictWriter(buffer, fieldnames=PAPER_TRADE_COLUMNS, extrasaction="ignore")
    writer.writeheader()
    for trade in trades:
        writer.writerow({key: trade.get(key) for key in PAPER_TRADE_COLUMNS})
    return buffer.getvalue()


def append_journal(
    state_dir: str | Path,
    event: dict[str, Any],
    *,
    now_utc: datetime | None = None,
) -> None:
    directory = Path(state_dir)
    directory.mkdir(parents=True, exist_ok=True)
    record = {
        "logged_at_utc": _utc_iso(now_utc or datetime.now(timezone.utc)),
        **event,
    }
    with (directory / "journal.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=False) + "\n")


def latest_signal_context(
    candles: pd.DataFrame, strategy_config: StrategyConfig
) -> dict[str, Any]:
    if candles.empty:
        raise PaperError("Candles are empty")
    frame = candles.sort_values("date").reset_index(drop=True).copy()
    if len(frame) < strategy_config.ma_window:
        raise PaperError(
            f"Need at least {strategy_config.ma_window} closed candles for SMA; "
            f"got {len(frame)}"
        )
    frame["date"] = pd.to_datetime(frame["date"], utc=True)
    signals = trend_signal(frame, strategy_config)
    latest = frame.iloc[-1]
    latest_signal = signals.iloc[-1]
    if pd.isna(latest_signal["sma"]) or pd.isna(latest_signal["signal"]):
        raise PaperError("Latest candle does not have a completed SMA signal")
    return {
        "signal_date": pd.Timestamp(latest["date"]).date().isoformat(),
        "signal": int(latest_signal["signal"]),
        "close": float(latest["close"]),
        "low": float(latest["low"]),
        "sma": float(latest_signal["sma"]),
    }


def plan_daily_step(
    state: dict[str, Any],
    candles: pd.DataFrame,
    instrument_info: dict[str, Any],
    backtest_config: BacktestConfig,
    strategy_config: StrategyConfig,
    *,
    now_utc: datetime | pd.Timestamp,
    allow_late: bool = False,
    max_delay_minutes: float = 60.0,
) -> dict[str, Any]:
    """Plan one idempotent daily step from the latest closed daily candle."""

    validate_paper_state(state)
    if state.get("pending_intent") is not None:
        raise StateError("Paper state has a pending intent; reconcile it before planning")

    context = latest_signal_context(candles, strategy_config)
    signal_date = date.fromisoformat(context["signal_date"])
    last_processed = state.get("last_processed_signal_date")
    execution_date = signal_date + timedelta(days=1)
    base = {
        **context,
        "execution_date": execution_date.isoformat(),
    }
    now = ensure_utc(now_utc)
    if now.date() != execution_date:
        raise ScheduleError(
            f"Execution day mismatch: latest closed candle is {context['signal_date']}, "
            f"so the next-open step is {execution_date.isoformat()}, but now is "
            f"{now.date().isoformat()} UTC. Run shortly after 00:00 UTC or use an offline dry run."
        )
    if last_processed == context["signal_date"]:
        return {
            **base,
            "action": "none",
            "reason": "no_new_closed_candle",
            "intent": None,
        }

    if last_processed is not None:
        last_date = date.fromisoformat(str(last_processed))
        expected = last_date + timedelta(days=1)
        if signal_date < last_date:
            raise ScheduleError(
                f"Candle data is stale: last processed signal {last_processed}, "
                f"latest closed candle {context['signal_date']}."
            )
        if signal_date != expected:
            raise ScheduleError(
                f"Missed daily schedule: last processed signal {last_processed}, "
                f"latest closed candle {context['signal_date']} (expected {expected.isoformat()}). "
                "Fail closed rather than skipping candles."
            )

    day_start = datetime.combine(execution_date, time.min, tzinfo=timezone.utc)
    late_minutes = max(0.0, (now - day_start).total_seconds() / 60.0)
    if late_minutes > max_delay_minutes and not allow_late:
        raise ScheduleError(
            f"Execution is {late_minutes:.1f} minutes after the UTC daily open; "
            f"allowed window is {max_delay_minutes:.0f} minutes. Pass --allow-late "
            "to explicitly accept and record a late paper fill."
        )
    base["late_minutes"] = round(late_minutes, 2)

    position_qty = float(state.get("qty") or 0.0)
    entry = state.get("entry")
    signal = context["signal"]
    intent: dict[str, Any]
    if position_qty > 0:
        stop_price = entry.get("stop_price") if entry else None
        stop_breached = stop_price is not None and context["low"] <= float(stop_price)
        if stop_breached or signal == 0:
            reason = "stop" if stop_breached else "signal"
            sizing = size_exit_order(
                qty=position_qty,
                reference_price=context["close"],
                instrument_info=instrument_info,
            )
            intent = {
                "action": "exit",
                "reason": reason,
                "side": "Sell",
                "symbol": state["symbol"],
                "qty": sizing["qty"],
                "qty_str": sizing["qty_str"],
                "reference_price": sizing["reference_price"],
                "estimated_notional": sizing["estimated_notional"],
                "order_link_id": make_order_link_id(execution_date, "exit"),
                "signal": signal,
                "signal_date": context["signal_date"],
                "execution_date": execution_date.isoformat(),
                "stop_price": stop_price,
                "stop_triggered_on": context["signal_date"] if stop_breached else None,
            }
            return {**base, "action": "exit", "reason": reason, "intent": intent}
        return {
            **base,
            "action": "hold",
            "reason": "signal_remains_long_and_stop_not_breached",
            "intent": None,
        }

    if signal == 1:
        sizing = size_entry_order(
            cash=float(state["cash"]),
            position_fraction=backtest_config.position_fraction,
            fee_rate=backtest_config.fee_rate,
            reference_price=context["close"],
            instrument_info=instrument_info,
        )
        intent = {
            "action": "entry",
            "reason": "signal",
            "side": "Buy",
            "symbol": state["symbol"],
            "qty": sizing["qty"],
            "qty_str": sizing["qty_str"],
            "reference_price": sizing["reference_price"],
            "estimated_notional": sizing["estimated_notional"],
            "estimated_fee": sizing["estimated_fee"],
            "estimated_total": sizing["estimated_total"],
            "order_link_id": make_order_link_id(execution_date, "entry"),
            "signal": signal,
            "signal_date": context["signal_date"],
            "execution_date": execution_date.isoformat(),
            "stop_price": None,
        }
        return {**base, "action": "entry", "reason": "signal", "intent": intent}

    return {
        **base,
        "action": "hold",
        "reason": "signal_remains_flat",
        "intent": None,
    }


def summarize_executions(
    executions: list[dict[str, Any]],
    *,
    side: str,
    base_coin: str = "BTC",
    quote_coin: str = "USDT",
) -> dict[str, Any]:
    """Convert Bybit execution rows into deterministic paper fill accounting."""

    if not executions:
        raise PaperError("Filled order has no executions")
    filled_qty = Decimal("0")
    gross_value = Decimal("0")
    fees: dict[str, Decimal] = {}
    for row in executions:
        qty = _dec(row.get("execQty", "0"))
        price = _dec(row.get("execPrice", "0"))
        if qty <= 0 or price <= 0:
            raise PaperError("Execution row has non-positive qty/price")
        filled_qty += qty
        gross_value += qty * price
        fee = _dec(row.get("execFee", "0") or "0")
        if fee != 0:
            currency = str(row.get("feeCurrency") or "").upper()
            if not currency:
                raise PaperError("Execution has a fee without feeCurrency")
            fees[currency] = fees.get(currency, Decimal("0")) + fee
    if filled_qty <= 0:
        raise PaperError("Execution rows have zero total filled quantity")
    avg_price = gross_value / filled_qty
    allowed = {base_coin.upper(), quote_coin.upper()}
    unknown = {coin: amount for coin, amount in fees.items() if coin not in allowed}
    if any(amount != 0 for amount in unknown.values()):
        raise PaperError(f"Unsupported execution fee currencies: {unknown}")

    base_fee = fees.get(base_coin.upper(), Decimal("0"))
    quote_fee = fees.get(quote_coin.upper(), Decimal("0"))
    fee_quote_equiv = quote_fee + base_fee * avg_price
    result: dict[str, Any] = {
        "side": side,
        "filled_qty": float(filled_qty),
        "avg_price": float(avg_price),
        "gross_value": float(gross_value),
        "base_fee": float(base_fee),
        "quote_fee": float(quote_fee),
        "fee_quote_equivalent": float(fee_quote_equiv),
        "executions_count": len(executions),
    }
    if side == "Buy":
        result["net_qty"] = float(filled_qty - base_fee)
        result["cash_spent"] = float(gross_value + quote_fee)
    elif side == "Sell":
        result["net_qty"] = float(filled_qty)
        result["cash_received"] = float(gross_value - quote_fee - base_fee * avg_price)
    else:
        raise PaperError(f"Unsupported side: {side}")
    return result


def _apply_fill(
    state: dict[str, Any],
    intent: dict[str, Any],
    fill: dict[str, Any],
    *,
    instrument_info: dict[str, Any],
    backtest_config: BacktestConfig,
    now_utc: datetime,
) -> None:
    filters = _filters(instrument_info)
    action = intent["action"]
    now_iso = _utc_iso(now_utc)
    if action == "entry":
        if float(state["qty"]) > 1e-12:
            raise PaperError("Entry fill received while paper state already holds a position")
        net_qty = float(fill["net_qty"])
        cash_spent = float(fill["cash_spent"])
        if net_qty <= 0:
            raise PaperError("Entry fill net quantity is not positive")
        if cash_spent > float(state["cash"]) + 1e-6:
            raise PaperError("Entry fill cost exceeds paper cash")
        entry_price = float(fill["avg_price"])
        stop_price: float | None = None
        if backtest_config.stop_loss_pct is not None:
            stop_price = float(
                round_to_tick(
                    _dec(entry_price) * (Decimal("1") - _dec(backtest_config.stop_loss_pct)),
                    filters["tick_size"],
                )
            )
        state["cash"] = float(state["cash"]) - cash_spent
        state["qty"] = net_qty
        state["entry"] = {
            "entry_date": intent["execution_date"],
            "signal_date": intent["signal_date"],
            "order_link_id": intent["order_link_id"],
            "entry_price": entry_price,
            "qty": net_qty,
            "cash_spent": cash_spent,
            "entry_fee_quote": float(fill["fee_quote_equivalent"]),
            "stop_price": stop_price,
        }
        state["last_mark_price"] = entry_price
    elif action == "exit":
        if state.get("entry") is None or float(state["qty"]) <= 0:
            raise PaperError("Exit fill received while paper state has no position")
        entry = state["entry"]
        net_cash = float(fill["cash_received"])
        pnl = net_cash - float(entry["cash_spent"])
        return_pct = (
            pnl / float(entry["cash_spent"]) if float(entry["cash_spent"]) > 0 else 0.0
        )
        entry_date = date.fromisoformat(str(entry["entry_date"]))
        exit_date = date.fromisoformat(str(intent["execution_date"]))
        qty_sold = float(fill["filled_qty"])
        held_qty = float(state["qty"])
        precision_step = float(_step(filters["base_precision"]))
        residual = held_qty - qty_sold
        if residual < -1e-12:
            raise PaperError(
                f"Exit fill sold {qty_sold} more than the paper position {held_qty}"
            )
        if residual > precision_step + 1e-12:
            raise PaperError(
                f"Exit fill left {residual} unsold, above the {precision_step} dust threshold"
            )
        entry_price = float(entry["entry_price"])
        exit_price = float(fill["avg_price"])
        entry_fee = float(entry.get("entry_fee_quote") or 0.0)
        exit_fee = float(fill["fee_quote_equivalent"])
        trade_id = int(state.get("trade_count") or 0) + 1
        trade = {
            "trade_id": trade_id,
            "entry_date": entry["entry_date"],
            "exit_date": intent["execution_date"],
            "entry_order_link_id": entry.get("order_link_id"),
            "exit_order_link_id": intent["order_link_id"],
            "entry_price": entry_price,
            "exit_price": exit_price,
            "qty": qty_sold,
            "entry_notional": entry_price * qty_sold,
            "exit_notional": exit_price * qty_sold,
            "entry_fee": entry_fee,
            "exit_fee": exit_fee,
            "fees": entry_fee + exit_fee,
            "pnl": pnl,
            "return_pct": return_pct,
            "exit_reason": intent.get("reason"),
            "stop_price": entry.get("stop_price"),
            "holding_days": max(0, (exit_date - entry_date).days),
        }
        state["cash"] = float(state["cash"]) + net_cash
        state["realized_pnl"] = float(state.get("realized_pnl") or 0.0) + pnl
        state["trade_count"] = trade_id
        state.setdefault("trades", []).append(trade)
        state["qty"] = 0.0
        state["entry"] = None
        state["last_mark_price"] = exit_price
    else:
        raise PaperError(f"Unsupported intent action: {action}")

    state["last_processed_signal_date"] = intent["signal_date"]
    state["last_signal"] = int(intent["signal"])
    state["pending_intent"] = None
    state["last_equity"] = float(state["cash"]) + float(state["qty"]) * float(
        state.get("last_mark_price") or 0.0
    )
    state["updated_at_utc"] = now_iso


def _ensure_order_filled_and_apply(
    client: DemoBrokerClient,
    state: dict[str, Any],
    *,
    state_dir: str | Path,
    instrument_info: dict[str, Any],
    backtest_config: BacktestConfig,
    now_utc: datetime,
    allow_submit: bool = True,
) -> bool:
    intent = state.get("pending_intent")
    if not intent:
        raise StateError("No pending intent to reconcile")
    link_id = str(intent["order_link_id"])
    order = client.get_order_status(link_id)
    if order is None:
        if not allow_submit:
            append_journal(
                state_dir,
                {
                    "event": "order_blocked",
                    "order_link_id": link_id,
                    "reason": "stop_file",
                },
                now_utc=now_utc,
            )
            return False
        if intent.get("submission_attempted"):
            append_journal(
                state_dir,
                {
                    "event": "order_submit_ambiguous",
                    "order_link_id": link_id,
                    "message": "Previous submission attempt unresolved; refusing automatic resubmit",
                },
                now_utc=now_utc,
            )
            raise PaperError(
                f"Pending intent {link_id} was already submitted once and is not visible "
                "in demo order status/history; refusing to resubmit blindly. Review the "
                "demo account manually before clearing state."
            )
        # Persist the attempt before touching the API so an ambiguous timeout can
        # never turn into a duplicate order on the next run.
        intent["submission_attempted"] = True
        state["updated_at_utc"] = _utc_iso(now_utc)
        save_state(state_dir, state)
        submitted_now = False
        try:
            client.place_spot_market_order(
                side=str(intent["side"]),
                qty_str=str(intent["qty_str"]),
                order_link_id=link_id,
            )
            submitted_now = True
            append_journal(
                state_dir,
                {
                    "event": "order_submitted",
                    "order_link_id": link_id,
                    "action": intent["action"],
                    "side": intent["side"],
                    "qty": intent["qty"],
                },
                now_utc=now_utc,
            )
        except Exception as exc:  # network/API errors are fail-closed
            order = client.get_order_status(link_id)
            if order is None:
                append_journal(
                    state_dir,
                    {
                        "event": "order_submit_error",
                        "order_link_id": link_id,
                        "error": type(exc).__name__,
                    },
                    now_utc=now_utc,
                )
                raise PaperError(
                    f"Demo order submission failed for {link_id}; pending intent kept. {exc}"
                ) from exc
        if submitted_now:
            order = client.get_order_status(link_id)

    if order is None:
        append_journal(
            state_dir,
            {
                "event": "order_pending",
                "order_link_id": link_id,
                "message": "Order not visible yet; keeping pending intent for reconciliation",
            },
            now_utc=now_utc,
        )
        return False

    status = str(order.get("orderStatus") or "")
    if status == "Filled":
        executions = client.get_executions(link_id)
        fill = summarize_executions(
            executions,
            side=str(intent["side"]),
            base_coin=str(instrument_info.get("base_coin") or "BTC"),
            quote_coin=str(instrument_info.get("quote_coin") or "USDT"),
        )
        _apply_fill(
            state,
            intent,
            fill,
            instrument_info=instrument_info,
            backtest_config=backtest_config,
            now_utc=now_utc,
        )
        append_journal(
            state_dir,
            {
                "event": "order_filled",
                "order_link_id": link_id,
                "action": intent["action"],
                "reason": intent.get("reason"),
                "avg_price": fill["avg_price"],
                "filled_qty": fill["filled_qty"],
                "fee_quote_equivalent": fill["fee_quote_equivalent"],
                "cash": state["cash"],
                "qty": state["qty"],
            },
            now_utc=now_utc,
        )
        return True

    if status in {"Created", "New", "PartiallyFilled", "Untriggered"}:
        append_journal(
            state_dir,
            {
                "event": "order_pending",
                "order_link_id": link_id,
                "order_status": status,
            },
            now_utc=now_utc,
        )
        return False

    if status in {"Cancelled", "Rejected", "Deactivated"} or "Cancel" in status or "Reject" in status:
        append_journal(
            state_dir,
            {
                "event": "order_failed",
                "order_link_id": link_id,
                "order_status": status,
                "reject_reason": order.get("rejectReason") or order.get("cancelType"),
            },
            now_utc=now_utc,
        )
        raise PaperError(
            f"Demo order {link_id} failed with status {status}; pending intent kept for review"
        )

    raise PaperError(f"Unknown Bybit order status {status!r} for {link_id}")


def _validate_before_submit(
    client: DemoBrokerClient,
    state: dict[str, Any],
    intent: dict[str, Any],
    *,
    instrument_info: dict[str, Any],
    state_dir: str | Path,
    now_utc: datetime,
) -> None:
    fee_info = client.get_fee_rates()
    taker = float(fee_info.get("taker_fee_rate", 0.0))
    maker = float(fee_info.get("maker_fee_rate", 0.0))
    append_journal(
        state_dir,
        {
            "event": "fee_check",
            "maker_fee_rate": maker,
            "taker_fee_rate": taker,
            "stress_taker_limit": MAX_PAPER_TAKER_FEE_RATE,
        },
        now_utc=now_utc,
    )
    if taker <= 0 or taker > MAX_PAPER_TAKER_FEE_RATE:
        raise PaperError(
            f"Demo taker fee {taker:.6f} is outside (0, {MAX_PAPER_TAKER_FEE_RATE:.4f}]; "
            "fail closed and review cost assumptions before paper trading."
        )

    open_orders = client.get_open_orders()
    if open_orders:
        raise PaperError(
            f"Demo account has {len(open_orders)} open order(s) for the symbol; "
            "fail closed until the account is clean."
        )

    balances = client.get_available_balances()
    if intent["action"] == "entry":
        quote_coin = str(instrument_info.get("quote_coin") or "USDT").upper()
        required = float(intent.get("estimated_total") or 0.0)
        available = float(balances.get(quote_coin, 0.0))
        if available < required:
            raise PaperError(
                f"Demo account available {quote_coin} {available:.6f} is below required "
                f"{required:.6f} for {intent['order_link_id']}"
            )
    elif intent["action"] == "exit":
        base_coin = str(instrument_info.get("base_coin") or "BTC").upper()
        required_qty = float(intent["qty"])
        available = float(balances.get(base_coin, 0.0))
        if available < required_qty:
            raise PaperError(
                f"Demo account available {base_coin} {available:.8f} is below required "
                f"{required_qty:.8f} for {intent['order_link_id']}"
            )
    append_journal(
        state_dir,
        {
            "event": "balance_check",
            "order_link_id": intent["order_link_id"],
            "balances": balances,
        },
        now_utc=now_utc,
    )


def _find_stop_file(state_dir: Path) -> Path | None:
    """Return the active kill-switch STOP file, if any."""

    candidates = [state_dir / STOP_FILE_NAME, Path.cwd() / STOP_FILE_NAME]
    seen: set[Path] = set()
    for candidate in candidates:
        resolved = candidate.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        if candidate.exists():
            return candidate
    return None


def run_paper_step(
    state_dir: str | Path,
    candles: pd.DataFrame,
    instrument_info: dict[str, Any],
    backtest_config: BacktestConfig,
    strategy_config: StrategyConfig,
    *,
    now_utc: datetime | pd.Timestamp,
    client: DemoBrokerClient | None = None,
    execute: bool = False,
    allow_late: bool = False,
    max_delay_minutes: float = 60.0,
) -> dict[str, Any]:
    """Run one fail-closed daily paper step; dry-run unless execute=True."""

    now = ensure_utc(now_utc)
    directory = Path(state_dir)
    state_path = directory / "state.json"
    had_state = state_path.exists()
    if had_state:
        state = load_state(directory)
    else:
        state = new_paper_state(
            symbol="BTCUSDT",
            initial_cash=backtest_config.initial_cash,
            now_utc=now,
        )
    if state["symbol"] != "BTCUSDT":
        raise StateError(f"Unsupported paper symbol in state: {state['symbol']}")
    if abs(float(state["initial_cash"]) - float(backtest_config.initial_cash)) > 1e-9:
        raise StateError(
            "initial_cash differs from existing paper state; create a new state dir "
            "instead of silently changing the allocation"
        )

    stop_path = _find_stop_file(directory)
    if stop_path is not None:
        reconciled = False
        if execute and had_state and client is not None:
            if state.get("pending_intent") is not None:
                reconciled = _ensure_order_filled_and_apply(
                    client,
                    state,
                    state_dir=directory,
                    instrument_info=instrument_info,
                    backtest_config=backtest_config,
                    now_utc=now,
                    allow_submit=False,
                )
                save_state(directory, state)
            append_journal(
                directory,
                {
                    "event": "halted_stop_file",
                    "stop_file": str(stop_path),
                    "reconciled_existing_order": reconciled,
                    "pending_intent": state.get("pending_intent") is not None,
                },
                now_utc=now,
            )
        return {
            "status": "halted",
            "executed": False,
            "reason": "stop_file",
            "stop_file": str(stop_path),
            "reconciled_existing_order": reconciled,
            "pending_intent": state.get("pending_intent"),
            "message": (
                "STOP kill-switch file is present: new paper orders are blocked and no "
                "auto-sell was performed. Remove STOP and rerun after manual review."
            ),
        }

    if not execute:
        if state.get("pending_intent") is not None:
            return {
                "status": "pending",
                "executed": False,
                "pending_intent": state["pending_intent"],
                "message": "Paper state has a pending intent; rerun with --execute to reconcile.",
            }
        plan = plan_daily_step(
            state,
            candles,
            instrument_info,
            backtest_config,
            strategy_config,
            now_utc=now,
            allow_late=allow_late,
            max_delay_minutes=max_delay_minutes,
        )
        return {
            "status": "planned" if plan["action"] != "none" else "no_new_candle",
            "executed": False,
            **plan,
        }

    if client is None:
        raise PaperError("execute=True requires a demo broker client")

    if state.get("pending_intent") is not None:
        filled = _ensure_order_filled_and_apply(
            client,
            state,
            state_dir=directory,
            instrument_info=instrument_info,
            backtest_config=backtest_config,
            now_utc=now,
        )
        save_state(directory, state)
        if not filled:
            return {
                "status": "pending",
                "executed": False,
                "pending_intent": state["pending_intent"],
            }

    plan = plan_daily_step(
        state,
        candles,
        instrument_info,
        backtest_config,
        strategy_config,
        now_utc=now,
        allow_late=allow_late,
        max_delay_minutes=max_delay_minutes,
    )
    if plan["action"] in {"none", "hold"}:
        if plan["action"] == "hold":
            state["last_processed_signal_date"] = plan["signal_date"]
            state["last_signal"] = int(plan["signal"])
            state["last_mark_price"] = float(plan["close"])
            state["last_equity"] = float(state["cash"]) + float(state["qty"]) * float(
                plan["close"]
            )
            state["updated_at_utc"] = _utc_iso(now)
            save_state(directory, state)
        append_journal(
            directory,
            {
                "event": "signal_processed",
                "action": plan["action"],
                "reason": plan["reason"],
                "signal": plan["signal"],
                "signal_date": plan["signal_date"],
                "execution_date": plan["execution_date"],
            },
            now_utc=now,
        )
        return {"status": "processed", "executed": False, **plan}

    intent = plan["intent"]
    if intent is None:
        raise PaperError("Trade action plan is missing an intent")
    _validate_before_submit(
        client,
        state,
        intent,
        instrument_info=instrument_info,
        state_dir=directory,
        now_utc=now,
    )
    state["pending_intent"] = intent
    state["updated_at_utc"] = _utc_iso(now)
    save_state(directory, state)
    append_journal(
        directory,
        {
            "event": "order_planned",
            "order_link_id": intent["order_link_id"],
            "action": intent["action"],
            "reason": intent["reason"],
            "signal_date": intent["signal_date"],
            "execution_date": intent["execution_date"],
            "qty": intent["qty"],
            "qty_str": intent["qty_str"],
            "reference_price": intent["reference_price"],
        },
        now_utc=now,
    )
    filled = _ensure_order_filled_and_apply(
        client,
        state,
        state_dir=directory,
        instrument_info=instrument_info,
        backtest_config=backtest_config,
        now_utc=now,
    )
    save_state(directory, state)
    if not filled:
        return {
            "status": "pending",
            "executed": False,
            "pending_intent": state["pending_intent"],
            **{k: v for k, v in plan.items() if k != "intent"},
        }
    return {
        "status": "filled",
        "executed": True,
        **{k: v for k, v in plan.items() if k != "intent"},
        "state": paper_status_summary(state),
    }


def paper_status_summary(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "mode": state.get("mode"),
        "live_ready": False,
        "symbol": state.get("symbol"),
        "initial_cash": float(state.get("initial_cash") or 0.0),
        "cash": float(state.get("cash") or 0.0),
        "qty": float(state.get("qty") or 0.0),
        "entry": state.get("entry"),
        "last_processed_signal_date": state.get("last_processed_signal_date"),
        "last_signal": state.get("last_signal"),
        "pending_intent": state.get("pending_intent"),
        "realized_pnl": float(state.get("realized_pnl") or 0.0),
        "trade_count": int(state.get("trade_count") or 0),
        "last_mark_price": state.get("last_mark_price"),
        "last_equity": state.get("last_equity"),
        "updated_at_utc": state.get("updated_at_utc"),
    }
