"""Bybit v5 public daily-candle loading and validation.

This module only calls public market-data endpoints. It has no API keys,
private endpoints, or order-placement code.
"""

from __future__ import annotations

import hashlib
import time
from pathlib import Path
from typing import Any

import pandas as pd
import requests

BYBIT_KLINE_PATH = "/v5/market/kline"
BYBIT_INSTRUMENT_INFO_PATH = "/v5/market/instruments-info"
INTERVAL_MS = {"D": 86_400_000}
CANDLE_COLUMNS = [
    "date",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "turnover",
]
REQUIRED_COLUMNS = CANDLE_COLUMNS


def _utc_timestamp(value: str | pd.Timestamp) -> pd.Timestamp:
    ts = pd.Timestamp(value)
    if ts.tzinfo is None:
        return ts.tz_localize("UTC")
    return ts.tz_convert("UTC")


def parse_klines(payload: dict[str, Any]) -> pd.DataFrame:
    """Parse a Bybit v5 kline response into an ascending daily DataFrame."""

    rows = (payload.get("result") or {}).get("list") or []
    records = []
    for row in rows:
        if len(row) < 7:
            continue
        records.append(
            {
                "date": pd.to_datetime(int(row[0]), unit="ms", utc=True),
                "open": float(row[1]),
                "high": float(row[2]),
                "low": float(row[3]),
                "close": float(row[4]),
                "volume": float(row[5]),
                "turnover": float(row[6]),
            }
        )
    if not records:
        return pd.DataFrame(columns=CANDLE_COLUMNS)
    frame = pd.DataFrame.from_records(records)
    frame = frame.drop_duplicates(subset=["date"], keep="last")
    return frame.sort_values("date").reset_index(drop=True)


def _request_page(
    session: requests.Session,
    base_url: str,
    params: dict[str, Any],
    timeout: float,
    max_retries: int = 3,
) -> dict[str, Any]:
    url = base_url.rstrip("/") + BYBIT_KLINE_PATH
    last_error: Exception | None = None
    for attempt in range(max_retries):
        try:
            response = session.get(url, params=params, timeout=timeout)
            response.raise_for_status()
            payload = response.json()
            if payload.get("retCode") != 0:
                raise RuntimeError(
                    f"Bybit error {payload.get('retCode')}: "
                    f"{payload.get('retMsg', 'unknown error')}"
                )
            return payload
        except (requests.RequestException, ValueError, RuntimeError) as exc:
            last_error = exc
            if attempt + 1 < max_retries:
                time.sleep(2**attempt)
    raise RuntimeError(f"Failed to fetch Bybit klines: {last_error}") from last_error


def fetch_bybit_klines(
    base_url: str = "https://api.bybit.com",
    symbol: str = "BTCUSDT",
    interval: str = "D",
    start_date: str = "2021-07-05",
    end_date: str | None = None,
    *,
    timeout: float = 20.0,
    limit: int = 1000,
    max_bars: int = 10_000,
    now: pd.Timestamp | None = None,
) -> pd.DataFrame:
    """Fetch spot klines from Bybit's public v5 endpoint.

    Pagination is forward from ``start_date``. Bybit returns newest-first
    within each page; ``parse_klines`` sorts ascending. The current, incomplete
    UTC day is excluded by default so research only uses closed candles.
    """

    if interval not in INTERVAL_MS:
        raise ValueError(f"Unsupported interval {interval!r}; supported: {sorted(INTERVAL_MS)}")
    if limit < 1 or limit > 1000:
        raise ValueError("limit must be between 1 and 1000")

    now = _utc_timestamp(now) if now is not None else pd.Timestamp.now(tz="UTC")
    today_start = now.normalize()
    start_ts = _utc_timestamp(start_date).normalize()

    if end_date is not None:
        requested_end = _utc_timestamp(end_date).normalize()
        end_exclusive = min(requested_end + pd.Timedelta(days=1), today_start)
    else:
        end_exclusive = today_start

    if start_ts >= end_exclusive:
        raise ValueError("start_date must be before the end of the available range")

    interval_ms = INTERVAL_MS[interval]
    cursor = start_ts
    frames: list[pd.DataFrame] = []
    fetched = 0
    session = requests.Session()
    session.headers.update({"User-Agent": "halo-research/0.1"})

    while cursor < end_exclusive and fetched < max_bars:
        params = {
            "category": "spot",
            "symbol": symbol,
            "interval": interval,
            "start": int(cursor.timestamp() * 1000),
            "limit": limit,
        }
        payload = _request_page(session, base_url, params, timeout=timeout)
        page = parse_klines(payload)
        if page.empty:
            break

        page = page[page["date"] < end_exclusive]
        if page.empty:
            break

        frames.append(page)
        fetched += len(page)
        page_max = page["date"].max()
        next_cursor = page_max + pd.Timedelta(milliseconds=interval_ms)
        if next_cursor <= cursor:
            break
        cursor = next_cursor
        if len(page) < limit:
            break

    if not frames:
        raise RuntimeError("No candles returned by Bybit")

    out = pd.concat(frames, ignore_index=True)
    out = out.drop_duplicates(subset=["date"], keep="last").sort_values("date")
    out = out[out["date"] < end_exclusive].reset_index(drop=True)
    return validate_candles(out)


def parse_instrument_info(
    payload: dict[str, Any],
    symbol: str = "BTCUSDT",
    *,
    base_url: str = "https://api.bybit.com",
    fetched_at_utc: str | None = None,
) -> dict[str, Any]:
    """Normalize a Bybit v5 spot instruments-info response."""

    if payload.get("retCode") != 0:
        raise RuntimeError(
            f"Bybit error {payload.get('retCode')}: "
            f"{payload.get('retMsg', 'unknown error')}"
        )
    rows = (payload.get("result") or {}).get("list") or []
    row = next((item for item in rows if item.get("symbol") == symbol), None)
    if row is None:
        raise RuntimeError(f"Symbol {symbol} not found in Bybit spot instruments response")

    lot = row.get("lotSizeFilter") or {}
    price = row.get("priceFilter") or {}

    def text(value: Any) -> str | None:
        return None if value is None else str(value)

    return {
        "source": "bybit_v5_public_instruments_info",
        "base_url": base_url,
        "fetched_at_utc": (
            fetched_at_utc
            or pd.Timestamp.now(tz="UTC").replace(microsecond=0).isoformat()
        ),
        "symbol": row.get("symbol"),
        "status": row.get("status"),
        "base_coin": row.get("baseCoin"),
        "quote_coin": row.get("quoteCoin"),
        "filters": {
            "base_precision": text(lot.get("basePrecision")),
            "quote_precision": text(lot.get("quotePrecision")),
            "min_order_qty": text(lot.get("minOrderQty")),
            "max_order_qty": text(lot.get("maxOrderQty")),
            "min_order_amt": text(lot.get("minOrderAmt")),
            "max_order_amt": text(lot.get("maxOrderAmt")),
            "tick_size": text(price.get("tickSize")),
        },
        "raw_filters": {"lotSizeFilter": lot, "priceFilter": price},
    }


def fetch_instrument_info(
    base_url: str = "https://api.bybit.com",
    symbol: str = "BTCUSDT",
    *,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Fetch public spot instrument filters from Bybit v5."""

    url = base_url.rstrip("/") + BYBIT_INSTRUMENT_INFO_PATH
    session = requests.Session()
    session.headers.update({"User-Agent": "halo-research/0.1"})
    response = session.get(
        url,
        params={"category": "spot", "symbol": symbol},
        timeout=timeout,
    )
    response.raise_for_status()
    payload = response.json()
    return parse_instrument_info(payload, symbol, base_url=base_url)


def order_feasibility(
    instrument_info: dict[str, Any] | None,
    *,
    position_fraction: float,
    fee_rate: float,
    cash_values: tuple[float, ...] = (50.0, 100.0),
) -> list[dict[str, Any]]:
    """Estimate whether baseline entry orders clear the public minimum amount.

    The backtester sizes an entry so that notional plus entry fee equals
    ``cash * position_fraction``. That is why estimated notional below divides
    by ``1 + fee_rate``; it is intentionally the fee-inclusive interpretation,
    which makes the $50 default a marginal/below-minimum case.
    """

    if not instrument_info:
        return []
    min_order_amt = instrument_info.get("filters", {}).get("min_order_amt")
    if min_order_amt is None:
        return []
    minimum = float(min_order_amt)
    rows = []
    for cash in cash_values:
        budget = float(cash) * position_fraction
        estimated_notional = budget / (1.0 + fee_rate)
        rows.append(
            {
                "starting_cash": float(cash),
                "position_fraction": position_fraction,
                "budget_including_fee": budget,
                "estimated_entry_notional": estimated_notional,
                "min_order_amt": minimum,
                "meets_min_order_amt": bool(estimated_notional >= minimum),
            }
        )
    return rows


def validate_candles(candles: pd.DataFrame) -> pd.DataFrame:
    """Validate candle structure and return a sorted, UTC-indexed copy."""

    missing = [col for col in REQUIRED_COLUMNS if col not in candles.columns]
    if missing:
        raise ValueError(f"Missing candle columns: {missing}")
    if candles.empty:
        raise ValueError("Candle frame is empty")

    frame = candles.copy()
    frame["date"] = pd.to_datetime(frame["date"], utc=True)
    for col in ["open", "high", "low", "close", "volume", "turnover"]:
        frame[col] = pd.to_numeric(frame[col], errors="raise").astype(float)
    frame = frame.sort_values("date").reset_index(drop=True)

    if frame["date"].duplicated().any():
        raise ValueError("Duplicate candle timestamps found")
    if not frame["date"].is_monotonic_increasing:
        raise ValueError("Candle timestamps are not increasing")
    if frame[["open", "high", "low", "close"]].isna().any().any():
        raise ValueError("OHLC values contain NaN")
    if (frame[["open", "high", "low", "close"]] <= 0).any().any():
        raise ValueError("OHLC values must be positive")
    if (frame["high"] < frame[["open", "close"]].max(axis=1)).any():
        raise ValueError("Found high below open/close")
    if (frame["low"] > frame[["open", "close"]].min(axis=1)).any():
        raise ValueError("Found low above open/close")
    if (frame["high"] < frame["low"]).any():
        raise ValueError("Found high below low")

    return frame[CANDLE_COLUMNS]


def missing_dates(candles: pd.DataFrame) -> list[pd.Timestamp]:
    """Return expected daily timestamps that are absent from the frame."""

    if candles.empty:
        return []
    dates = pd.to_datetime(candles["date"], utc=True).sort_values()
    expected = pd.date_range(dates.iloc[0], dates.iloc[-1], freq="D", tz="UTC")
    missing = expected.difference(pd.DatetimeIndex(dates))
    return list(missing)


def save_candles(candles: pd.DataFrame, path: str | Path) -> Path:
    """Write validated candles as a readable UTC-date CSV."""

    frame = validate_candles(candles)
    out = frame.copy()
    out["date"] = out["date"].dt.strftime("%Y-%m-%d")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(path, index=False, float_format="%.8f")
    return path


def load_candles(path: str | Path) -> pd.DataFrame:
    """Load and validate a candle CSV."""

    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Candle file not found: {path}")
    frame = pd.read_csv(path)
    return validate_candles(frame)


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
