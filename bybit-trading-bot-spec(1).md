# Bybit Trading Bot: Build Specification for Coding Agents

Compiled 23 Dec 2026. Bybit V5 API. Official docs override this file.

## 0. Rules for the agent (non-negotiable)
1. Default to **spot, no leverage** (`category=spot`, `isLeverage=0`).
2. Default to **demo or testnet**. Live trading requires `BOT_ENV=live` AND `LIVE_CONFIRM=yes`, set by the human.
3. Never request withdrawal or transfer permissions. Never hardcode, print or log secrets.
4. Never invent endpoints, parameters or error codes. Check the docs (section 14).
5. Never claim a strategy is profitable.
6. Stop and ask the human before changing risk limits or enabling live, margin or derivatives.

## 1. Legal and access check (human, before going live)
- Third-party sources report that Bybit has **no SEC Nigeria registration** and that its website was placed on a telecom block list in Feb 2024. Verify both against official sources.
- Do not build VPN or geo-block workarounds into the bot.
- API access from US or mainland China IPs returns 403. Choose the server region accordingly.
- Check Bybit's terms for your account and country.
- Keep full trade records for tax.

## 2. Scope of v1
Python, one spot pair (e.g. BTCUSDT), closed-candle strategy (1h), long or flat only, one position, one process.

## 3. Environments
| Env | REST | Private WS | Public spot WS |
|---|---|---|---|
| Testnet | https://api-testnet.bybit.com | wss://stream-testnet.bybit.com/v5/private | wss://stream-testnet.bybit.com/v5/public/spot |
| Demo | https://api-demo.bybit.com | wss://stream-demo.bybit.com/v5/private | wss://stream.bybit.com/v5/public/spot |
| Live | https://api.bybit.com | wss://stream.bybit.com/v5/private | wss://stream.bybit.com/v5/public/spot |

- Each environment needs its own keys.
- Demo uses simulated funds, supports only some endpoints, has no WebSocket order entry and keeps orders for 7 days.
- Testnet prices and liquidity are not realistic. Use it to test plumbing, not strategy.
- Some registration regions use different hostnames.

## 4. Authentication (pybit handles this)
Headers: `X-BAPI-API-KEY`, `X-BAPI-TIMESTAMP` (ms), `X-BAPI-SIGN`, `X-BAPI-RECV-WINDOW` (default 5000).

- GET payload: `timestamp + api_key + recv_window + queryString`
- POST payload: `timestamp + api_key + recv_window + jsonBodyString`
- HMAC-SHA256 as lowercase hex (RSA keys: base64). Sign exactly the bytes you send.
- Timestamp rule: `server_time - recv_window <= ts < server_time + 1000`. Keep the clock NTP-synced.

Private WebSocket auth: sign `"GET/realtime{expires}"`, then send `{"op":"auth","args":[key,expires,signature]}`.

## 5. Endpoints needed
| Purpose | Method and path |
|---|---|
| Server time | GET /v5/market/time |
| Candles | GET /v5/market/kline |
| Symbol rules | GET /v5/market/instruments-info |
| Balance | GET /v5/account/wallet-balance?accountType=UNIFIED |
| Fee rate | GET /v5/account/fee-rate |
| Place order | POST /v5/order/create |
| Amend / cancel | POST /v5/order/amend, /v5/order/cancel, /v5/order/cancel-all |
| Open orders | GET /v5/order/realtime |
| Order history | GET /v5/order/history |
| Fills | GET /v5/execution/list |

Response envelope: `{retCode, retMsg, result, retExtInfo, time}`. `retCode == 0` means success.

## 6. Orders
Required: `category, symbol, side (Buy|Sell), orderType (Limit|Market), qty` (strings).

- Limit orders need `price`. `timeInForce`: GTC, IOC, FOK, PostOnly.
- **Spot market buy `qty` is in quote currency (USDT) by default.** Always set `marketUnit` explicitly.
- Always set a unique `orderLinkId` (max 36 characters: letters, digits, `-`, `_`).
- Spot limit orders accept `takeProfit` and `stopLoss`.
- **An accepted response is not a fill.** Confirm through the private `order` and `execution` streams or REST.
- On timeout, do NOT resend blindly. Query by `orderLinkId` first.

```json
{"category":"spot","symbol":"BTCUSDT","side":"Buy","orderType":"Market",
 "qty":"20","marketUnit":"quoteCoin","orderLinkId":"sma-20261223T1400-B"}
```

### Precision
Load `instruments-info` at startup and refresh daily. Round quantity **down** to the base or quote precision, price to `tickSize`, and reject anything below the minimum quantity or amount. Use `Decimal`, never `float`. Spot buy fees are normally taken from the coin bought, so size sells from the actual balance.

## 7. WebSockets
- Send `{"op":"ping"}` every 20 s (pybit does this). Reconnect with backoff.
- Spot: at most 10 args per subscription request.
- Public: `kline.60.BTCUSDT`. Act only when `confirm` is true.
- Private: `order`, `execution`, `wallet`.
- After every reconnect, reconcile through REST.
- REST candles come newest first and include the unfinished one. Sort, then drop it.

## 8. Rate limits
- 600 HTTP requests per 5 s per IP. On "403, access too frequent", close sessions and wait at least 10 minutes.
- Per UID: spot create and cancel 20/s, amend 10/s. `retCode 10006` means too many requests.
- Read `X-Bapi-Limit-Status` and throttle well below the limits.
- At most 500 WebSocket connections per 5 minutes.

## 9. Errors
| Code | Meaning | Action |
|---|---|---|
| 10002 | Timestamp outside window | Sync clock, retry once |
| 10003 / 10004 | Bad key / bad signature | Halt |
| 10005 | Permission denied | Halt |
| 10006 | Rate limited | Back off |
| Other non-zero | See error docs | Log, do not retry orders blindly |

## 10. Architecture
```
bot/
  config.py      # env + validation
  exchange.py    # only module that imports pybit
  marketdata.py  # candles, streams
  strategy.py    # pure: candles -> target position
  risk.py        # veto and sizing
  execution.py   # idempotent orders, reconciliation
  store.py       # SQLite: orders, fills, state
  backtest.py
  main.py
tests/
```
Flow: closed candle -> strategy -> risk -> execution -> store. Exchange balances are the source of truth.

## 11. Risk controls (configurable)
- Max order: 20 USDT. Max position: 50 USDT.
- Daily loss limit: 5 USDT, then halt until a human resets.
- Kill switch: a `STOP` file cancels open orders and blocks new ones. It does not auto-sell.
- Halt on stale data (over 2 candle intervals), balance mismatch or 3 consecutive order errors.
- Log every decision with its reason.

## 12. Strategy and backtest
Baseline to test the system, not a money maker: buy when SMA(20) closes above SMA(50), sell when it crosses below.

- Signal on closed candle, fill at next open.
- Include fees (section 12a) and slippage.
- Split in-sample and out-of-sample. Do not tune on the test set.
- Report return, max drawdown, trade count and **buy-and-hold comparison**.

## 12a. Fees (status as of 23 Dec 2026)
- Account tier: **Non-VIP**, identity verified (account screenshot).
- Published Non-VIP rate, standard crypto spot pairs: 10 bps maker / 10 bps taker. Rates can vary by region.
- **Account-specific BTCUSDT rate: not yet confirmed.** Verify with a read-only live key: `session.get_fee_rates(category="spot", symbol="BTCUSDT")`, then record `makerFeeRate`, `takerFeeRate` and the date here.
- Backtest per side: **10 bps baseline, 15 bps stress** (20 / 30 bps round trip). Slippage and spread are extra.
- Assume no MNT discount.
- Make fee rates configurable; do not hardcode them.

## 13. Setup, security, acceptance

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install pybit python-dotenv pytest
```

```env
BOT_ENV=demo
BYBIT_API_KEY=
BYBIT_API_SECRET=
LIVE_CONFIRM=no
```

```python
from pybit.unified_trading import HTTP

session = HTTP(demo=True, api_key=KEY, api_secret=SECRET)
print(session.get_wallet_balance(accountType="UNIFIED"))
```

Security: `.env` in `.gitignore`, spot-trade permission only, IP allowlist, separate sub-account, 2FA, pinned dependencies.

**Build order:** config -> exchange wrapper -> data -> strategy and backtest -> risk -> execution -> streams -> Docker.

**Done when:**
- [ ] Unit tests pass for rounding, risk limits, signals and duplicate prevention
- [ ] Restart mid-order creates no duplicate
- [ ] Disconnect test reconciles correctly
- [ ] Kill switch works
- [ ] Secrets absent from logs and git history
- [ ] 14 days on demo with no unexplained order or balance difference

## 14. Official references
- Guide and auth: https://bybit-exchange.github.io/docs/v5/guide
- Orders: https://bybit-exchange.github.io/docs/v5/order/create-order
- WebSocket: https://bybit-exchange.github.io/docs/v5/ws/connect
- Rate limits: https://bybit-exchange.github.io/docs/v5/rate-limit
- Demo: https://bybit-exchange.github.io/docs/v5/demo
- Errors: https://bybit-exchange.github.io/docs/v5/error
- Changelog: https://bybit-exchange.github.io/docs/changelog/v5
- Python SDK: https://github.com/bybit-exchange/pybit
