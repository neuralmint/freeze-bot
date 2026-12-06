# Bounty #99 evidence and requirement recovery

Recovered 2026-12-06 while `bounties.monero.social` was down (TCP 443
connection refused, direct and via Tor). This file records exactly what was
recovered, where it came from, and how the implementation maps to it.

## Board metadata

Source: `https://xmr.rugward.com/api/v1/bounties` (snapshot fetched
2026-12-05T23:00:44Z; the mirror notes it copies the public board).

```json
{
  "number": 99,
  "title": "Freeze interactions bot notifier",
  "amountXmr": 3.6,
  "state": "open",
  "createdAt": "2023-12-11T17:03:23.696Z",
  "votes": 2,
  "comments": 45,
  "url": "https://bounties.monero.social/posts/99/3-600m-freeze-interactions-bot-notifier"
}
```

## Archived page snapshots

* Wayback Machine: `20260806163727` and `20260815004846`
  (`https://web.archive.org/web/20260815004846id_/https://bounties.monero.social/posts/99/3-600m-freeze-interactions-bot-notifier`).
  The page embeds `server-data` JSON with the post and comments; the later
  snapshot contains 39 comments.
* Common Crawl `CC-MAIN-2026-43`, record timestamp `20261014095325`
  (`crawl-data/CC-MAIN-2026-43/segments/1791170055137.36/warc/CC-MAIN-20261014093556-20261014123556-00250.warc.gz`,
  offset 111919904). This snapshot contains 42 comments and `commentsCount:
  42`.
* No capture with the final 3 comments was found in Wayback, Common Crawl
  `CC-MAIN-2026-47`, archive.today, or search engine caches. The board itself
  is offline.

## Post body (verbatim)

> We need code (and someone to host), for a bot tracking all on-chain freeze
> interactions, by posting:
>
> \> XXX (amount) $XXX (ticker) should have gone trough #Monero $XMR. Lean
> more at getmonero.org
>
> edit: "the bot should notify all "freeze" interactions (meaning a
> centralized actor has censored your tokens) on all tokens of every
> blockchain (or the maximum possible)"

The OP account was lost; comment 3061 ("op said they lost their account")
and comment 2274 (posted as `bet` after losing the account) confirm this.

## Selected discussion points that define scope

* 2256 (tqwera): asks what "on-chain freeze" means, which tokens, and where to
  post (Telegram/Matrix).
* 2263 (plowsof): links the USDT blacklist example.
* 2274 (bet, OP): "the bot should notify all 'freeze' interactions (meaning a
  centralized actor has censored your tokens) on all tokens of every
  blockchain (or the maximum possible)".
* 2322–2325: someone argues Twitter API is too expensive; plowsof notes the
  free tier used by the Monero donation bot, and argues for incremental scope
  rather than "every coin".
* 2333 (plowsof): Monero's own `unlock_time`/locked outputs are voluntary and
  should be ignored for this bounty.
* 3069–3070 (UnheardCow): proposes Solana because token freezing is
  first-class and covers all SPL tokens in one integration; notes USDT/scam
  tokens.
* 5954 (KC Tang): Solana-only MVP, dedupe by signature, outer/inner
  instructions, stdout/webhook, Dockerfile/tests; asks whether Solana-first is
  enough. No confirmation from OP.
* 6162 (Brad): concrete v1 proposal, since OP is inactive and the tag is
  `needs-definition`:
  * Solana SPL Token + Token-2022 `freezeAccount`;
  * Ethereum USDT `AddedBlackList` + USDC blacklist;
  * Tron USDT blacklist;
  * post in the OP format to Nostr and Mastodon, X as a stretch;
  * hosting, dedupe, persistent state, Dockerfile, setup docs;
  * publicly hosted status endpoint and MIT code.
  No maintainer confirmation is recorded in the 42 recovered comments.
* 6281 (Majimo): another implementation, Telegram test channel.
* 6309 (UsualCat / CensorEyes): Ethereum + Tron USDT/USDC bot, Discord and
  Telegram, hosted on a homelab.
* 6312 (Alex Vance): gist implementation for USDT/USDC/PYUSD across Ethereum,
  Polygon, Arbitrum, Base, plus balance introspection and systemd.

## Inferred acceptance criteria used for this artifact

Because the OP is inactive and the last maintainer comment argues for reduced
scope, the defensible v1 acceptance baseline is comment 6162:

1. Detect Solana SPL Token and Token-2022 `freezeAccount` instructions,
   including inner instructions.
2. Detect Ethereum USDT `AddedBlackList` / `DestroyedBlackFunds` and USDC
   `Blacklisted`; report the frozen balance.
3. Detect Tron USDT blacklist/destruction events; report the frozen balance.
4. Publish the OP's advocacy text, with amount, ticker and getmonero.org.
5. Persist dedupe/state across restarts.
6. Provide at least two public posting adapters; optional via configuration.
7. Ship Dockerfile, environment sample, tests, and hosting/runbook docs.

The implementation covers the named Nostr and Mastodon channels and adds
webhook, Telegram, Matrix and X adapters, a health endpoint,
retries/backoff, rate limits and dead-letter handling to exceed that
baseline.

## Text decision

The post body contains the typos "trough" and "Lean more". The implementation
publishes the corrected sentence:

```text
<amount> $<TICKER> should have gone through #Monero $XMR. Learn more at getmonero.org
```

This matches comment 6162 and every later implementation. The exact template
is isolated in `freeze_bot.formatting.format_message` if a claimant wants the
original typos instead.
