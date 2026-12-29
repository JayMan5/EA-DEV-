# Phase 0 verification checklist

Public filters can be checked without keys. Account eligibility, fee tier,
demo access, and key safety require the user's live Bybit account and are
intentionally not automated here. Do not use a VPN or restriction workaround.

## Public endpoint checks completed

- **Source:** `bybit_v5_public_instruments_info` via `https://api.bytick.com`
- **Fetched (UTC):** 2026-12-23T00:43:24+00:00
- **Symbol / status:** `BTCUSDT` / `Trading`
- **`lotSizeFilter.minOrderAmt` (USDT):** 5
- **`lotSizeFilter.minOrderQty` (BTC):** 0.000001
- **`lotSizeFilter.basePrecision`:** 0.000001
- **`lotSizeFilter.quotePrecision`:** 0.0000001
- **`priceFilter.tickSize` (USDT):** 0.1

### Baseline order-size check against public filters

| Starting cash | Position fraction | Budget incl. entry fee | Est. entry notional | Min order amount | Meets minimum? |
|---:|---:|---:|---:|---:|:---:|
| $50.00 | 10.0% | $5.000 | $4.995 | $5.00 | NO |
| $100.00 | 10.0% | $10.000 | $9.990 | $5.00 | yes |

With this sizing, a $50 account's fee-inclusive entry budget produces an estimated entry notional of $4.995, just below the 5.00 USDT public minimum. A $100 account clears it. This is an estimate; confirm the live order check and rounding with the account's actual fee tier.

## Public documentation and reachability checks (no keys used)

- **Mainnet REST hosts:** Bybit v5 docs list `https://api.bybit.com` and `https://api.bytick.com` as mainnet endpoints. During this verification run, `api.bytick.com` served public data while `api.bybit.com` did not resolve in this environment.
- **Demo Trading Service:** Bybit v5 docs confirm demo trading uses an independent demo account and REST host `https://api-demo.bybit.com`, created by switching a mainnet account to Demo Trading and generating a separate demo key (`https://bybit-exchange.github.io/docs/v5/demo`).
- **Fee tier:** `GET /v5/account/fee-rate?category=spot&symbol=BTCUSDT` returns `takerFeeRate` and `makerFeeRate`, but requires authenticated account access (`https://bybit-exchange.github.io/docs/v5/account/fee-rate`). It was not called in this research phase.
- **Sandbox limit:** `api-demo.bybit.com` did not resolve from this environment, so demo-account access and demo order checks must be verified from the user's own network and account.

## Account and user checks

- [x] User confirmed Bybit access from Nigeria works directly (no VPN).
- [x] User confirmed Demo Trading access works and authorized Phase 2 paper-only validation against the Bybit demo API.
- [x] User explicitly accepts the conditional paper-only verdict (`CONDITIONAL_PAPER_ONLY`, not live-ready).
- [ ] Record the account's actual spot fee tier (maker/taker) for `BTCUSDT` and compare it with the 10 bps baseline / 15 bps stress assumptions. The build spec reports Non-VIP published spot rates of 10 bps maker / 10 bps taker, but the account-specific `BTCUSDT` rate is still unconfirmed; baseline assumptions remain in force until then.
- [ ] Complete the account-level demo order check on the first paper execution: confirm `minOrderAmt`, base precision, price tick, and record the rounded quantity/price.
- [x] User accepted demo/paper key policy: separate demo keys, trade-only (withdrawals disabled), IP-whitelisted, and stored only in environment variables outside the repo.
- [x] User accepted responsibility for confirming tax/regulatory treatment for crypto trading in Nigeria with a qualified adviser.

Paper-only demo trading may start once demo credentials are present in the environment (`BYBIT_DEMO_API_KEY` / `BYBIT_DEMO_API_SECRET`). Live trading remains prohibited: no live keys, mainnet private endpoints, or real orders.
