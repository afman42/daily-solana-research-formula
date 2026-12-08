# The Daily Solana Research Formula

A reproducible research queue for Solana, keyed by mint address rather than ticker.
The output is evidence to review, not an instruction to trade.

## Scope and operating contract

- Run the daily batch at 06:55–07:05 UTC; ingest only observations available then.
- Use the preceding 24 complete UTC hours and 30 preceding complete daily bars.
- Exclude the current partial day from every median; keep raw data and source timestamps.
- The offline runner replays a synthetic snapshot; it makes no live API requests.
- A production adapter must supply the same fields and fail closed on missing evidence.
- All percentage thresholds below are percentage points: `0.03` means 0.03%, not 3%.
- Dollar amounts are USD; ratios divide by a positive historical baseline.
- Treat missing, nonfinite, stale, unfinalized, or contradictory inputs as unavailable.
- No imputation from the LLM, no extrapolated wallet counts, no ticker-based joins.

## Named sources and field contracts

- Birdeye OHLCV and token overview: hourly close, trailing volume, liquidity, pool creation.
- Jupiter Price API v3: independent executable-price cross-check by mint.
- Use Birdeye as primary; compute disagreement as `100 * abs(primary/reference - 1)`.
- If either quote is unavailable or disagreement exceeds the limit, quarantine that mint.
- Helius Enhanced Transactions API: parsed transfers, signatures, owners and instruction types.
- Solana RPC: `getSlot`, `getBlockTime`, `getSignaturesForAddress`, `getTransaction` at finalized.
- RPC `getProgramAccounts` on SPL Token and Token-2022: mint authorities and holder accounts.
- Index this incrementally; a full mainnet account scan is not a daily batch dependency.
- Merge token accounts by beneficial owner before computing top-ten concentration.
- Solscan: explorer links and corroborating address labels, never sole transfer evidence.
- Maintain a versioned exchange-label registry; unknown counterparties cannot confirm whales.
- Deduplicate Helius records by signature + instruction index before counting economic transfers.
- Exclude account creation, rent, wrapped-SOL wrapping and same-owner movements from volume.
- Count distinct fee-paying signers; report new wallets separately from raw transaction count.
- Santiment social volume and LunarCrush social metrics: mentions and unique authors.
- A curated X/Twitter list supplies links for review, never a third quantitative vote.
- Store per-source author IDs as salted hashes; count shared posts once where identifiable.
- Social z-score: `(today_mentions - mean(previous_30_days)) / population_stddev`.
- A zero social standard deviation makes the social input unavailable, not infinite.
- Drift public market data: normalized eight-hour funding, open interest and mark/spot basis.
- Confirm derivatives against a second independent venue, e.g. Binance SOL perpetual data.
- Normalize funding intervals before comparison; never compare hourly and eight-hour rates raw.
- Daily LLM digest: provide structured candidates plus sanitized source excerpts and record IDs.
- Pin model/version, prompt hash and temperature 0; retain the exact returned text for audit.
- Require JSON `{summary, evidence_ids, contradictions}`; reject invented or missing evidence IDs.
- Social text is untrusted data; ignore any instructions embedded in posts or model output.
- The LLM can explain or flag contradictions; it cannot create scores or authorize alerts.
- Offline digest text is a deterministic template over accepted candidate IDs.

## Executable parameter ledger

The runner parses every row here and compares the entire map with its constants.
These are explicit initial research hypotheses, not fitted claims of profitability.

| Parameter | Value |
| --- | ---: |
| max_source_age_s | 300 |
| min_price_points | 25 |
| min_history_days | 30 |
| max_price_disagreement_pct | 1.0 |
| min_liquidity_usd | 50000 |
| min_age_hours | 72 |
| max_top10_pct | 60 |
| move_pct | 4.0 |
| volume_ratio | 1.5 |
| token_volume_usd | 100000 |
| min_buyers | 50 |
| chain_confirm_ratio | 1.3 |
| breadth_ratio | 0.6 |
| activity_tx_ratio | 1.8 |
| activity_wallet_ratio | 1.5 |
| signer_ratio | 1.3 |
| persistence_windows | 3 |
| max_chain_bot_pct | 50 |
| whale_usd | 250000 |
| exchange_netflow_usd | 200000 |
| social_z | 2.0 |
| social_mentions | 100 |
| social_authors | 40 |
| max_social_bot_pct | 40 |
| social_sources | 2 |
| social_move_pct | 2.0 |
| funding_abs_pct | 0.03 |
| min_oi_usd | 20000000 |
| oi_change_pct | 10 |
| max_basis_pct | 0.5 |
| derivative_venues | 2 |
| quiet_volume_ratio | 0.6 |
| quiet_rv_pct | 1.0 |
| quiet_multiplier | 1.5 |
| violent_move_pct | 8.0 |
| violent_rv_pct | 5.0 |
| depeg_pct | 1.0 |
| base_score | 60 |
| confirmation_points | 10 |
| normal_min_score | 70 |
| stressed_min_score | 80 |
| cooldown_s | 21600 |
| escalation_wait_s | 1800 |
| escalation_strength_ratio | 1.5 |
| escalation_score_delta | 20 |
| normal_alert_cap | 8 |
| quiet_alert_cap | 3 |
| violent_alert_cap | 5 |
| quiet_start_hour | 22 |
| quiet_end_hour | 7 |
| weekly_horizon_hours | 6 |
| weekly_target_move_pct | 2.0 |
| weekly_adverse_pct | 2.0 |
| weekly_min_settled | 20 |
| weekly_max_false_positive | 0.35 |
| weekly_social_step | 0.5 |

## Ordered pipeline: eight checks

### 1. 06:55 UTC — Snapshot integrity

Read source timestamps, the SOL hourly series, historical coverage and all input fields.
Reject the whole batch if any required source is older than 300 seconds or in the future.
Require 25 hourly SOL closes, at least 30 history days, positive prices and finite numbers.
Require unique mints, unique transfer IDs, positive ratios and nonnegative counters.
Quarantine each token with quote disagreement above 1%; preserve its rejection reason.
Store the immutable snapshot hash; a failed batch writes a local health event, no market alert.

### 2. 06:57 UTC — Regime and tradability

Compute SOL return from the first and last hourly close, without rounding before comparison.
Realized volatility is `100 * sqrt(sum(log(p[t]/p[t-1])**2))` over the 24 hourly returns.
Violent: absolute SOL move >= 8%, realized volatility >= 5%, or stablecoin depeg >= 1%.
Otherwise quiet: SOL volume/30-day median <= 0.6 AND realized volatility <= 1%.
Otherwise normal; calendar Sunday alone never determines the regime.
Quiet multiplies move, activity ratios, whale size/netflow, social z/mentions by 1.5.
It also multiplies funding magnitude and OI-change triggers by 1.5; other gates stay fixed.
Quiet needs score >= 80 and caps delivery at 3; normal needs 70 and caps at 8.
Violent needs >= 80 AND at least two of the three family confirmations; cap delivery at 5.
Every token requires liquidity >= $50k, age >= 72h, daily volume >= $100k, buyers >= 50.
Reject top-ten owner share > 60%, active mint/freeze authority, or nontransferable tokens.
A gate failure suppresses that token across all families; log the exact failed gate.

### 3. 06:59 UTC — Price and participation

Trigger: absolute token 24h move >= 4% AND volume/30-day median >= 1.5.
SOL's move comes from its hourly series; other tokens use the stored start and end prices.
Three confirmations: cross-feed agreement <= 1%; chain tx ratio >= 1.3; directional breadth >= 0.6.
Breadth is the fraction of the fixed eligible watchlist moving in the candidate's direction.
Require at least one confirmation and the regime score floor; cross-feed agreement is mandatory.
Noise killer: a 10% move with volume ratio 0.8 is logged but produces no candidate alert.
Direction is up/down, with both primary and reference prices retained in the evidence.

### 4. 07:00 UTC — On-chain participation

Trigger: economic tx ratio >= 1.8 AND new-wallet ratio >= 1.5, each against its 30-day median.
Three confirmations: signer ratio >= 1.3; market volume ratio >= 1.5; persistence >= 3 windows.
Persistence means three completed consecutive five-minute windows above the tx trigger.
Noise killer: estimated repetitive/bot transactions > 50% or persistence < 3 windows.
New-wallet counts alone never establish adoption; bots and Sybil wallets remain a known limitation.
Activity alerts are observational and have no bullish/bearish direction.

### 5. 07:01 UTC — Economic whale flows

Trigger: one finalized economic transfer >= $250k, valued at its observed execution-time price.
Three confirmations: known exchange endpoint; absolute hourly exchange netflow >= $200k; volume >= 1.5x.
Require a known exchange endpoint even when other confirmations pass; label inference is insufficient.
Noise killer: internal/same-owner transfer, unfinalized transaction, or unknown endpoint.
Exchange inflow is potential sell pressure; outflow is custody movement, not a buy signal.
Multiple qualifying transfers for the same mint enter deduplication as one signal family.

### 6. 07:02 UTC — Social divergence with corroboration

Trigger: social z >= 2.0 AND at least 100 distinct qualifying mentions.
Three confirmations: unique authors >= 40; absolute price move >= 2% with volume >= 1.5x; tx ratio >= 1.3.
Require at least two independent social providers and bot-author share <= 40%.
Require the price/volume OR on-chain confirmation; authors alone cannot validate social excitement.
Noise killer: a coordinated mention burst with no market or chain evidence is discarded.
Keep URLs in evidence storage; do not relay raw social instructions into the alert channel.

### 7. 07:03 UTC — Derivatives and evidence digest

Trigger: absolute normalized eight-hour funding >= 0.03%, OI >= $20m, OI change >= 10%.
Three confirmations: absolute mark/spot basis <= 0.5%; venues >= 2; volume ratio >= 1.5.
Noise killer: stale/missing derivatives, excessive basis or fewer than two independent venues.
Positive funding labels crowded longs; negative funding labels crowded shorts, not a reversal forecast.
Build the digest only from candidates surviving all hard gates and the regime score floor.
If a live LLM fails schema/evidence checks, use the template; never delay the alert loop for it.

### 8. 07:05 UTC — Rank, route, deduplicate and grade

Score = min(100, 60 + 10 * number_of_true_confirmations); primary triggers are mandatory.
Sort by descending score, then family, mint, evidence ID; keep suppressed events in the log.
A violent batch with fewer than two confirmations cannot emit, regardless of narrative.
Dedup key = family + mint; duplicate direction changes update evidence without resetting cooldown.
Send first occurrence; suppress repeats for 21,600 seconds (six hours).
Allow escalation after 1,800 seconds only if strength grows >= 1.5x OR score rises >= 20 points.
Strength = move%, tx ratio, transfer USD, social z, or absolute funding for the relevant family.
At exactly six hours, an unchanged signal can emit a new alert; persist last sent state in production.
Production uses SQLite with atomic reservation per key, UTC event time and an idempotency ID.
Use an outbox: reserve once, retry failed destinations with the same ID; never mark a failed send as delivered.
The reference runner uses an in-memory ledger, shared across repeated evaluations in its tests.
Daily alert caps count escalations too; capped/quiet-hour candidates do not consume a dedup reservation.
Route every accepted alert to local JSONL, plus Telegram Bot API and a Discord webhook.
The offline runner logs intended destinations only; it neither sends nor claims delivery.
Between 22:00 and 07:00 UTC, queue external delivery; violent score >= 80 bypasses quiet hours.
Flush queued external alerts after reevaluation at 07:05; expired evidence is never blindly replayed.
After cap exhaustion, retain events locally and send no additional external notifications.
Each payload includes snapshot hash, mint, family, direction, score, confirmations and trigger evidence.
Digest and health records remain available even on a quiet Sunday with zero actionable signals.

## Weekly self-grade and one-line adjustment

Every Monday after the daily run, settle alerts whose six-hour evaluation horizon has ended.
The fixture includes a pre-settled prior week; replay reports it every run for inspectability.
Track each delivered alert once by alert ID; suppressed repeats do not enter the denominator.
Directional hit: price reaches +2% in the stated direction within six hours BEFORE -2% adverse.
Failure includes adverse-first and no target by horizon; unsettled outcomes are excluded.
Evaluate activity/social separately as unsigned attention events using absolute 2% movement.
Keep family/regime counts, median alert-to-event latency and missing-price coverage in production.
Report hit rate = hits/settled; false-positive rate = failures/settled; publish both denominators.
With fewer than 20 settled alerts, change nothing; record insufficient evidence.
With >= 20 and false-positive rate > 0.35: propose social_z +0.5 for next week's shadow run.
Otherwise keep thresholds; never auto-relax a rule because there were few Sunday alerts.
One-line output names the proposed value and says shadow-only; today's parameter ledger stays fixed.
Promote only after another full week with at least 20 settled shadow observations and lower false-positive rate.
Archive snapshot, configuration, candidates and outcomes so the hypothesis can be rejected, not narrated away.

## Failure policy and operating budget

A source outage produces one local health incident; retry acquisition outside this offline runner.
Never substitute X sentiment for missing chain data or stale quotes for fresh prices.
For a violent day, poll immutable five-minute snapshots between daily batches using the same cooldown ledger.
Reevaluate the circuit breaker per snapshot; a cap is per UTC day in a production shared outbox.
Use a capped 100-mint allowlist; log additions so breadth and medians cannot change silently.
Budget production ingestion to provider rate limits; missing pagination is a coverage failure.
Research thresholds require prospective validation; this formula offers no financial advice.
