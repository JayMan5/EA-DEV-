import json
from datetime import datetime, timezone
from decimal import Decimal

import pandas as pd
import pytest

from halo.config import BacktestConfig, StrategyConfig
from halo.paper import (
    OrderSizingError,
    PaperError,
    ScheduleError,
    StateError,
    append_journal,
    format_step_value,
    load_state,
    make_order_link_id,
    new_paper_state,
    plan_daily_step,
    quantize_down,
    round_to_tick,
    run_paper_step,
    save_state,
    size_entry_order,
    size_exit_order,
    summarize_executions,
)

INSTRUMENT_INFO = {
    "symbol": "BTCUSDT",
    "status": "Trading",
    "base_coin": "BTC",
    "quote_coin": "USDT",
    "filters": {
        "base_precision": "0.000001",
        "quote_precision": "0.0000001",
        "min_order_qty": "0.000001",
        "min_order_amt": "5",
        "tick_size": "0.1",
    },
}


class FakeClient:
    def __init__(
        self,
        *,
        price=100000.0,
        fee_taker=0.001,
        fee_maker=0.001,
        balances=None,
        open_orders=None,
        preloaded_orders=None,
    ):
        self.price = float(price)
        self.fee_taker = fee_taker
        self.fee_maker = fee_maker
        self.balances = balances or {"USDT": 100000.0, "BTC": 10.0}
        self.open_orders = list(open_orders or [])
        self.orders = dict(preloaded_orders or {})
        self.executions = {}
        self.submitted = []

    def get_fee_rates(self):
        return {
            "symbol": "BTCUSDT",
            "maker_fee_rate": self.fee_maker,
            "taker_fee_rate": self.fee_taker,
        }

    def get_available_balances(self):
        return dict(self.balances)

    def get_open_orders(self):
        return list(self.open_orders)

    def get_order_status(self, order_link_id):
        return self.orders.get(order_link_id)

    def place_spot_market_order(self, *, side, qty_str, order_link_id):
        self.submitted.append((side, qty_str, order_link_id))
        qty = Decimal(qty_str)
        price = Decimal(str(self.price))
        fee = qty * Decimal(str(self.fee_taker))
        self.executions[order_link_id] = [
            {
                "orderLinkId": order_link_id,
                "execQty": qty_str,
                "execPrice": str(price),
                "execFee": str(fee),
                "feeCurrency": "BTC" if side == "Buy" else "USDT",
            }
        ]
        self.orders[order_link_id] = {
            "orderLinkId": order_link_id,
            "orderStatus": "Filled",
            "cumExecQty": qty_str,
        }
        return {"orderId": f"fake-{order_link_id}"}

    def get_executions(self, order_link_id):
        return list(self.executions.get(order_link_id, []))


def make_candles(closes, *, end="2026-12-22", low_override=None):
    n = len(closes)
    dates = pd.date_range(end=end, periods=n, freq="D", tz="UTC")
    rows = []
    for idx, (dt, close) in enumerate(zip(dates, closes)):
        low = close * 0.99
        if low_override is not None and idx == n - 1:
            low = low_override
        rows.append(
            {
                "date": dt,
                "open": close,
                "high": close * 1.01,
                "low": low,
                "close": close,
                "volume": 1.0,
                "turnover": close,
            }
        )
    return pd.DataFrame(rows)


def long_candles():
    # Latest close 100,050 > SMA, but close to 100k so $10 sizing rounds to
    # 0.000099 BTC at basePrecision 0.000001.
    return make_candles([99950.0] * 55 + [100050.0] * 5, end="2026-12-22")


def long_candles_then_flat():
    # Last close 95,000 is below the ~100,328 SMA and low stays above a 90k stop.
    frame = make_candles([100000.0] * 55 + [105000.0] * 5 + [95000.0], end="2026-12-23")
    frame.loc[frame.index[-1], "low"] = 98000.0
    return frame


def test_quantization_and_sizing_enforce_minimum_and_precision():
    assert quantize_down("0.000099999", "0.000001") == Decimal("0.000099")
    assert format_step_value(Decimal("0.000099"), "0.000001") == "0.000099"
    assert round_to_tick("90000.06", "0.1") == Decimal("90000.1")

    sized = size_entry_order(
        cash=100.0,
        position_fraction=0.10,
        fee_rate=0.001,
        reference_price=100000.0,
        instrument_info=INSTRUMENT_INFO,
    )
    assert sized["qty_str"] == "0.000099"
    assert sized["estimated_notional"] == pytest.approx(9.9)
    assert sized["estimated_total"] == pytest.approx(9.9099)

    with pytest.raises(OrderSizingError, match="minOrderAmt"):
        size_entry_order(
            cash=50.0,
            position_fraction=0.10,
            fee_rate=0.001,
            reference_price=100000.0,
            instrument_info=INSTRUMENT_INFO,
        )

    exit_sized = size_exit_order(
        qty=0.000098901,
        reference_price=100000.0,
        instrument_info=INSTRUMENT_INFO,
    )
    assert exit_sized["qty_str"] == "0.000098"


def test_order_link_id_is_deterministic_and_bounded():
    assert make_order_link_id("2026-12-23", "entry") == "halo-20261223-entry"
    assert make_order_link_id("2026-12-23", "exit") == "halo-20261223-exit"
    assert len(make_order_link_id("2026-12-23", "entry")) <= 36


def test_plan_entry_hold_exit_stop_and_schedule_guards():
    config = BacktestConfig()
    strategy = StrategyConfig()
    state = new_paper_state(now_utc=datetime(2026, 12, 23, tzinfo=timezone.utc))

    plan = plan_daily_step(
        state,
        long_candles(),
        INSTRUMENT_INFO,
        config,
        strategy,
        now_utc=datetime(2026, 12, 23, 0, 5, tzinfo=timezone.utc),
    )
    assert plan["action"] == "entry"
    assert plan["intent"]["order_link_id"] == "halo-20261223-entry"
    assert plan["intent"]["qty_str"] == "0.000099"

    processed = dict(state, last_processed_signal_date="2026-12-22")
    none_plan = plan_daily_step(
        processed,
        long_candles(),
        INSTRUMENT_INFO,
        config,
        strategy,
        now_utc=datetime(2026, 12, 23, 0, 5, tzinfo=timezone.utc),
    )
    assert none_plan["action"] == "none"

    # A stale candle cache on the following day must fail closed, not no-op.
    with pytest.raises(ScheduleError, match="Execution day mismatch"):
        plan_daily_step(
            processed,
            long_candles(),
            INSTRUMENT_INFO,
            config,
            strategy,
            now_utc=datetime(2026, 12, 24, 0, 5, tzinfo=timezone.utc),
        )

    late_state = new_paper_state(now_utc=datetime(2026, 12, 23, tzinfo=timezone.utc))
    with pytest.raises(ScheduleError, match="allowed window"):
        plan_daily_step(
            late_state,
            long_candles(),
            INSTRUMENT_INFO,
            config,
            strategy,
            now_utc=datetime(2026, 12, 23, 2, 0, tzinfo=timezone.utc),
        )
    late_plan = plan_daily_step(
        late_state,
        long_candles(),
        INSTRUMENT_INFO,
        config,
        strategy,
        now_utc=datetime(2026, 12, 23, 2, 0, tzinfo=timezone.utc),
        allow_late=True,
    )
    assert late_plan["late_minutes"] == pytest.approx(120.0)

    missed_state = new_paper_state(now_utc=datetime(2026, 12, 23, tzinfo=timezone.utc))
    missed_state["last_processed_signal_date"] = "2026-12-20"
    with pytest.raises(ScheduleError, match="Missed daily schedule"):
        plan_daily_step(
            missed_state,
            long_candles(),
            INSTRUMENT_INFO,
            config,
            strategy,
            now_utc=datetime(2026, 12, 23, 0, 5, tzinfo=timezone.utc),
        )

    position_state = new_paper_state(now_utc=datetime(2026, 12, 24, tzinfo=timezone.utc))
    position_state.update(
        {
            "cash": 90.1,
            "qty": 0.000099,
            "entry": {"entry_price": 100000.0, "stop_price": 90000.0},
        }
    )
    stop_candles = make_candles(
        [99900.0] * 55 + [100200.0] * 5,
        end="2026-12-23",
        low_override=89000.0,
    )
    stop_plan = plan_daily_step(
        position_state,
        stop_candles,
        INSTRUMENT_INFO,
        config,
        strategy,
        now_utc=datetime(2026, 12, 24, 0, 5, tzinfo=timezone.utc),
    )
    assert stop_plan["action"] == "exit"
    assert stop_plan["reason"] == "stop"
    assert stop_plan["intent"]["side"] == "Sell"

    signal_exit = plan_daily_step(
        position_state,
        long_candles_then_flat(),
        INSTRUMENT_INFO,
        config,
        strategy,
        now_utc=datetime(2026, 12, 24, 0, 5, tzinfo=timezone.utc),
    )
    assert signal_exit["action"] == "exit"
    assert signal_exit["reason"] == "signal"


def test_execute_entry_and_next_day_exit_updates_ledger_and_is_idempotent(tmp_path):
    state_dir = tmp_path / "paper"
    client = FakeClient(price=100000.0)
    config = BacktestConfig()
    strategy = StrategyConfig()
    now1 = datetime(2026, 12, 23, 0, 5, tzinfo=timezone.utc)

    result = run_paper_step(
        state_dir,
        long_candles(),
        INSTRUMENT_INFO,
        config,
        strategy,
        now_utc=now1,
        client=client,
        execute=True,
    )
    assert result["status"] == "filled"
    assert result["action"] == "entry"
    assert len(client.submitted) == 1
    state = load_state(state_dir)
    assert state["last_processed_signal_date"] == "2026-12-22"
    assert state["qty"] > 0
    assert state["cash"] == pytest.approx(90.1)
    assert state["trade_count"] == 0

    # Same day rerun must not submit another order.
    rerun = run_paper_step(
        state_dir,
        long_candles(),
        INSTRUMENT_INFO,
        config,
        strategy,
        now_utc=now1,
        client=client,
        execute=True,
    )
    assert rerun["status"] == "processed"
    assert len(client.submitted) == 1

    # Next day: signal turns flat and the paper broker sells the position.
    client.price = 95000.0
    now2 = datetime(2026, 12, 24, 0, 5, tzinfo=timezone.utc)
    exit_result = run_paper_step(
        state_dir,
        long_candles_then_flat(),
        INSTRUMENT_INFO,
        config,
        strategy,
        now_utc=now2,
        client=client,
        execute=True,
    )
    assert exit_result["status"] == "filled"
    assert exit_result["action"] == "exit"
    assert len(client.submitted) == 2
    assert client.submitted[-1][2] == "halo-20261224-exit"
    state_after = load_state(state_dir)
    assert state_after["qty"] == 0
    assert state_after["entry"] is None
    assert state_after["trade_count"] == 1
    assert state_after["trades"][0]["exit_reason"] == "signal"
    assert (state_dir / "trades.csv").exists()
    journal_lines = (state_dir / "journal.jsonl").read_text(encoding="utf-8").splitlines()
    events = [json.loads(line)["event"] for line in journal_lines]
    assert "fee_check" in events
    assert "order_submitted" in events
    assert "order_filled" in events
    assert "balance_check" in events


def test_pending_filled_order_reconciles_without_duplicate_submit(tmp_path):
    state_dir = tmp_path / "paper"
    config = BacktestConfig()
    strategy = StrategyConfig()
    now = datetime(2026, 12, 23, 0, 5, tzinfo=timezone.utc)
    plan = plan_daily_step(
        new_paper_state(now_utc=now),
        long_candles(),
        INSTRUMENT_INFO,
        config,
        strategy,
        now_utc=now,
    )
    state = new_paper_state(now_utc=now)
    state["pending_intent"] = plan["intent"]
    save_state(state_dir, state)
    link_id = plan["intent"]["order_link_id"]
    preloaded = {
        link_id: {
            "orderLinkId": link_id,
            "orderStatus": "Filled",
            "cumExecQty": plan["intent"]["qty_str"],
        }
    }
    client = FakeClient(price=100000.0, preloaded_orders=preloaded)
    client.executions[link_id] = [
        {
            "orderLinkId": link_id,
            "execQty": plan["intent"]["qty_str"],
            "execPrice": "100000",
            "execFee": "0.000000099",
            "feeCurrency": "BTC",
        }
    ]

    result = run_paper_step(
        state_dir,
        long_candles(),
        INSTRUMENT_INFO,
        config,
        strategy,
        now_utc=now,
        client=client,
        execute=True,
    )
    assert result["status"] == "processed"
    assert client.submitted == []
    reconciled = load_state(state_dir)
    assert reconciled["pending_intent"] is None
    assert reconciled["qty"] > 0


def test_fail_closed_on_rejected_order_high_fees_and_open_orders(tmp_path):
    config = BacktestConfig()
    strategy = StrategyConfig()
    now = datetime(2026, 12, 23, 0, 5, tzinfo=timezone.utc)

    # Rejected pending order must not be resubmitted or silently cleared.
    state_dir = tmp_path / "rejected"
    plan = plan_daily_step(
        new_paper_state(now_utc=now),
        long_candles(),
        INSTRUMENT_INFO,
        config,
        strategy,
        now_utc=now,
    )
    state = new_paper_state(now_utc=now)
    state["pending_intent"] = plan["intent"]
    save_state(state_dir, state)
    link_id = plan["intent"]["order_link_id"]
    rejected_client = FakeClient(
        preloaded_orders={
            link_id: {
                "orderLinkId": link_id,
                "orderStatus": "Rejected",
                "rejectReason": "test reject",
            }
        }
    )
    with pytest.raises(PaperError, match="failed with status Rejected"):
        run_paper_step(
            state_dir,
            long_candles(),
            INSTRUMENT_INFO,
            config,
            strategy,
            now_utc=now,
            client=rejected_client,
            execute=True,
        )
    assert rejected_client.submitted == []
    assert load_state(state_dir)["pending_intent"] is not None

    # Taker fee above the 15 bps stress assumption fails closed.
    with pytest.raises(PaperError, match="outside"):
        run_paper_step(
            tmp_path / "high_fee",
            long_candles(),
            INSTRUMENT_INFO,
            config,
            strategy,
            now_utc=now,
            client=FakeClient(fee_taker=0.0020),
            execute=True,
        )

    # Existing open orders on the demo account fail closed before submission.
    open_client = FakeClient(open_orders=[{"orderLinkId": "manual-order"}])
    with pytest.raises(PaperError, match="open order"):
        run_paper_step(
            tmp_path / "open_orders",
            long_candles(),
            INSTRUMENT_INFO,
            config,
            strategy,
            now_utc=now,
            client=open_client,
            execute=True,
        )
    assert open_client.submitted == []


def test_summarize_executions_accounts_for_base_and_quote_fees():
    buy = summarize_executions(
        [
            {
                "execQty": "0.000099",
                "execPrice": "100000",
                "execFee": "0.000000099",
                "feeCurrency": "BTC",
            }
        ],
        side="Buy",
    )
    assert buy["avg_price"] == pytest.approx(100000.0)
    assert buy["cash_spent"] == pytest.approx(9.9)
    assert buy["net_qty"] == pytest.approx(0.000098901)
    assert buy["fee_quote_equivalent"] == pytest.approx(0.0099)

    sell = summarize_executions(
        [
            {
                "execQty": "0.000098",
                "execPrice": "95000",
                "execFee": "0.00931",
                "feeCurrency": "USDT",
            }
        ],
        side="Sell",
    )
    assert sell["cash_received"] == pytest.approx(9.31 - 0.00931)


def test_stop_file_blocks_new_orders_and_never_auto_sells(tmp_path):
    config = BacktestConfig()
    strategy = StrategyConfig()
    now = datetime(2026, 12, 23, 0, 5, tzinfo=timezone.utc)

    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    (empty_dir / "STOP").write_text("manual halt\n", encoding="utf-8")
    client = FakeClient(price=100000.0)
    result = run_paper_step(
        empty_dir,
        long_candles(),
        INSTRUMENT_INFO,
        config,
        strategy,
        now_utc=now,
        client=client,
        execute=True,
    )
    assert result["status"] == "halted"
    assert result["reason"] == "stop_file"
    assert result["executed"] is False
    assert client.submitted == []
    assert not (empty_dir / "state.json").exists()

    position_dir = tmp_path / "position"
    state = new_paper_state(now_utc=now)
    state.update(
        {
            "cash": 90.1,
            "qty": 0.000099,
            "entry": {"entry_price": 100000.0, "stop_price": 90000.0},
            "last_processed_signal_date": "2026-12-22",
        }
    )
    save_state(position_dir, state)
    (position_dir / "STOP").write_text("manual halt\n", encoding="utf-8")
    exit_client = FakeClient(price=95000.0)
    exit_result = run_paper_step(
        position_dir,
        long_candles_then_flat(),
        INSTRUMENT_INFO,
        config,
        strategy,
        now_utc=datetime(2026, 12, 24, 0, 5, tzinfo=timezone.utc),
        client=exit_client,
        execute=True,
    )
    assert exit_result["status"] == "halted"
    assert exit_client.submitted == []
    unchanged = load_state(position_dir)
    assert unchanged["qty"] == pytest.approx(0.000099)
    assert unchanged["entry"] is not None
    journal_lines = (position_dir / "journal.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(journal_lines[-1])["event"] == "halted_stop_file"


def test_ambiguous_submit_timeout_is_not_blindly_retried(tmp_path):
    class TimeoutClient(FakeClient):
        def __init__(self):
            super().__init__(price=100000.0)
            self.attempts = 0

        def place_spot_market_order(self, *, side, qty_str, order_link_id):
            self.attempts += 1
            raise PaperError("simulated network timeout")

    state_dir = tmp_path / "paper"
    client = TimeoutClient()
    config = BacktestConfig()
    strategy = StrategyConfig()
    now = datetime(2026, 12, 23, 0, 5, tzinfo=timezone.utc)

    with pytest.raises(PaperError, match="Demo order submission failed"):
        run_paper_step(
            state_dir,
            long_candles(),
            INSTRUMENT_INFO,
            config,
            strategy,
            now_utc=now,
            client=client,
            execute=True,
        )
    saved = load_state(state_dir)
    assert saved["pending_intent"]["submission_attempted"] is True
    assert client.attempts == 1

    with pytest.raises(PaperError, match="refusing to resubmit blindly"):
        run_paper_step(
            state_dir,
            long_candles(),
            INSTRUMENT_INFO,
            config,
            strategy,
            now_utc=now,
            client=client,
            execute=True,
        )
    assert client.attempts == 1
    assert load_state(state_dir)["pending_intent"] is not None


def test_state_mismatch_and_dry_run_do_not_mutate(tmp_path):
    state_dir = tmp_path / "paper"
    now = datetime(2026, 12, 23, 0, 5, tzinfo=timezone.utc)
    dry = run_paper_step(
        state_dir,
        long_candles(),
        INSTRUMENT_INFO,
        BacktestConfig(),
        StrategyConfig(),
        now_utc=now,
        execute=False,
    )
    assert dry["status"] == "planned"
    assert not state_dir.exists()

    state = new_paper_state(initial_cash=100.0, now_utc=now)
    save_state(state_dir, state)
    with pytest.raises(StateError, match="initial_cash differs"):
        run_paper_step(
            state_dir,
            long_candles(),
            INSTRUMENT_INFO,
            BacktestConfig(initial_cash=50.0),
            StrategyConfig(),
            now_utc=now,
            execute=False,
        )

    bad_state = new_paper_state(now_utc=now)
    bad_state["qty"] = 0.001
    bad_state["entry"] = None
    with pytest.raises(StateError, match="qty without a matching entry"):
        save_state(tmp_path / "bad", bad_state)
