import pandas as pd
import pytest

from halo.data import (
    missing_dates,
    order_feasibility,
    parse_instrument_info,
    parse_klines,
    validate_candles,
)


def test_parse_klines_sorts_ascending_and_deduplicates():
    payload = {
        "result": {
            "list": [
                ["1700000000000", "2", "3", "1", "2.5", "10", "25"],
                ["1699913600000", "1", "2", "0.5", "2", "5", "10"],
                ["1700000000000", "2", "3", "1", "2.6", "11", "27"],
            ]
        }
    }
    frame = parse_klines(payload)
    assert list(frame.columns) == ["date", "open", "high", "low", "close", "volume", "turnover"]
    assert len(frame) == 2
    assert frame["date"].is_monotonic_increasing
    assert frame["close"].iloc[-1] == pytest.approx(2.6)


def test_validate_candles_rejects_bad_ohlc():
    frame = pd.DataFrame(
        [
            {"date": "2024-01-01", "open": 10, "high": 9, "low": 8, "close": 9, "volume": 1, "turnover": 1},
        ]
    )
    with pytest.raises(ValueError, match="high below"):
        validate_candles(frame)


def test_validate_candles_rejects_duplicates():
    frame = pd.DataFrame(
        [
            {"date": "2024-01-01", "open": 10, "high": 11, "low": 9, "close": 10, "volume": 1, "turnover": 1},
            {"date": "2024-01-01", "open": 10, "high": 11, "low": 9, "close": 10, "volume": 1, "turnover": 1},
        ]
    )
    with pytest.raises(ValueError, match="Duplicate"):
        validate_candles(frame)


def test_missing_dates_detects_gap():
    frame = pd.DataFrame(
        [
            {"date": "2024-01-01", "open": 10, "high": 11, "low": 9, "close": 10, "volume": 1, "turnover": 1},
            {"date": "2024-01-03", "open": 10, "high": 11, "low": 9, "close": 10, "volume": 1, "turnover": 1},
        ]
    )
    gaps = missing_dates(validate_candles(frame))
    assert len(gaps) == 1
    assert gaps[0].strftime("%Y-%m-%d") == "2024-01-02"


def test_parse_instrument_info_normalizes_filters():
    payload = {
        "retCode": 0,
        "retMsg": "OK",
        "result": {
            "list": [
                {
                    "symbol": "BTCUSDT",
                    "status": "Trading",
                    "baseCoin": "BTC",
                    "quoteCoin": "USDT",
                    "lotSizeFilter": {
                        "basePrecision": "0.000001",
                        "quotePrecision": "0.0000001",
                        "minOrderQty": "0.000001",
                        "maxOrderQty": "210",
                        "minOrderAmt": "5",
                        "maxOrderAmt": "8000000",
                    },
                    "priceFilter": {"tickSize": "0.1"},
                }
            ]
        },
    }
    info = parse_instrument_info(
        payload, "BTCUSDT", base_url="https://example.test", fetched_at_utc="2026-01-01T00:00:00+00:00"
    )
    assert info["symbol"] == "BTCUSDT"
    assert info["filters"]["min_order_amt"] == "5"
    assert info["filters"]["min_order_qty"] == "0.000001"
    assert info["filters"]["tick_size"] == "0.1"
    assert info["raw_filters"]["priceFilter"]["tickSize"] == "0.1"


def test_parse_instrument_info_rejects_api_error():
    with pytest.raises(RuntimeError, match="Bybit error"):
        parse_instrument_info({"retCode": 10001, "retMsg": "bad request"})


def test_order_feasibility_for_default_sizing():
    info = {"filters": {"min_order_amt": "5"}}
    rows = order_feasibility(
        info,
        position_fraction=0.10,
        fee_rate=0.001,
        cash_values=(50.0, 100.0),
    )
    assert rows[0]["estimated_entry_notional"] < 5
    assert rows[0]["meets_min_order_amt"] is False
    assert rows[1]["estimated_entry_notional"] > 5
    assert rows[1]["meets_min_order_amt"] is True
    assert order_feasibility(None, position_fraction=0.1, fee_rate=0.001) == []
