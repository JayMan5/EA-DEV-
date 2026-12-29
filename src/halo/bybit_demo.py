"""Bybit Demo Trading adapter for Phase 2 paper trading.

Only the official Bybit v5 demo host (``https://api-demo.bybit.com``) is
allowed. API keys are read from environment variables and are never stored in
the repository or state files. No mainnet/live endpoint is supported here.
"""

from __future__ import annotations

import os
from decimal import Decimal, InvalidOperation
from typing import Any

from .paper import PaperError

DEMO_BASE_URL = "https://api-demo.bybit.com"
ENV_API_KEY = "BYBIT_DEMO_API_KEY"
ENV_API_SECRET = "BYBIT_DEMO_API_SECRET"


def _unwrap(response: Any, *, method: str) -> dict[str, Any]:
    if not isinstance(response, dict):
        raise PaperError(f"Bybit demo API {method} returned a non-object response")
    ret_code = response.get("retCode")
    if ret_code not in (None, 0):
        raise PaperError(
            f"Bybit demo API {method} error {ret_code}: {response.get('retMsg', 'unknown error')}"
        )
    result = response.get("result") or {}
    if not isinstance(result, dict):
        raise PaperError(f"Bybit demo API {method} result is not an object")
    return result


def _rows(result: dict[str, Any], *, method: str) -> list[dict[str, Any]]:
    rows = result.get("list")
    if rows is None:
        return []
    if not isinstance(rows, list):
        raise PaperError(f"Bybit demo API {method} result.list is not a list")
    return [row for row in rows if isinstance(row, dict)]


class BybitDemoClient:
    """Thin fail-closed wrapper around pybit's v5 HTTP client in demo mode."""

    def __init__(
        self,
        *,
        api_key: str,
        api_secret: str,
        symbol: str = "BTCUSDT",
        session: Any | None = None,
    ) -> None:
        if not api_key or not api_secret:
            raise PaperError("Demo API key and secret are required")
        self.symbol = symbol
        if session is None:
            try:
                from pybit.unified_trading import HTTP
            except ImportError as exc:  # pragma: no cover - dependency is declared
                raise PaperError(
                    "pybit is required for demo trading; install with `pip install -e .`"
                ) from exc
            session = HTTP(
                demo=True,
                api_key=api_key,
                api_secret=api_secret,
                timeout=15,
                log_requests=False,
            )
        endpoint = str(getattr(session, "endpoint", "")).rstrip("/")
        if endpoint != DEMO_BASE_URL:
            raise PaperError(
                f"Refusing non-demo endpoint {endpoint!r}; only {DEMO_BASE_URL} is allowed"
            )
        self.session = session

    @classmethod
    def from_env(cls, *, symbol: str = "BTCUSDT") -> "BybitDemoClient":
        api_key = os.environ.get(ENV_API_KEY, "")
        api_secret = os.environ.get(ENV_API_SECRET, "")
        if not api_key or not api_secret:
            raise PaperError(
                f"Missing demo credentials. Set {ENV_API_KEY} and {ENV_API_SECRET} "
                "in the environment; never put them in files or the repo."
            )
        return cls(api_key=api_key, api_secret=api_secret, symbol=symbol)

    def _call(self, method_name: str, **params: Any) -> dict[str, Any]:
        method = getattr(self.session, method_name, None)
        if method is None:
            raise PaperError(f"pybit session does not provide {method_name}")
        try:
            response = method(**params)
        except Exception as exc:
            raise PaperError(
                f"Bybit demo API {method_name} failed: {type(exc).__name__}: {exc}"
            ) from exc
        return _unwrap(response, method=method_name)

    def _paged(self, method_name: str, **params: Any) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        cursor: str | None = None
        for _ in range(10):
            page_params = dict(params)
            if cursor:
                page_params["cursor"] = cursor
            result = self._call(method_name, **page_params)
            rows.extend(_rows(result, method=method_name))
            next_cursor = result.get("nextPageCursor")
            if not next_cursor:
                return rows
            cursor = str(next_cursor)
        raise PaperError(f"Bybit demo API {method_name} pagination exceeded 10 pages")

    def get_fee_rates(self) -> dict[str, Any]:
        result = self._call("get_fee_rates", category="spot", symbol=self.symbol)
        rows = _rows(result, method="get_fee_rates")
        row = next((item for item in rows if item.get("symbol") == self.symbol), None)
        if row is None:
            raise PaperError(f"No demo spot fee rates returned for {self.symbol}")
        try:
            maker = float(row.get("makerFeeRate", "0"))
            taker = float(row.get("takerFeeRate", "0"))
        except (TypeError, ValueError) as exc:
            raise PaperError("Invalid fee rate response from Bybit demo API") from exc
        return {
            "symbol": self.symbol,
            "maker_fee_rate": maker,
            "taker_fee_rate": taker,
            "raw": row,
        }

    def get_available_balances(self) -> dict[str, float]:
        result = self._call(
            "get_wallet_balance",
            accountType="UNIFIED",
            coin="USDT,BTC",
        )
        rows = _rows(result, method="get_wallet_balance")
        balances: dict[str, float] = {"USDT": 0.0, "BTC": 0.0}
        if rows:
            for coin_info in rows[0].get("coin") or []:
                if not isinstance(coin_info, dict):
                    continue
                coin = str(coin_info.get("coin") or "").upper()
                if not coin:
                    continue
                try:
                    wallet = Decimal(str(coin_info.get("walletBalance") or "0"))
                    locked = Decimal(str(coin_info.get("locked") or "0"))
                except InvalidOperation as exc:
                    raise PaperError(f"Invalid wallet balance for {coin}") from exc
                available = max(Decimal("0"), wallet - locked)
                balances[coin] = float(available)
        return balances

    def get_open_orders(self) -> list[dict[str, Any]]:
        return self._paged(
            "get_open_orders", category="spot", symbol=self.symbol, limit=50
        )

    def get_order_status(self, order_link_id: str) -> dict[str, Any] | None:
        for row in self.get_open_orders():
            if row.get("orderLinkId") == order_link_id:
                return row

        history_rows = self._paged(
            "get_order_history",
            category="spot",
            symbol=self.symbol,
            orderLinkId=order_link_id,
            limit=50,
        )
        for row in history_rows:
            if row.get("orderLinkId") == order_link_id:
                return row

        # Bybit's Dec 2026 history rule excludes cancelled/rejected/deactivated
        # orders when orderStatus is omitted. Query them explicitly so a failed
        # order is surfaced as a failure instead of being mistaken for missing.
        terminal_rows = self._paged(
            "get_order_history",
            category="spot",
            symbol=self.symbol,
            orderLinkId=order_link_id,
            orderStatus="Cancelled,Rejected,Deactivated",
            limit=50,
        )
        for row in terminal_rows:
            if row.get("orderLinkId") == order_link_id:
                return row
        return None

    def place_spot_market_order(
        self, *, side: str, qty_str: str, order_link_id: str
    ) -> dict[str, Any]:
        if side not in {"Buy", "Sell"}:
            raise PaperError(f"Unsupported spot order side: {side!r}")
        try:
            qty = Decimal(str(qty_str))
        except InvalidOperation as exc:
            raise PaperError(f"Invalid order quantity: {qty_str!r}") from exc
        if qty <= 0:
            raise PaperError("Order quantity must be positive")
        if not order_link_id or len(order_link_id) > 36:
            raise PaperError("order_link_id must be 1-36 characters")
        return self._call(
            "place_order",
            category="spot",
            symbol=self.symbol,
            side=side,
            orderType="Market",
            qty=str(qty_str),
            marketUnit="baseCoin",
            timeInForce="IOC",
            orderLinkId=order_link_id,
            isLeverage=0,
            orderFilter="Order",
        )

    def get_executions(self, order_link_id: str) -> list[dict[str, Any]]:
        rows = self._paged(
            "get_executions",
            category="spot",
            symbol=self.symbol,
            orderLinkId=order_link_id,
            limit=100,
        )
        return [row for row in rows if row.get("orderLinkId") == order_link_id]
