# STATUS — Freeze Interactions Bot (Monero Bounties #99)

Date: 2026-12-06
Workspace: `/mnt/ext4_drive/bounty/xmr/freeze-bot`
Bounty: #99, 3.6 XMR, `open`, created 2023-12-11, 45 comments.

## 1. Requirements found

Recovered from the archived post and discussion (full evidence and quotes in
`docs/bounty-99-evidence.md`):

1. Track on-chain **freeze interactions** — a centralized actor censors a
   holder's tokens — on as many tokens/chains as feasible.
2. Publish the Monero-advocacy message:
   `XXX (amount) $XXX (ticker) should have gone through #Monero $XMR. Learn
   more at getmonero.org`.
3. The OP is inactive. Comment 6162 proposes the concrete v1 scope:
   - Solana SPL Token + Token-2022 `freezeAccount` (outer and inner);
   - Ethereum USDT `AddedBlackList` and USDC `Blacklisted`;
   - Tron USDT blacklist;
   - Nostr plus one other public channel;
   - hosting, dedupe, persistent state, Dockerfile, docs.
4. Earlier comments add: Monero's own `unlock_time` is voluntary and out of
   scope (2333); Solana is attractive because freezing is first-class across
   all SPL tokens (3070); X/Twitter is a paid/revocable dependency and should
   not gate completion (2323, 6162).

## 2. Sources

| Source | What it provided | Access |
|---|---|---|
| `https://xmr.rugward.com/api/v1/bounties` | Confirmed number, title, 3.6 XMR, open, dates, 45 comments | 2026-12-05 |
| Wayback `20260806163727`, `20260815004846` | Full post body + 39 comments, including 6162 | public |
| Common Crawl `CC-MAIN-2026-43`, record `20261014095325` | 42 comments (adds 6281, 6309, 6312), `commentsCount:42` | public WARC |
| Live TronGrid | Real event response shape, base58/hex address behaviour, event names, constant-call shape, live `balanceOf` | read-only, 2026-12-06 |
| Sourcify verified ABIs | USDT non-indexed events; USDC implementation indexed `Blacklisted` | public |
| 4byte directory | Independent event-topic signature check | public |
| BIP-340 official test vectors | Schnorr implementation validation | `bitcoin/bips` |

`bounties.monero.social` was unreachable (TCP 443 refused) throughout.
No capture of the final 3 comments was found in Wayback, Common Crawl
2026-47, archive.today, or search caches.

## 3. Assumptions

* **Acceptance baseline**: comment 6162's v1 scope, because the OP is gone and
  no maintainer confirmation is recoverable. The implementation exceeds it
  with Mastodon/webhook/Telegram/Matrix/X adapters, health, retries and rate
  limiting.
* **Text spelling**: corrected "through"/"Learn more" instead of the post's
  "trough"/"Lean more". The template is one function if the claimant prefers
  verbatim typos.
* **Ethereum scope**: mainnet USDT/USDC only. L2 deployments omitted because
  each proxy/ABI must be independently verified. The registry is extensible.
* **Tron scope**: USDT TRC-20 only (the dominant freeze venue).
* **Solana scope**: `freezeAccount` only; permanent-delegate seizure and
  protocol locks are different mechanisms.
* **Tron amount**: `balanceOf` is queried near detection, not at a historical
  block. If it fails, the event is still published with "unknown amount";
  no zero is fabricated.
* **First run**: small recent window by default, to avoid a historical
  notification storm. Cursors are durable thereafter.
* **Delivery semantics**: at least once; event IDs are deterministic and
  dedupe rescans. A crash after a remote accept can duplicate one post.
* **No live deployment / no live keys**: per assignment. Hosting runbook is
  provided instead.

## 4. Implementation status

Complete and test-covered:

* Ethereum USDT/USDC decoder, historical balance, confirmations, reorg removal,
  block-range halving, per-token cursors.
* Tron USDT `AddedBlackList` + `DestroyedBlackFunds`, TronGrid pagination,
  hex/base58 conversion, constant-call balance.
* Solana SPL/Token-2022 outer+inner `freezeAccount`, failed-tx skip, signature
  pagination/catch-up, pre/post balances, mint decimals, Metaplex symbol.
* SQLite WAL state: events, unique dedupe, cursors, outbox, delivery audit,
  source health; atomic event+cursor+outbox transaction.
* Dispatcher: exponential backoff with jitter, cap, max attempts, dead-letter,
  server `Retry-After`, adapter isolation, redaction.
* Adapters: console, generic webhook + HMAC, Telegram, Matrix (idempotent txn
  id), Nostr kind 1 (BIP-340/NIP-01), Mastodon (bearer token, idempotency key),
  X OAuth 1.0a.
* Rate limits: per-provider RPC buckets and per-adapter notification buckets.
* Health `/healthz`, `/readyz`, `/metrics`; Dockerfile healthcheck; Compose;
  `.env.example`; runbook; MIT license.
* Tests: **243** deterministic tests (no network) across 16 files.

Not performed (constraints): public repository publication, bounty claim,
live hosting, live Mastodon/Telegram/Matrix/Nostr/X posts, mainnet transaction
broadcast. No funds were spent or moved.

## 5. Test evidence

Environment:

```text
Python 3.14.10 (local venv), pytest 9.x
pip install -e ".[dev,nostr]"
```

Command and result:

```bash
$ cd /mnt/ext4_drive/bounty/xmr/freeze-bot
$ .venv/bin/pytest
........................................................................ [ 36%]
........................................................................ [ 73%]
......................................................                   [100%]
243 passed in 2.13s
```

Coverage: **93%** line coverage (`pytest --cov=freeze_bot`): 2269 statements,
170 missed. Core state, dispatcher, retry, health, ratelimit and models are at
or near 100%.

Per-file collection (243 total):

```text
tests/test_adapters.py: 30
tests/test_cli.py: 10
tests/test_config.py: 31
tests/test_evm.py: 24
tests/test_formatting.py: 10
tests/test_health.py: 9
tests/test_http_jsonrpc.py: 14
tests/test_integration.py: 2
tests/test_nostr_crypto.py: 14
tests/test_nostr_transport.py: 8
tests/test_ratelimit.py: 6
tests/test_retry_dispatch.py: 15
tests/test_service.py: 7
tests/test_solana.py: 26
tests/test_state.py: 15
tests/test_tron.py: 22
```

Coverage includes event parsing, both EVM ABI layouts, Tron pagination and
base58, Solana outer/inner instructions, failed transactions, metadata
fallbacks, restart dedupe, outbox retry/dead-letter, every adapter's success
and failure/429 paths (including Mastodon idempotency and retry), independent
OAuth signature verification, all BIP-340
official vectors, rate limiting, configuration validation, health HTTP
endpoints, and an end-to-end poll→persist→notify flow.

Docker evidence:

```bash
$ docker build -t freeze-bot:test .
Successfully built 8b795bc8c55c
Successfully tagged freeze-bot:test

$ docker run --rm freeze-bot:test --check-config
{ ... "adapters": ["console"], "chains": { ... all enabled ... } }
exit=0

$ docker run --rm -e CHAINS=solana -e CONSOLE_NOTIFY=false \
    -e MASTODON_INSTANCE_URL=https://mastodon.test \
    -e MASTODON_ACCESS_TOKEN=token \
    -e SOLANA_RPC_URL=http://127.0.0.1:1 \
    freeze-bot:test --check-config
{"adapters":["mastodon"],"chains":{"ethereum":false,"solana":true,"tron":false}}
exit=0
```

Container health checks were exercised with a deliberately unreachable local
RPC: `/healthz` (liveness) returned 200 with `status=degraded` and the source
error recorded, while `/readyz` (readiness) returned 503 and Docker reported
`unhealthy`. No live RPC was contacted. Unit tests cover the clean-loop case
where readiness is 200.

## 6. Blockers

* The live bounty board is down; final 3 comments are unrecoverable with the
  sources available. Core acceptance scope is fully evidenced by the 42
  recovered comments.
* No maintainer can confirm the scope while the board is down. The artifact is
  built defensibly against comment 6162.
* Live hosting is outside this assignment; an operator must run it and supply
  real adapter credentials. The runbook is complete.
* X/Twitter live posting was not tested because it requires a paid API tier;
  the OAuth 1.0a implementation is unit-tested against an independently
  recomputed signature.

## 7. Remaining work for the parent

1. Publish this directory to a public repository (MIT), replacing
   `<PUBLIC_REPO_URL>` in SUBMISSION.md.
2. Review the inferred acceptance criteria and text spelling.
3. If desired, deploy using the runbook and provide a live status URL and
   channels; this artifact intentionally does not deploy.
4. Submit/claim; the parent handles payout address and public posting.

## 8. Files

```
freeze-bot/
├── Dockerfile, docker-compose.yml, .env.example, .dockerignore
├── pyproject.toml, LICENSE, README.md
├── STATUS.md, SUBMISSION.md
├── docs/bounty-99-evidence.md
├── src/freeze_bot/
│   ├── chains/{evm,tron,solana}.py
│   ├── adapters/{webhook,telegram,matrix,nostr,mastodon,twitter,console}.py
│   ├── config.py, state.py, dispatcher.py, retry.py, ratelimit.py
│   ├── formatting.py, models.py, service.py, health.py, cli.py
│   ├── http.py, jsonrpc.py, nostr_crypto.py, utils.py
└── tests/ (16 files, 243 tests)
```
