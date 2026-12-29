import pytest

from halo.bybit_demo import (
    ENV_API_KEY,
    ENV_API_SECRET,
    BybitDemoClient,
)
from halo.paper import PaperError


def ok(result):
    return {"retCode": 0, "retMsg": "OK", "result": result}


class FakeSession:
    def __init__(self, responses=None, *, endpoint="https://api-demo.bybit.com"):
        self.endpoint = endpoint
        self.responses = {key: list(value) for key, value in (responses or {}).items()}
        self.calls = []

    def _next(self, name, kwargs):
        self.calls.append((name, kwargs))
        queue = self.responses.get(name)
        if not queue:
            raise AssertionError(f"Unexpected call to {name}: {kwargs}")
        item = queue.pop(0)
        if callable(item):
            return item(kwargs)
        return item

    def place_order(self, **kwargs):
        return self._next("place_order", kwargs)

    def get_open_orders(self, **kwargs):
        return self._next("get_open_orders", kwargs)

    def get_order_history(self, **kwargs):
        return self._next("get_order_history", kwargs)

    def get_executions(self, **kwargs):
        return self._next("get_executions", kwargs)

    def get_wallet_balance(self, **kwargs):
        return self._next("get_wallet_balance", kwargs)

    def get_fee_rates(self, **kwargs):
        return self._next("get_fee_rates", kwargs)


def make_client(session):
    return BybitDemoClient(api_key="demo-key", api_secret="demo-secret", session=session)


def test_client_refuses_live_endpoint_and_missing_env(monkeypatch):
    live = FakeSession(endpoint="https://api.bybit.com")
    with pytest.raises(PaperError, match="Refusing non-demo endpoint"):
        make_client(live)

    monkeypatch.delenv(ENV_API_KEY, raising=False)
    monkeypatch.delenv(ENV_API_SECRET, raising=False)
    with pytest.raises(PaperError, match="Missing demo credentials"):
        BybitDemoClient.from_env()


def test_fee_rates_balances_and_open_order_pagination():
    session = FakeSession(
        {
            "get_fee_rates": [
                ok(
                    {
                        "list": [
                            {
                                "symbol": "BTCUSDT",
                                "makerFeeRate": "0.001",
                                "takerFeeRate": "0.0012",
                            }
                        ]
                    }
                )
            ],
            "get_wallet_balance": [
                ok(
                    {
                        "list": [
                            {
                                "coin": [
                                    {
                                        "coin": "USDT",
                                        "walletBalance": "1000",
                                        "locked": "10",
                                    },
                                    {
                                        "coin": "BTC",
                                        "walletBalance": "0.5",
                                        "locked": "0.1",
                                    },
                                ]
                            }
                        ]
                    }
                )
            ],
            "get_open_orders": [
                ok(
                    {
                        "list": [{"orderLinkId": "first"}],
                        "nextPageCursor": "page-2",
                    }
                ),
                ok({"list": [{"orderLinkId": "second"}], "nextPageCursor": ""}),
            ],
        }
    )
    client = make_client(session)

    fees = client.get_fee_rates()
    assert fees["maker_fee_rate"] == pytest.approx(0.001)
    assert fees["taker_fee_rate"] == pytest.approx(0.0012)
    assert session.calls[0] == (
        "get_fee_rates",
        {"category": "spot", "symbol": "BTCUSDT"},
    )

    balances = client.get_available_balances()
    assert balances["USDT"] == pytest.approx(990.0)
    assert balances["BTC"] == pytest.approx(0.4)
    assert session.calls[1][1] == {
        "accountType": "UNIFIED",
        "coin": "USDT,BTC",
    }

    orders = client.get_open_orders()
    assert [row["orderLinkId"] for row in orders] == ["first", "second"]
    assert "cursor" not in session.calls[2][1]
    assert session.calls[3][1]["cursor"] == "page-2"


def test_order_status_queries_open_history_and_terminal_status():
    open_session = FakeSession(
        {"get_open_orders": [ok({"list": [{"orderLinkId": "target"}]})]}
    )
    assert make_client(open_session).get_order_status("target")["orderLinkId"] == "target"
    assert [call[0] for call in open_session.calls] == ["get_open_orders"]

    session = FakeSession(
        {
            "get_open_orders": [ok({"list": []})],
            "get_order_history": [
                ok({"list": []}),
                ok(
                    {
                        "list": [
                            {
                                "orderLinkId": "target",
                                "orderStatus": "Rejected",
                                "rejectReason": "bad",
                            }
                        ]
                    }
                ),
            ],
        }
    )
    row = make_client(session).get_order_status("target")
    assert row is not None
    assert row["orderStatus"] == "Rejected"
    assert session.calls[1][0] == "get_order_history"
    assert "orderStatus" not in session.calls[1][1]
    assert session.calls[2][1]["orderStatus"] == "Cancelled,Rejected,Deactivated"


def test_place_order_uses_spot_base_coin_market_order_and_executions_filter():
    session = FakeSession(
        {
            "place_order": [ok({"orderId": "abc", "orderLinkId": "halo-test"})],
            "get_executions": [
                ok(
                    {
                        "list": [
                            {"orderLinkId": "other", "execQty": "1"},
                            {"orderLinkId": "halo-test", "execQty": "0.000099"},
                        ]
                    }
                )
            ],
        }
    )
    client = make_client(session)

    client.place_spot_market_order(
        side="Buy", qty_str="0.000099", order_link_id="halo-test"
    )
    name, params = session.calls[0]
    assert name == "place_order"
    assert params["category"] == "spot"
    assert params["symbol"] == "BTCUSDT"
    assert params["side"] == "Buy"
    assert params["orderType"] == "Market"
    assert params["qty"] == "0.000099"
    assert params["marketUnit"] == "baseCoin"
    assert params["timeInForce"] == "IOC"
    assert params["orderLinkId"] == "halo-test"
    assert params["isLeverage"] == 0

    with pytest.raises(PaperError, match="Unsupported spot order side"):
        client.place_spot_market_order(
            side="Short", qty_str="0.000099", order_link_id="halo-test"
        )
    with pytest.raises(PaperError, match="Order quantity must be positive"):
        client.place_spot_market_order(
            side="Buy", qty_str="0", order_link_id="halo-test"
        )

    executions = client.get_executions("halo-test")
    assert len(executions) == 1
    assert executions[0]["orderLinkId"] == "halo-test"


def test_api_error_and_missing_fee_symbol_fail_closed():
    error_session = FakeSession(
        {"get_fee_rates": [{"retCode": 10001, "retMsg": "bad key", "result": {}}]}
    )
    with pytest.raises(PaperError, match="error 10001: bad key"):
        make_client(error_session).get_fee_rates()

    missing_session = FakeSession(
        {
            "get_fee_rates": [
                ok(
                    {
                        "list": [
                            {
                                "symbol": "ETHUSDT",
                                "makerFeeRate": "0.001",
                                "takerFeeRate": "0.001",
                            }
                        ]
                    }
                )
            ]
        }
    )
    with pytest.raises(PaperError, match="No demo spot fee rates"):
        make_client(missing_session).get_fee_rates()
