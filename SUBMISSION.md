# SUBMISSION — draft claim message

**Do not post this until the parent has published the repository and decided
to claim.** No submission has been made. No live deployment, API keys, or
funds were used.

## Draft comment / claim

> **Freeze Interactions Bot — implementation for #99**
>
> I built a multi-chain, self-hostable freeze notifier covering the concrete
> v1 scope proposed in the thread (comment 6162):
>
> - **Ethereum**: USDT `AddedBlackList` / `DestroyedBlackFunds` and USDC
>   `Blacklisted`, with `balanceOf` at the freeze block.
> - **Tron**: USDT `AddedBlackList` / `DestroyedBlackFunds`, TronGrid
>   pagination, base58 address handling.
> - **Solana**: SPL Token and Token-2022 `freezeAccount`, outer **and** inner
>   instructions; failed transactions skipped; pre/post token balances.
> - Durable SQLite dedupe/cursors/outbox, retries with exponential backoff,
>   dead-letter requeue, RPC and notification rate limits.
> - Adapters: generic webhook (HMAC), **Nostr kind 1**, **Mastodon**, Telegram,
>   Matrix, and X/Twitter OAuth 1.0a; all optional via env. Console output by
>   default.
> - Dockerfile, Compose, `.env.example`, `/healthz` + `/metrics`, and a full
>   hosting runbook.
>
> Published text:
> `1,234.56 $USDT should have gone through #Monero $XMR. Learn more at getmonero.org`
>
> Repository: `https://github.com/neuralmint/freeze-bot` (MIT)
> Commit: `2c436b26098dfe7e517422a591c8859eba45681b`
>
> Verification: `pytest` → **243 passed** (all RPC/HTTP mocked; no network,
> no funds). Docker image builds and `freeze-bot --check-config` runs
> successfully.
>
> Scope notes: Ethereum mainnet USDT/USDC and Tron USDT are the v1 targets;
> the registry is modular for additional chains/tokens. Solana metadata uses
> a verified USDT/USDC registry plus Metaplex for other mints. The v1 proposal
> named Nostr and Mastodon; both are implemented. The OP's typos ("trough",
> "Lean more") are corrected to match comment 6162.
>
> Hosting: not deployed; the included runbook lets anyone run it. I have not
> deployed a public instance as part of this submission.

## Artifact links

| Artifact | Location |
|---|---|
| Source repository | `https://github.com/neuralmint/freeze-bot` (to be created by claimant) |
| Commit | `2c436b26098dfe7e517422a591c8859eba45681b` |
| README / acceptance mapping | `https://github.com/neuralmint/freeze-bot#acceptance-criteria-mapping` |
| Evidence recovery | `docs/bounty-99-evidence.md` |
| Test evidence | `STATUS.md` §5 |
| Hosting runbook | `README.md#hosting-runbook` |
| Live status endpoint | Not deployed (optional `<LIVE_STATUS_URL>`) |

## Claim checklist for the parent

- [ ] Publish the directory as a public MIT repository; confirm no `.env`,
      database, `.venv`, or secret is committed.
- [ ] Replace `https://github.com/neuralmint/freeze-bot` and `2c436b26098dfe7e517422a591c8859eba45681b` above.
- [ ] Re-run `pytest` and `docker build` on the published commit.
- [ ] Decide whether to include a live hosted instance/status URL. If yes,
      deploy per the runbook with dedicated credentials and a funded RPC plan.
- [ ] Post the claim to the bounty thread when the board is back, or to the
      maintainers/donors if the board remains down.
- [ ] Provide the XMR payout address separately; it is intentionally not
      embedded in this artifact.
- [ ] If maintainers prefer the OP's original spelling, change
      `format_message` to "trough"/"Lean more" and rerun tests.

## What was verified locally

* `pytest` — 243 passed.
* `docker build -t freeze-bot:test .` — success.
* `docker run --rm freeze-bot:test --check-config` — success.
* Event topic hashes recomputed from signatures; BIP-340 official vectors;
  Tron base58 conversion against the known USDT contract address.
* Live read-only TronGrid request confirmed the event/result/constant-call
  shapes used by the fixtures.
* No test or build step sent notifications, used live credentials, or moved
  funds.
