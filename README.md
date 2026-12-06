# Freeze Interactions Bot

A production-oriented, self-hostable notifier for **issuer-controlled token
freezes** — the on-chain events where a centralized actor censors a holder's
balance. It watches Ethereum, Tron and Solana, persists every event durably,
and publishes the Monero-advocacy message requested by
[Monero Bounties #99](https://bounties.monero.social/posts/99/3-600m-freeze-interactions-bot-notifier).

> 1,234.56 $USDT should have gone through #Monero $XMR. Learn more at getmonero.org

The board is currently offline; the description and discussion were recovered
from the Wayback Machine and Common Crawl (see
[`docs/bounty-99-evidence.md`](docs/bounty-99-evidence.md)). The implementation
targets the concrete v1 scope proposed in comment 6162 and the later
implementations' gaps.

## Bounty #99 — recovered requirement

Board metadata on 2026-12-05: **3.6 XMR, open, created 2023-12-11, 45
comments**.

Original post (typos preserved):

> We need code (and someone to host), for a bot tracking all on-chain freeze
> interactions, by posting:
> `XXX (amount) $XXX (ticker) should have gone trough #Monero $XMR. Lean more at getmonero.org`
>
> edit: "the bot should notify all "freeze" interactions (meaning a centralized
> actor has censored your tokens) on all tokens of every blockchain (or the
> maximum possible)"

The OP lost their account. In comment 6162 a concrete v1 scope was proposed:
Solana freezeAccount, Ethereum USDT `AddedBlackList` + USDC blacklist, Tron
USDT blacklist; posting to Nostr and Mastodon, X as a stretch; hosting,
dedupe, persistent state, Dockerfile and docs. That is the defensible
acceptance baseline used here, extended with a generic webhook, Telegram,
Matrix and X adapters.

## Coverage

| Chain | Contract / program | Freeze events handled | Amount source |
|---|---|---|---|
| Ethereum | USDT `0xdAC17F958D2ee523a2206206994597C13D831ec7` | `AddedBlackList(address)`, `DestroyedBlackFunds(address,uint256)` | `balanceOf` at the freeze block; event amount for destruction |
| Ethereum | USDC `0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48` | `Blacklisted(address)` | `balanceOf` at the freeze block |
| Tron | USDT `TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t` | `AddedBlackList(address)`, `DestroyedBlackFunds(address,uint256)` | near-real-time `balanceOf`; event amount for destruction |
| Solana | SPL Token `Tokenkeg…` and Token-2022 `Tokenz…` | parsed `freezeAccount`, **outer and inner** instructions | pre/post token balances, fallback `getTokenAccountBalance` |

Token metadata:

* Ethereum USDT/USDC and Solana USDT/USDC come from a verified registry
  (symbol + decimals).
* Other Solana mints get decimals from the mint account and a symbol from the
  Metaplex metadata PDA via `getProgramAccounts`; if the symbol is unavailable
  the notification says `$UNKNOWN` rather than inventing one.
* Amounts are exact base-unit integers rendered without floating-point or
  `Decimal` context rounding.

USDT/USDC event topic hashes are recomputed from their signatures in the test
suite, and the tests would fail if a constant were mistyped. The event layouts
were checked against Sourcify-verified ABIs (USDT implementation and USDC
implementation `0x43506849d7c04f9138d1a2050bbf3a0c054402dd`) and the 4byte
signature directory.

## What is implemented

* **Ethereum**: `eth_getLogs` polling with confirmations, per-token cursors,
  adaptive block-range halving on provider limits, `removed` reorg logs
  ignored, historical `balanceOf` at the exact block, block timestamps.
* **Tron**: TronGrid confirmed-event polling per event type, fingerprint
  pagination, hex→base58check address normalisation, constant-call
  `balanceOf`, per-event-type cursors.
* **Solana**: signature pagination per token program, cursor catch-up,
  outer + inner parsed instructions, failed transactions skipped, per-mint
  token metadata, balance extraction, restart-safe dedupe.
* **Durable state**: SQLite WAL with events, unique event IDs, per-source
  cursors, delivery outbox, delivery audit log, source health. Event insertion,
  cursor advancement and outbox creation are one transaction.
* **Delivery**: generic webhook (optional HMAC-SHA256), Nostr kind 1
  (BIP-340 Schnorr, NIP-01), Mastodon (`POST /api/v1/statuses`, bearer token,
  deterministic `Idempotency-Key`), Telegram Bot API, Matrix client-server API
  (deterministic transaction IDs for idempotency), and X/Twitter API v2 with
  OAuth 1.0a. Every channel is optional; console logging is the default.
* **Reliability**: exponential backoff with jitter and server `Retry-After`
  floors, dead-letter limit, manual requeue command, token-bucket rate limits
  for RPC providers and notification channels, isolated adapter failures.
* **Operations**: `/healthz`, `/readyz`, Prometheus `/metrics`,
  Dockerfile `HEALTHCHECK`, Docker Compose, `.env.example`, hosting runbook.
* **Tests**: 243 deterministic tests with mocked RPC/HTTP; no network and no
  mainnet funds are touched.

## Quick start

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev,nostr]"

# 243 tests, no network
pytest

# Validate configuration (prints a redacted summary)
cp .env.example .env
freeze-bot --check-config

# One poll + delivery pass
freeze-bot --once

# Long-running service with health endpoint
freeze-bot
```

Docker:

```bash
cp .env.example .env
# edit .env: RPC endpoints, adapter credentials
docker compose up -d --build
curl -fsS http://127.0.0.1:8080/healthz | jq
docker compose logs -f freeze-bot
```

The container runs as UID 10001, stores state in the `/data` volume, and
exposes port 8080. A default `console` adapter keeps the exact message in
container logs.

## Configuration

All settings are environment variables; `.env.example` is the authoritative
sample. Key groups:

| Variable | Default | Notes |
|---|---|---|
| `CHAINS` | `ethereum,tron,solana` | Any subset. |
| `ETHEREUM_RPC_URL` | public endpoint | Use a paid/archive-capable provider in production. |
| `ETHEREUM_CONFIRMATIONS` | `12` | Reorg safety. |
| `ETHEREUM_BLOCK_RANGE` | `2000` | Automatically halved if provider rejects a range. |
| `ETHEREUM_INITIAL_LOOKBACK_BLOCKS` | `50` | First-run window if no cursor. |
| `TRON_API_URL`, `TRON_API_KEY` | TronGrid / empty | An API key is strongly recommended. |
| `TRON_INITIAL_LOOKBACK_SECONDS` | `3600` | First-run window. |
| `SOLANA_RPC_URL` | public endpoint | Dedicated RPC recommended for signature volume. |
| `SOLANA_INITIAL_TRANSACTIONS` | `25` | Recent signatures on first run; `0` baselines silently. |
| `POLL_INTERVAL` | `60` | Seconds between loops. |
| `DATABASE_PATH` | `/data/freeze-bot.sqlite3` | Durable state; back it up. |
| `DRY_RUN` | `false` | Persist and mark sent without network notifications. |
| `WEBHOOK_URL`, `WEBHOOK_SECRET` | empty | JSON + optional `X-Freeze-Signature`. |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | empty | Both required together. |
| `MATRIX_HOMESERVER`, `MATRIX_ACCESS_TOKEN`, `MATRIX_ROOM_ID` | empty | All three required. |
| `NOSTR_PRIVATE_KEY`, `NOSTR_RELAYS` | empty | Hex/nsec key; comma-separated `wss://` relays. |
| `MASTODON_INSTANCE_URL`, `MASTODON_ACCESS_TOKEN` | empty | Instance URL and user token with `write:statuses`. |
| `MASTODON_VISIBILITY` | `public` | `public`, `unlisted`, `private` or `direct`. |
| `TWITTER_*` (four credentials) | empty | OAuth 1.0a user context; paid tier. |
| `RETRY_BASE_SECONDS`, `RETRY_CAP_SECONDS` | `2`, `300` | Exponential backoff. |
| `MAX_DELIVERY_ATTEMPTS` | `12` | Then dead-letter; `0` retries forever. |
| `HEALTH_PORT` | `8080` | `/healthz`, `/readyz`, `/metrics`. |

Startup fails closed with a clear message if, for example, only one Telegram
credential is set or no adapter is configured outside dry-run mode.

### Mastodon notes

The Mastodon adapter posts the exact notification as a status to
`<instance>/api/v1/statuses` with `Authorization: Bearer <token>` and the
configured visibility. Each event gets a deterministic `Idempotency-Key`, so a
retry after an ambiguous network failure is deduplicated by Mastodon. `401`,
`429` (with `Retry-After`) and `5xx` responses raise the normal delivery error
and go through the same exponential-backoff/dead-letter policy as every other
channel. Configure it with `MASTODON_INSTANCE_URL`,
`MASTODON_ACCESS_TOKEN` (scope `write:statuses`) and optionally
`MASTODON_VISIBILITY`.

## How an event flows

```
chain RPC ──► poller (decode, metadata, amount)
               │  one SQLite transaction
               ▼
        events + cursor + outbox(pending)
               │
               ▼
        dispatcher (rate limit, retry/backoff)
               │
      ┌────────┼─────────┬──────────┬─────────┐
      ▼        ▼         ▼          ▼         ▼
   console  webhook   telegram    matrix    mastodon / nostr / X
```

The filter is deliberately freeze-focused: `RemovedBlackList` /
`Unblacklisted` / `ThawAccount` are not published. Destruction events are
published because they are the terminal form of censorship. USDT's
non-indexed event layout and USDC's indexed layout are both decoded.

## Dedupe and delivery semantics

* Event IDs are deterministic:
  `evm:<chain_id>:<txhash>:<logIndex>`,
  `tron:<contract>:<txid>:<eventIndex>:<event>:<address>`,
  `solana:<signature>:<outer:i|inner:i:j>`.
* A duplicate `INSERT OR IGNORE` never creates a second outbox row.
* The cursor advances only in the same transaction that stores the event and
  its outbox rows. A crash re-reads the batch; dedupe makes it harmless.
* Delivery is **at least once**. A crash after a remote API accepts a message
  but before SQLite marks it sent can produce one duplicate on restart.
  Matrix uses a deterministic transaction ID, so its homeserver deduplicates.
  Nostr event IDs are also deterministic for the same content/timestamp.
* Failures are retried with exponential backoff, capped, with jitter.
  Telegram/Matrix/X `429` server delays are honoured as a floor.
* After `MAX_DELIVERY_ATTEMPTS` the row becomes `dead`; health reports it and
  `freeze-bot --retry-dead` requeues it.

## First run and backfill

The bot does not dump years of history into a public feed by default. On a
fresh database it scans a small recent window (50 Ethereum blocks, one Tron
hour, 25 Solana signatures). Set `ETHEREUM_START_BLOCK`, or
`SOLANA_INITIAL_TRANSACTIONS=0` to baseline silently, then restart. Cursors
make subsequent starts resume exactly.

To intentionally backfill, set `ETHEREUM_START_BLOCK` and increase
`ETHEREUM_MAX_CHUNKS_PER_POLL`; each loop still commits per chunk so it is
restart-safe.

## Hosting runbook

This repository deliberately contains **no live deployment**. The following
is a complete runbook for an operator.

### 1. Provision

* A small VPS (1–2 vCPU, 1–2 GB RAM) with Docker and Compose, outbound HTTPS
  and WSS. No inbound ports are required except the health endpoint if you
  scrape it remotely.
* Dedicated RPC endpoints:
  * Ethereum: archive-capable `eth_getLogs` + historical `eth_call`
    (Alchemy/Infura/QuickNode or a self-hosted node).
  * Tron: TronGrid API key, or a self-hosted Tron HTTP API.
  * Solana: a dedicated RPC that allows `getSignaturesForAddress`,
    `getTransaction`, `getTokenAccountBalance`, `getAccountInfo` and
    `getProgramAccounts` (public endpoints disable some methods or rate-limit
    aggressively).
* A dedicated Nostr key, Mastodon bot account/token, Telegram bot, Matrix bot
  account, and/or webhook endpoint. Never use personal keys.

### 2. Configure and start

```bash
git clone <your-fork-url> freeze-bot && cd freeze-bot
cp .env.example .env
$EDITOR .env
docker compose up -d --build
docker compose ps
curl -fsS http://127.0.0.1:8080/healthz | jq .
```

`/healthz` is liveness: 503 until the first loop completes, then 200 while the
loop is fresh. `/readyz` is readiness: 200 only when the loop is fresh, all
sources have succeeded, there are no dead letters, and the last loop had no
errors. Docker/Compose use `/readyz`. A `degraded` status with `/healthz` 200
but `/readyz` 503 means the process is alive but a source or delivery needs
attention; check `degraded_reasons`, `sources[].last_error`, and `outbox.dead`.

### 3. Observe

```bash
docker compose logs -f --tail=200 freeze-bot
curl -fsS http://127.0.0.1:8080/metrics
```

Alert on: `/readyz` non-200, `/healthz` non-200,
`freeze_bot_outbox_notifications{status="dead"} > 0`, or a source whose
`last_success_at` stops advancing.

### 4. Back up and restore

The SQLite database is the only state:

```bash
# Online, consistent backup (sqlite3 CLI on the host)
docker compose exec freeze-bot python - <<'PY'
import sqlite3
src = sqlite3.connect("/data/freeze-bot.sqlite3")
dst = sqlite3.connect("/data/backup.sqlite3")
src.backup(dst)
dst.close(); src.close()
PY
docker cp "$(docker compose ps -q freeze-bot)":/data/backup.sqlite3 ./backup.sqlite3
```

Restore by stopping the container, replacing `/data/freeze-bot.sqlite3` from a
backup, and starting again. Keep the volume; the image is stateless.

### 5. Upgrade

```bash
git pull
docker compose build
docker compose up -d
```

The schema is created with `IF NOT EXISTS`; the volume survives recreates.
Run `pytest` before deploying a fork.

### 6. Requeue dead letters

```bash
docker compose exec freeze-bot freeze-bot --retry-dead
```

### 7. Security

* Restrict `.env` permissions (`chmod 600`), never commit it.
* Run behind a firewall; expose `/metrics` only to your monitoring network or
  a TLS reverse proxy.
* Rotate RPC keys and bot tokens periodically; redact secrets from logs. The
  bot never prints webhook payloads, Telegram URLs, or keys.
* Keep the base image patched (`docker compose build --pull`).

## Acceptance criteria mapping

| Recovered criterion | Implementation | Evidence |
|---|---|---|
| Track all on-chain freeze interactions, maximum feasible | EVM USDT/USDC, Tron USDT, SPL/Token-2022 | `src/freeze_bot/chains/*`, `tests/test_evm.py`, `test_tron.py`, `test_solana.py` |
| Notify USDT/USDC blacklists and destruction | AddedBlackList, DestroyedBlackFunds, Blacklisted | `chains/evm.py`, tests for both ABI layouts |
| Tron USDT freezes | AddedBlackList, DestroyedBlackFunds | `chains/tron.py`, live-shape fixtures |
| Solana SPL/Token-2022, outer + inner | `freezeAccount` parser | `chains/solana.py`, 25 tests |
| Token symbol, decimals, frozen amount | registry + on-chain metadata/balance | `test_solana.py`, `test_evm.py`, formatting tests |
| Exact advocacy text | `format_message` | `tests/test_formatting.py` |
| Dedupe and durable state across restart | SQLite unique IDs, cursors, outbox | `test_state.py`, `test_integration.py` |
| Retries/backoff and adapter failure isolation | dispatcher + policy | `test_retry_dispatch.py` |
| Rate-limit safety | RPC/notification token buckets | `test_ratelimit.py` |
| Multiple output channels, optional | webhook, Nostr, Mastodon, Telegram, Matrix, X, console | `test_adapters.py` |
| Docker + env + health + hosting docs | Dockerfile, Compose, `.env.example`, runbook | Docker build below |
| Tests with mocked RPC/HTTP | 243 tests, no network | `pytest` output in STATUS.md |

## Test suite

```bash
pytest -q
```

The suite covers event decoding, both ABI layouts, Tron address conversion and
pagination, Solana outer/inner instructions, failed transactions, metadata
fallbacks, dedupe across restarts, outbox retry/dead-letter, all adapters'
success/429/error paths, OAuth signature validation, BIP-340 official vectors,
rate limiting, configuration validation, health HTTP endpoints, and an
end-to-end poll → persist → notify flow. No test performs network I/O.

## Limitations / assumptions

* Hosting is intentionally not performed by this artifact; the runbook above
  is the deliverable. The bounty's "someone to host" remains an operator
  action.
* The 45-comment thread was only recoverable up to 2026-10-14 (42 comments).
  Three newer comments could not be retrieved; see STATUS.md.
* Ethereum support is mainnet USDT/USDC. The registry is extensible, but L2
  deployments were not included because each proxy/ABI must be verified.
* Tron support is USDT. USDT is where the overwhelming majority of TRC-20
  freezes happen.
* Solana detects `freezeAccount`. Token-2022 permanent-delegate seizure and
  protocol-level balance locks are different mechanisms and are out of scope.
* Tron `balanceOf` is queried near detection rather than at a historical
  block; the amount is therefore a best-effort snapshot. EVM uses the exact
  block. If Tron balance lookup fails, the event is still published with an
  explicit "unknown amount" rather than a fabricated zero.
* Solana token-program signature streams are high volume. Use a dedicated RPC
  and tune `SOLANA_SIGNATURE_LIMIT` / `POLL_INTERVAL`. If the saved cursor
  cannot be reached within `SOLANA_MAX_PAGES_PER_POLL`, the poller **fails
  closed** and does not advance the cursor, rather than silently skipping the
  gap; health reports the error and the operator must increase the window or
  reduce the interval.
* X/Twitter posting is implemented and mock-tested but was not exercised
  against the live paid API (no live keys used).
* At-least-once delivery can duplicate a post in the crash window described
  above. Event dedupe prevents duplicates from rescans.
* The original post says "trough"/"Lean more"; the published text uses
  "through"/"Learn more", matching the format proposed in the thread. The
  exact template is a single function if the claimant prefers the typos.

## License

MIT. See `LICENSE`.
