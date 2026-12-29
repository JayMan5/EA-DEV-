import json

import pandas as pd

from halo.cli import _write_phase0_checklist, main
from halo.config import BacktestConfig


def test_phase0_checklist_includes_docs_and_account_evidence(tmp_path):
    path = tmp_path / "phase0_checklist.md"
    info = {
        "source": "bybit_v5_public_instruments_info",
        "base_url": "https://api.bytick.com",
        "fetched_at_utc": "2026-12-23T00:00:00+00:00",
        "symbol": "BTCUSDT",
        "status": "Trading",
        "filters": {
            "min_order_amt": "5",
            "min_order_qty": "0.000001",
            "base_precision": "0.000001",
            "quote_precision": "0.0000001",
            "tick_size": "0.1",
        },
    }
    _write_phase0_checklist(
        path,
        instrument_info=info,
        backtest_config=BacktestConfig(),
    )
    text = path.read_text(encoding="utf-8")
    assert "https://bybit-exchange.github.io/docs/v5/demo" in text
    assert "https://api-demo.bybit.com" in text
    assert "/v5/account/fee-rate" in text
    assert "explicitly accepts the conditional paper-only verdict" in text
    assert "BYBIT_DEMO_API_KEY" in text
    assert "10 bps maker / 10 bps taker" in text
    assert "Live trading remains prohibited" in text
    assert "| $50.00 | 10.0% | $5.000 | $4.995 | $5.00 | NO |" in text


def _write_paper_fixtures(tmp_path):
    dates = pd.date_range(end="2026-12-22", periods=60, freq="D", tz="UTC")
    closes = [99950.0] * 55 + [100050.0] * 5
    frame = pd.DataFrame(
        {
            "date": dates,
            "open": closes,
            "high": [value * 1.01 for value in closes],
            "low": [value * 0.99 for value in closes],
            "close": closes,
            "volume": [1.0] * len(closes),
            "turnover": closes,
        }
    )
    candles_path = tmp_path / "candles.csv"
    frame.to_csv(candles_path, index=False)
    instrument = {
        "source": "bybit_v5_public_instruments_info",
        "base_url": "https://api.bytick.com",
        "fetched_at_utc": "2026-12-23T00:00:00+00:00",
        "symbol": "BTCUSDT",
        "status": "Trading",
        "base_coin": "BTC",
        "quote_coin": "USDT",
        "filters": {
            "min_order_amt": "5",
            "min_order_qty": "0.000001",
            "base_precision": "0.000001",
            "quote_precision": "0.0000001",
            "tick_size": "0.1",
        },
    }
    info_path = tmp_path / "instrument.json"
    info_path.write_text(json.dumps(instrument), encoding="utf-8")
    return candles_path, info_path


def test_paper_step_cli_dry_run_is_offline_and_does_not_mutate(tmp_path, capsys):
    candles_path, info_path = _write_paper_fixtures(tmp_path)
    state_dir = tmp_path / "paper_state"
    code = main(
        [
            "paper-step",
            "--state-dir",
            str(state_dir),
            "--data",
            str(candles_path),
            "--instrument-info",
            str(info_path),
            "--now",
            "2026-12-23T00:05:00+00:00",
            "--json",
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "planned"
    assert payload["executed"] is False
    assert payload["action"] == "entry"
    assert payload["intent"]["order_link_id"] == "halo-20261223-entry"
    assert payload["intent"]["qty_str"] == "0.000099"
    assert not state_dir.exists()

    status_code = main(["paper-status", "--state-dir", str(state_dir)])
    assert status_code == 1
    assert "No usable paper state" in capsys.readouterr().out


def test_paper_step_cli_rejects_now_with_execute_and_unknown_symbol(tmp_path, capsys):
    candles_path, info_path = _write_paper_fixtures(tmp_path)
    code = main(
        [
            "paper-step",
            "--state-dir",
            str(tmp_path / "paper_state"),
            "--data",
            str(candles_path),
            "--instrument-info",
            str(info_path),
            "--now",
            "2026-12-23T00:05:00+00:00",
            "--execute",
        ]
    )
    assert code == 1
    assert "FAIL CLOSED: --now is only allowed" in capsys.readouterr().out

    code = main(
        [
            "paper-step",
            "--state-dir",
            str(tmp_path / "paper_state"),
            "--symbol",
            "ETHUSDT",
            "--data",
            str(candles_path),
            "--instrument-info",
            str(info_path),
            "--now",
            "2026-12-23T00:05:00+00:00",
        ]
    )
    assert code == 1
    assert "restricted to BTCUSDT" in capsys.readouterr().out
