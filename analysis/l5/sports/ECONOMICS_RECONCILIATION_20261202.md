# PMUS sports economics reconciliation, 21 Nov to 2 Dec 2026

Read-only. No deploy, no Railway setting change, no order, no replay. Every
figure below comes from a venue-sourced log line or a committed file named in
its row. Labels are strict:

| Label | Meaning |
|---|---|
| **settled** | the market resolved and the venue's settlement price is known (`SETTLEMENT_RECORDED`, `L5_LIVE_SETTLED`) |
| **realized (pair cash)** | a completed YES+NO pair; the venue nets the pair and the edge (1 - pair cost) is cash at pairing (bot `PILOT_PNL`, confirmed by the bot's cash meter) |
| **PAID** | a venue `/v1/incentives/earnings` row with status PAID. The only reward money |
| SKIPPED / PENDING | reward rows that are **not** money |
| THEORETICAL / projected | the bot's reward-ledger model. Never money, never in P&L |
| simulated | replay output. None is used in this document |

Bot trades and the owner's manual trades are reported separately.

## 0. Headline

| Item (21 Nov to 2 Dec, bot only unless stated) | Value | Label | Source |
|---|---|---|---|
| Filled markets / fills / contracts bought for | 72 / 215 / $133.70 | venue-reconciled fills | `PILOT_PNL.by_market`, last line of each window, + 2 `FILL` lines (den-tor) |
| Completed-pair cash | **+$4.99** | realized (pair cash) | same |
| Residual (one-sided) settlement | **-$29.20** | settled | same; 2 markets whose split is unknown are excluded from both columns (their net +$1.17 is in the total) |
| Fees charged / maker rebates credited | **$0.00 / $0.00** | venue | `PILOT_PNL.fees_charged_usd`/`rebates_credited_usd` per window; `ACCOUNT_AUDIT` `5_fees_charged_usd` flat at 4.3600 (pre-scope) and `5_rebates_credited_usd` 0 on every line from 24 Nov 00:50Z to 2 Dec 03:08Z |
| **Settled trading net** | **-$23.05** | settled + realized | sum of the per-market table (section 2) |
| PAID liquidity rewards on market-days in scope | **+$2.31** (7 rows; +$2.30 on 6 bot-filled markets, +$0.01 on 1 market without a fill) | PAID | `REWARD_CHECK` `by_status.PAID`: $22.79 (120 rows) at 24 Nov 00:49Z, $25.10 (127 rows) at 2 Dec 02:47Z; the 7 new rows are identified in section 3 |
| **Net incl. PAID rewards** | **-$20.75** (bot-filled markets: -$23.05 + $2.30) | settled + PAID | |
| SKIPPED reward rows in scope | 28 rows, $1.06 | not money | `REWARD_CHECK.rows_brief`, 2 Dec 03:06Z |
| Projected reward, reward day 1 Dec | $0.00, 4 groups below the $1 minimum | THEORETICAL | `REWARD_LEDGER` 2 Dec 03:16Z |
| Owner manual trades, attested | **-$11.97** (5 markets) + 1 market pending | settled (ledger attestation) | `L5_LIVE_SETTLED` + `L5_VENUE_COST_ATTESTATION` (section 5) |
| Bot outstanding inventory | none | venue-reconciled | `PILOT_PNL` 2 Dec 03:08Z `outstanding_contracts` 0; `ACCOUNT_AUDIT` `6_unmatched_cost_open_usd` 0.0000 (`venue_reconciled`) |

Pairs earned money (+$4.99 on 97.4 completed pairs, about 5.1c a pair);
one-sided inventory lost it (-$29.20 on 31 markets with a settled residual, 5 of them winners). Rewards were 10% of the trading loss
and fell to zero for every market-day from 27 Nov on.

## 1. Per-campaign table (bot only)

Campaign ids follow `data/sports_evidence/README.md` on
`data/l5-sports-evidence` (`213cc50c3`). The bot's `PILOT_PNL` window is
keyed by its `since` time. "Trading net" = pair cash + residual settlement -
fees + rebates (fees and rebates are 0 throughout). PAID is by market from the
`REWARD_CHECK` rows (section 3), shown separately and never netted into
trading.

| Campaign | Filled mkts | Fills | Cost $ | Pair cash $ | Residual settlement $ | Fees $ | Rebates $ | Trading net $ (settled) | PAID rewards $ | Net incl. PAID $ | SKIPPED (not money) $ |
|---|---|---|---|---|---|---|---|---|---|---|---|
| c02 RN1 replica | 2 | 4 | 9.65 | 0.35 | 0 | 0 | 0 | 0.35 | 0 | 0.35 | 0 |
| 22 Nov esports (same PILOT_PNL window as c02) | 2 | 8 | 8.4 | 0.28 | -2.68 | 0 | 0 | -2.4 | 1.3 | -1.1 | 0 |
| c04 RN1 NFL+NBA | 1 | 8 | 7.46 | 0.54 | 0 | 0 | 0 | 0.54 | 0 | 0.54 | 0 |
| c05 ATP in-play | 3 | 9 | 6.67 | 0.33 | 0 | 0 | 0 | 0.33 | 0 | 0.33 | 0 |
| c06 ATP | 1 | 2 | 0.97 | 0.03 | 0 | 0 | 0 | 0.03 | 0 | 0.03 | 0 |
| c07 reward-net ladders | 32 | 99 | 54.3191 | 2.1559 | -15.7414 | 0 | 0 | -12.4179 | 1 | -11.4179 | 0.15 |
| c08 reward economics v2 | 7 | 29 | 11.8213 | 0.3868 | -1.9081 | 0 | 0 | -1.5213 | 0 | -1.5213 | 0.2 |
| c09 trading-first CFB | 2 | 8 | 3.765 | 0.235 | 0 | 0 | 0 | 0.235 | 0 | 0.235 | 0 |
| c10 CFB | 4 | 10 | 6.75 | 0.25 | 0 | 0 | 0 | 0.25 | 0 | 0.25 | 0 |
| c11 Window A | 1 | 5 | 2.88 | 0.12 | 0 | 0 | 0 | 0.12 | 0 | 0.12 | 0 |
| c12 S1-S3 NFL/NHL/NBA | 3 | 5 | 2.565 | 0.105 | 0 | 0 | 0 | 0.105 | 0 | 0.105 | 0.01 |
| c13 24h best-bid window | 3 | 5 | 1.8735 | 0.0648 | -0.1583 | 0 | 0 | -0.0935 | 0 | -0.0935 | 0 |
| c14 Configuration D | 10 | 20 | 15.1524 | 0.14 | -7.2924 | 0 | 0 | -7.1524 | 0 | -7.1524 | 0.01 |
| 1 Dec NBA run (ind-cle) | 1 | 3 | 1.42 | 0 | -1.42 | 0 | 0 | -1.42 | 0 | -1.42 | 0 |
| **Total bot** | 72 | 215 | 133.6963 | 4.9875 | -29.2002 | 0 | 0 | **-23.0451** | 2.3 | **-20.7451** | 0.37 |

Notes on the campaign table:

- The figures agree with the evidence README's settled figures where both
  exist: c02 +$0.35, c04 +$0.54, c05 +$0.33, c06 +$0.03, c07 -$12.42,
  c08 -$1.52, c09 +$0.235, c10 +$0.25, c11 +$0.12, c14 (Configuration D)
  -$7.15. c12 is +$0.105 here (README "about +$0.095") because the den-tor
  pair (`FILL` 30 Nov 00:24:43Z YES 0.55 and 00:27:12Z NO 0.42) filled after
  that window's last `PILOT_PNL` line and is added from the `FILL` lines.
  c13 is -$0.09 here (README -$0.15): the README uses the bot's window
  figure, which closed with vysmar-burvol open; it settled YES at +$0.059.
- The two 22 Nov esports markets (atc-sea-bol-udi, atc-sea-sas-gen) sit in
  the same `PILOT_PNL` window as c02 but are not in the evidence dataset;
  they are listed separately. They carry $1.30 of the $2.31 PAID.
- **1 Dec.** The favorite-accumulation window that started 1 Dec 19:30Z
  had 0 markets and 0 fills (`CAMPAIGN_ECONOMICS` 19:41Z). The window from
  21:00Z traded aec-nba-ind-cle-2026-12-01: 3 NO fills, verified on the
  `FILL` lines (2 Dec 01:30:25Z 0.55, 01:54:35Z 0.44, 01:54:41Z 0.43;
  $1.42), `SETTLEMENT_RECORDED` 02:24:12Z px 1 (YES won), -$1.42 settled
  (`PILOT_PNL` and `CAMPAIGN_ECONOMICS` 03:08Z; ledger `L5_LIVE_SETTLED`
  02:23:01Z -1.42). `FAVORITE_SIMPLE_20261202.md` describes this run as
  "1 order, 0 fills"; the venue fill lines contradict that, and that
  document should be corrected.
- **Route B.** No live window labelled Route B was found in the logs. Per
  `L5_STATUS.md` (dev/l5-brain-integrated) Route B is a frozen release
  candidate with its validation windows not authorized; the 1 Dec windows
  ran the favorite-mode production release. Route B has only SIMULATED
  figures, which are not used here.
- **Crypto lane.** The sports bot's crypto lane recorded 0 fills, 0 pairs,
  $0 realized from 30 Nov 00:18Z to 2 Dec 03:08Z (`CRYPTO_PNL`, verdict
  INCOMPLETE; `CRYPTO_QUOTE` lines blocked by `submission_lock` /
  `loss_budget`). The ledger service settled 13 BTC 5-minute markets on
  20-21 Nov (`L5_LIVE_SETTLED`); after `L5_VENUE_COST_ATTESTATION` they total
  -$0.0265 (20 Nov, 2 markets) and **-$0.0870 (21 Nov, 11 markets)**,
  settled. Raw pre-attestation values were -$0.50 and -$1.15 (the $1/share
  bound). The ledger's account-wide BTC15M origin is -$3.6173 over 193
  markets, undated in the extracted fields, so it is not assigned to this
  window.

## 2. Per-market table (bot only)

Columns: YES/NO = contracts bought per side; Pairs = completed pairs; Net =
pair cash + residual settlement (fees and rebates 0). "Venue realized" is the
bot's `ACCOUNT_AUDIT.realized_by_market` (venue `/v1/portfolio/activities`,
2 Dec 03:08Z). It reads **0 for paired markets**, because the venue's trade
rows carry no realizedPnl (`trades_missing_realized` 1345 of 1351), so it
measures residual settlement, not pair cash. "Ledger final" is the
account-ledger service's settled value after venue-cost attestation (raw
settlement where no attestation exists). Markets that were still open at
their window's last `PILOT_PNL` line are resolved from the ledger or from
`SETTLEMENT_RECORDED`; the Source column says which.

| Campaign | Market | Fills | YES/NO qty | Cost $ | Pairs | Pair cash $ | Residual settlement $ | Fees | Rebates | PAID $ | Net $ | Label | Venue realized (ACCOUNT_AUDIT) | Ledger final (L5_LIVE_SETTLED/attest.) | Source |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| c02 | aec-cfb-utsa-uab-2026-11-21 | 2 | 5/5 | 4.85 | 5 | 0.15 | 0 | 0 | 0 | 0 | 0.15 | realized (pair cash at pairing) | 0 | 0.15000000 | PILOT_PNL by_market 2026-11-22T19:39 |
| c02 | aec-nba-lac-dal-2026-11-21 | 2 | 5/5 | 4.8 | 5 | 0.2 | 0 | 0 | 0 | 0 | 0.2 | realized (pair cash at pairing) | 0 | 0.20000000 | PILOT_PNL by_market 2026-11-22T19:39 |
| esports-22Nov | atc-sea-bol-udi-2026-11-22-bol | 6 | 6/6 | 5.72 | 6 | 0.28 | 0 | 0 | 0 | 0.52 | 0.28 | realized (pair cash at pairing) | 0 | 0.28000000 | PILOT_PNL by_market 2026-11-22T19:39 |
| esports-22Nov | atc-sea-sas-gen-2026-11-22-gen | 2 | 0/4 | 2.68 | 0 | 0 | -2.68 | 0 | 0 | 0.78 | -2.68 | settled | -2.6800 | -2.68000000 | PILOT_PNL by_market 2026-11-22T19:39 |
| c04 | aec-nba-det-atl-2026-11-22 | 8 | 8/8 | 7.46 | 8 | 0.54 | 0 | 0 | 0 | 0 | 0.54 | realized (pair cash at pairing) | 0 | 0.54000000 | PILOT_PNL by_market 2026-11-23T13:37 |
| c05 | aec-atp-gabdeb-sankop-2026-11-23 | 5 | 4/4 | 3.81 | 4 | 0.19 | 0 | 0 | 0 | 0 | 0.19 | realized (pair cash at pairing) | 0 | 0.19000000 | PILOT_PNL by_market 2026-11-23T23:58 |
| c05 | aec-atp-karpol-benwei-2026-11-23 | 2 | 1/1 | 0.96 | 1 | 0.04 | 0 | 0 | 0 | 0 | 0.04 | realized (pair cash at pairing) | 0 | n/a (flat, not settled by ledger) | PILOT_PNL by_market 2026-11-23T23:58 |
| c05 | aec-atp-robstr-tiaper-2026-11-23 | 2 | 2/2 | 1.9 | 2 | 0.1 | 0 | 0 | 0 | 0 | 0.1 | realized (pair cash at pairing) | 0 | 0.10000000 | PILOT_PNL by_market 2026-11-23T23:58 |
| c06 | aec-atp-cescru-joagui-2026-11-23 | 2 | 1/1 | 0.97 | 1 | 0.03 | 0 | 0 | 0 | 0 | 0.03 | realized (pair cash at pairing) | 0 | n/a (flat, not settled by ledger) | PILOT_PNL by_market 2026-11-24T04:09 |
| c07 | aec-atp-juagom-bengeo-2026-11-23 | 1 | 0/1 | 0.44 | 0 | 0 | -0.44 | 0 | 0 | 0 | -0.44 | settled | -0.4400 | -0.44000000 | PILOT_PNL by_market 2026-11-24T20:58 |
| c07 | aec-atp-juaoso-olibon-2026-11-23 | 2 | 1/1 | 0.96 | 1 | 0.04 | 0 | 0 | 0 | 0 | 0.04 | realized (pair cash at pairing) | 0 | 0.04000000 | PILOT_PNL by_market 2026-11-24T20:58 |
| c07 | aec-atp-matsca-wisabd-2026-11-24 | 2 | 1/1 | 0.94 | 1 | 0.06 | 0 | 0 | 0 | 0 | 0.06 | realized (pair cash at pairing) | 0 | 0.06000000 | PILOT_PNL by_market 2026-11-24T20:58 |
| c07 | aec-atp-samher-yanale-2026-11-23 | 1 | 0/1 | 0.61 | 0 | 0 | -0.61 | 0 | 0 | 0 | -0.61 | settled | -0.6100 | -0.61000000 | PILOT_PNL by_market 2026-11-24T20:58 |
| c07 | aec-atp-axenef-alarub-2026-11-24 | 1 | 0/1 | 0.45 | 0 | 0 | -0.45 | 0 | 0 | 0 | -0.45 | settled | -0.4500 | -0.45000000 | PILOT_PNL by_market 2026-11-24T23:38 |
| c07 | aec-atp-jiecui-benhas-2026-11-22 | 1 | 1/0 | 0.51 | 0 | 0.03 | 0 | 0 | 0 | 0 | 0.03 | settled (via ledger/settlement) | 0 | 0.03000000 | ledger attested (VENUE_FILLS) 11-25; completed later as a pair |
| c07 | aec-setkameua-korvol-kozden-2026-11-25 | 1 | 1/0 | 0.63 | 0 | 0 | -0.63 | 0 | 0 | 0 | -0.63 | settled | -0.6300 | -0.63000000 | PILOT_PNL by_market 2026-11-25T13:17 |
| c07 | aec-utr-carjem-caltes-2026-11-23 | 2 | 0/2 | 0.9 | 0 | 0 | -0.9 | 0 | 0 | 0 | -0.9 | settled | -0.9000 | -0.90000000 | PILOT_PNL by_market 2026-11-25T13:17 |
| c07 | aec-utr-traemm-zylame-2026-11-23 | 11 | 5.00/5 | 4.62 | 5.00 | 0.38 | 0 | 0 | 0 | 0 | 0.38 | realized (pair cash at pairing) | 0 | 0.38000000 | PILOT_PNL by_market 2026-11-25T13:17 |
| c07 | aec-atp-joagui-lucamb-2026-11-25 | 1 | 2/0 | 0.84 | 0 | 0 | -0.84 | 0 | 0 | 0 | -0.84 | settled | -0.8400 | -0.84000000 | PILOT_PNL by_market 2026-11-25T23:32 |
| c07 | aec-atp-matalm-carzar-2026-11-22 | 2 | 1/1 | 0.97 | 1 | 0.03 | 0 | 0 | 0 | 0 | 0.03 | realized (pair cash at pairing) | 0 | n/a (flat, not settled by ledger) | PILOT_PNL by_market 2026-11-25T23:32 |
| c07 | aec-setkameua-shyole-tymole-2026-11-25 | 1 | 0/1 | 0.36 | 0 | 0 | -0.36 | 0 | 0 | 0 | -0.36 | settled | -0.3600 | -0.36000000 | PILOT_PNL by_market 2026-11-25T23:32 |
| c07 | aec-utr-ciugab-mentad-2026-11-24 | 1 | 0/2 | 1.78 | 0 | 0 | 0.22 | 0 | 0 | 0 | 0.22 | settled | 0.2200 | 0.22000000 | PILOT_PNL by_market 2026-11-25T23:32 |
| c07 | aec-utr-dolhey-monmic-2026-11-24 | 3 | 2/1 | 1.26 | 1 | 0.03 | -0.29 | 0 | 0 | 0 | -0.26 | settled | -0.3000 | -0.26000000 | PILOT_PNL by_market 2026-11-25T23:32 |
| c07 | aec-utr-garcar-borvic-2026-11-23 | 2 | 4/0 | 2.6 | 0 | 0 | -2.6 | 0 | 0 | 0 | -2.6 | settled (via ledger/settlement) | -2.6000 | -2.60000000 | SETTLEMENT_RECORDED px 0 (11-26 09:36); ledger -2.60; venue -2.60 |
| c07 | aec-utr-gubtri-mcdcia-2026-11-23 | 3 | 0.97/2 | 1.2499 | 0.97 | 0.0291 | -0.309 | 0 | 0 | 0 | -0.2799 | settled | -0.3090 | -0.27990000 | PILOT_PNL by_market 2026-11-25T23:32 |
| c07 | aec-utr-viebru-jarnic-2026-11-24 | 2 | 1/1 | 0.96 | 1 | 0.04 | 0 | 0 | 0 | 0 | 0.04 | realized (pair cash at pairing) | 0 | n/a (flat, not settled by ledger) | PILOT_PNL by_market 2026-11-25T23:32 |
| c07 | aec-utr-quioli-kimeli-2026-11-23 | 4 | 2/2 | 1.86 | 2 | 0.14 | 0 | 0 | 0 | 0 | 0.14 | realized (pair cash at pairing) | 0 | 0.14000000 | PILOT_PNL by_market 2026-11-25T23:54 |
| c07 | aec-atp-jaskub-carove-2026-11-25 | 3 | 4/1 | 2.23 | 1 | 0.03 | -1.26 | 0 | 0 | 0.01 | -1.23 | settled (via ledger/settlement) | -1.2500 | -1.23000000 | SETTLEMENT_RECORDED px 0 (11-26 02:03); ledger attested -1.23; venue -1.25 |
| c07 | aec-atpdb-delanedelane-falcksuarez-2026-11-25 | 1 | 0/0.34 | 0.1836 | 0 |  |  | 0 | 0 | 0.59 | 0.0476 | settled (via ledger/settlement) | 0 | 0.04760000 | ledger attested +0.0476 (11-26); venue 0; bot window open |
| c07 | aec-setkameua-slomyk-fasiva-2026-11-26 | 2 | 3.18/0 | 1.59 | 0 |  |  | 0 | 0 | 0.1 | 1.12 | settled (via ledger/settlement) | 1.0900 | 1.12000000 | ledger attested +1.12; venue +1.09; bot window open |
| c07 | aec-atpdb-alvvalflores-alvesperez-2026-11-26 | 7 | 4.00/6 | 4.35 | 4.00 | 0.21 | -0.56 | 0 | 0 | 0.3 | -0.35 | settled | -0.5200 | -0.35000000 | PILOT_PNL by_market 2026-11-26T23:18 |
| c07 | aec-atp-timleg-karpol-2026-11-25 | 6 | 4/4 | 3.82 | 4 | 0.18 | 0 | 0 | 0 | 0 | 0.18 | realized (pair cash at pairing) | 0 | 0.18000000 | PILOT_PNL by_market 2026-11-27T13:31 |
| c07 | aec-setkameua-kobvit-khaser-2026-11-27 | 2 | 1/1 | 0.72 | 1 | 0.28 | 0 | 0 | 0 | 0 | 0.28 | realized (pair cash at pairing) | 0 | 0.28000000 | PILOT_PNL by_market 2026-11-27T13:31 |
| c07 | aec-setkameua-kolval-volyur-2026-11-27 | 2 | 1/1 | 0.97 | 1 | 0.03 | 0 | 0 | 0 | 0 | 0.03 | realized (pair cash at pairing) | 0 | 0.0300 | PILOT_PNL by_market 2026-11-27T13:31 |
| c07 | aec-setkameua-kuzdmy-kurole-2026-11-27 | 4 | 2/2 | 1.81 | 2 | 0.19 | 0 | 0 | 0 | 0 | 0.19 | realized (pair cash at pairing) | 0 | 0.1900 | PILOT_PNL by_market 2026-11-27T13:31 |
| c07 | aec-setkameua-paryur-stoole-2026-11-27 | 6 | 0/8.95 | 4.1221 | 0 | 0 | -4.1221 | 0 | 0 | 0 | -4.1221 | settled | -4.1221 | -4.12210000 | PILOT_PNL by_market 2026-11-27T13:31 |
| c07 | aec-setkameua-savvol-hryevh-2026-11-27 | 6 | 1/6.69 | 3.5555 | 1 | 0.0348 | -2.5903 | 0 | 0 | 0 | -2.5555 | settled | -2.5555 | -2.55550000 | PILOT_PNL by_market 2026-11-27T13:31 |
| c07 | aec-setkameua-sydvik-dunvol-2026-11-27 | 8 | 3.45/3.45 | 3.3155 | 3.45 | 0.1345 | 0 | 0 | 0 | 0 | 0.1345 | realized (pair cash at pairing) | 0 | 0.134500 | PILOT_PNL by_market 2026-11-27T13:31 |
| c07 | aec-atpdb-fominkrutyk-ovcharwhiteh-2026-11-27 | 4 | 2/2.00 | 1.93 | 2 | 0.07 | 0 | 0 | 0 | 0 | 0.07 | realized (pair cash at pairing) | 0 | 0.070000 | PILOT_PNL by_market 2026-11-27T20:27 |
| c07 | aec-setkameua-kohboh-zendmy-2026-11-27 | 4 | 2.00/2 | 1.8425 | 2.00 | 0.1575 | 0 | 0 | 0 | 0 | 0.1575 | realized (pair cash at pairing) | 0 | 0.157500 | PILOT_PNL by_market 2026-11-27T20:27 |
| c07 | aec-wtadb-brancaoz-mcgiffosborn-2026-11-27 | 3 | 2/2 | 1.94 | 2 | 0.06 | 0 | 0 | 0 | 0 | 0.06 | realized (pair cash at pairing) | 0 | 0.0600 | PILOT_PNL by_market 2026-11-28T00:11 |
| c08 | aec-atpdb-aregonreyvar-ambroggomez-2026-11-27 | 2 | 1/1 | 0.97 | 1 | 0.03 | 0 | 0 | 0 | 0 | 0.03 | realized (pair cash at pairing) | 0 | n/a (flat, not settled by ledger) | PILOT_PNL by_market 2026-11-28T15:27 |
| c08 | aec-setkameua-beldmy-kvaiho-2026-11-28 | 3 | 1.85/0 | 0.6955 | 0 | 0 | -0.6955 | 0 | 0 | 0 | -0.6955 | settled | -0.6955 | -0.69550000 | PILOT_PNL by_market 2026-11-28T15:27 |
| c08 | aec-setkameua-bokrom-priser-2026-11-28 | 7 | 3.30/2.30 | 2.7062 | 2.30 | 0.0644 | 0.5294 | 0 | 0 | 0 | 0.5938 | settled | 0.5200 | 0.59380000 | PILOT_PNL by_market 2026-11-28T15:27 |
| c08 | aec-setkameua-kanden-kotand-2026-11-28 | 2 | 1/1 | 0.97 | 1 | 0.03 | 0 | 0 | 0 | 0 | 0.03 | realized (pair cash at pairing) | 0 | 0.0300 | PILOT_PNL by_market 2026-11-28T15:27 |
| c08 | aec-setkameua-makyar-karole-2026-11-28 | 4 | 0/3.55 | 1.742 | 0 | 0 | -1.742 | 0 | 0 | 0 | -1.742 | settled | -1.7420 | -1.74200000 | PILOT_PNL by_market 2026-11-28T15:27 |
| c08 | aec-setkameua-masyev-cherom-2026-11-28 | 7 | 3/3.00 | 2.7976 | 3 | 0.2024 | 0 | 0 | 0 | 0 | 0.2024 | realized (pair cash at pairing) | 0 | 0.202400 | PILOT_PNL by_market 2026-11-28T15:27 |
| c08 | aec-setkameua-plivol-kovnaz-2026-11-28 | 4 | 2/2.00 | 1.94 | 2 | 0.06 | 0 | 0 | 0 | 0 | 0.06 | realized (pair cash at pairing) | 0 | 0.060000 | PILOT_PNL by_market 2026-11-28T15:27 |
| c09 | aec-cfb-cmich-ballst-2026-11-28 | 6 | 3/3 | 2.795 | 3 | 0.205 | 0 | 0 | 0 | 0 | 0.205 | realized (pair cash at pairing) | 0 | 0.2050 | PILOT_PNL by_market 2026-11-28T21:28 |
| c09 | aec-cfb-ncst-ncar-2026-11-28 | 2 | 1/1 | 0.97 | 1 | 0.03 | 0 | 0 | 0 | 0 | 0.03 | realized (pair cash at pairing) | 0 | n/a (flat, not settled by ledger) | PILOT_PNL by_market 2026-11-28T21:28 |
| c10 | aec-cfb-kan-okst-2026-11-28 | 2 | 1/1 | 0.97 | 1 | 0.03 | 0 | 0 | 0 | 0 | 0.03 | realized (pair cash at pairing) | 0 | 0.0300 | PILOT_PNL by_market 2026-11-29T05:22 |
| c10 | aec-cfb-okl-missr-2026-11-28 | 3 | 2/2 | 1.94 | 2 | 0.06 | 0 | 0 | 0 | 0 | 0.06 | realized (pair cash at pairing) | 0 | 0.0600 | PILOT_PNL by_market 2026-11-29T05:22 |
| c10 | aec-cfb-sdst-washst-2026-11-28 | 2 | 2/2 | 1.94 | 2 | 0.06 | 0 | 0 | 0 | 0 | 0.06 | realized (pair cash at pairing) | 0 | n/a (flat, not settled by ledger) | PILOT_PNL by_market 2026-11-29T05:22 |
| c10 | aec-cfb-tulane-sfl-2026-11-28 | 3 | 2/2 | 1.9 | 2 | 0.1 | 0 | 0 | 0 | 0 | 0.1 | realized (pair cash at pairing) | 0 | 0.1000 | PILOT_PNL by_market 2026-11-29T05:22 |
| c11 | aec-cfb-sacst-hawaii-2026-11-28 | 5 | 3/3 | 2.88 | 3 | 0.12 | 0 | 0 | 0 | 0 | 0.12 | realized (pair cash at pairing) | 0 | 0.1200 | PILOT_PNL by_market 2026-11-29T17:39 |
| c12 | aec-nfl-nyg-ind-2026-11-29 | 2 | 1/1 | 0.955 | 1 | 0.045 | 0 | 0 | 0 | 0 | 0.045 | realized (pair cash at pairing) | 0 | n/a (flat, not settled by ledger) | PILOT_PNL by_market 2026-11-29T20:48 |
| c12 | aec-nhl-min-chi-2026-11-29 | 1 | 1/0 | 0.64 | 0 | 0.03 | 0 | 0 | 0 | 0 | 0.03 | settled (via ledger/settlement) | 0 | 0.0300 | second window paired_flat; ledger SIBLING_FEED confirmed +0.03 |
| c13 | aec-setkamecz-dufjak-sabdav-2026-11-30 | 1 | 0.53/0 | 0.2173 | 0 | 0 | -0.2173 | 0 | 0 | 0 | -0.2173 | settled | -0.2173 | -0.21730000 | PILOT_PNL by_market 2026-11-30T15:49 |
| c13 | aec-setkamecz-kucvik-skyant-2026-11-30 | 3 | 1.68/1.68 | 1.6152 | 1.68 | 0.0648 | 0 | 0 | 0 | 0 | 0.0648 | realized (pair cash at pairing) | 0 | 0.064800 | PILOT_PNL by_market 2026-11-30T15:49 |
| c13 | aec-setkamecz-vysmar-burvol-2026-11-30 | 1 | 0.1/0 | 0.041 | 0 | 0 | 0.059 | 0 | 0 | 0 | 0.059 | settled (via ledger/settlement) | 0.0590 | 0.05900000 | SETTLEMENT_RECORDED px 1; ledger +0.059; venue +0.059 |
| c14 | aec-atp-alvmez-stehai-2026-11-30 | 1 | 0/2 | 0.4 | 0 | 0 | 1.6 | 0 | 0 | 0 | 1.6 | settled | 1.6000 | 1.60000000 | PILOT_PNL by_market 2026-12-01T18:55 |
| c14 | aec-atp-fedcar-fedzeb-2026-11-30 | 2 | 2/2 | 1.86 | 2 | 0.14 | 0 | 0 | 0 | 0 | 0.14 | realized (pair cash at pairing) | 0 | n/a (flat, not settled by ledger) | PILOT_PNL by_market 2026-12-01T18:55 |
| c14 | aec-atp-jesflo-patalv-2026-11-30 | 4 | 8/0 | 3.64 | 0 | 0 | -3.64 | 0 | 0 | 0 | -3.64 | settled | -3.6400 | -3.64000000 | PILOT_PNL by_market 2026-12-01T18:55 |
| c14 | aec-atp-willei-dieflo-2026-11-30 | 2 | 0/4 | 2.9 | 0 | 0 | 1.1 | 0 | 0 | 0 | 1.1 | settled | 1.1000 | 1.10000000 | PILOT_PNL by_market 2026-12-01T18:55 |
| c14 | aec-setkamecz-mylmat-durrom-2026-11-30 | 1 | 0.92/0 | 0.4324 | 0 | 0 | -0.4324 | 0 | 0 | 0 | -0.4324 | settled | -0.4324 | -0.43240000 | PILOT_PNL by_market 2026-12-01T18:55 |
| c14 | aec-setkamecz-mylmat-mardom-2026-11-30 | 4 | 0/6.8 | 3.08 | 0 | 0 | -3.08 | 0 | 0 | 0 | -3.08 | settled | -3.0800 | -3.08000000 | PILOT_PNL by_market 2026-12-01T18:55 |
| c14 | aec-wta-darkho-jespon-2026-11-29 | 1 | 2/0 | 0.54 | 0 | 0 | -0.54 | 0 | 0 | 0 | -0.54 | settled | -0.5400 | -0.54000000 | PILOT_PNL by_market 2026-12-01T18:55 |
| c14 | aec-wta-manleo-teokos-2026-11-29 | 2 | 4/0 | 0.98 | 0 | 0 | -0.98 | 0 | 0 | 0 | -0.98 | settled | -0.9800 | -0.98000000 | PILOT_PNL by_market 2026-12-01T18:55 |
| c14 | atc-lal-esp-get-2026-11-30-get | 2 | 4/0 | 0.82 | 0 | 0 | -0.82 | 0 | 0 | 0 | -0.82 | settled | -0.8200 | -0.82000000 | PILOT_PNL by_market 2026-12-01T18:55 |
| c14 | atc-sea-lec-ata-2026-11-30-ata | 1 | 0/2 | 0.5 | 0 | 0 | -0.5 | 0 | 0 | 0 | -0.5 | settled | -0.5000 | -0.50000000 | PILOT_PNL by_market 2026-12-01T18:55 |
| 1Dec-NBA | aec-nba-ind-cle-2026-12-01 | 3 | 0/3 | 1.42 | 0 | 0 | -1.42 | 0 | 0 | 0 | -1.42 | settled | -1.4200 | -1.42000000 | PILOT_PNL by_market 2026-12-02T03:08 |
| c12 | aec-nba-den-tor-2026-11-29 | 2 | 1/1 | 0.97 | 1 | 0.03 | 0 | 0 | 0 | 0 | 0.03 | realized (pair cash at pairing) | 0 | n/a (flat, not settled by ledger) | FILL 11-30T00:24:43Z YES 0.55 + 00:27:12Z NO 0.42 (after the window's last PILOT_PNL line) |


### 2.1 Cross-checks

- **Against the ledger.** 62 of the 72 markets have an `L5_LIVE_SETTLED`
  line on the account-ledger service. Their ledger final values sum to
  **-$23.5201**. The bot's figures for the same 62 markets also sum to
  **-$23.5201**. No market differs by more than half a cent. The other 10
  markets were flat paired markets with no position for the ledger to
  settle; their pair cash is +$0.475 (karpol-benwei, cescru-joagui,
  matalm-carzar, viebru-jarnic, aregonreyvar-ambroggomez, ncst-ncar,
  sdst-washst, nyg-ind, fedcar-fedzeb, den-tor).
- **Against the venue activity feed.** Where the venue figure is non-zero it
  equals the bot's residual result, except where a later pair changed the
  average cost (dolhey-monmic, jaskub-carove, slomyk-fasiva, alvesperez,
  savvol-hryevh, bokrom-priser; differences of 1c to 7c, in both directions).
  The venue figure omits pair cash by construction, so it is not a full P&L
  for any market.
- **Against the bot's cash meter.** In every window without manual activity
  the account's cash change equals the bot's realized figure, including pair
  cash (`PILOT_PNL.cash`, `unexplained_usd` 0): c07 window 26 Nov 23:45Z
  -$5.8631 = -$5.8631; c08 -$1.5213; c09 +$0.235; c10 +$0.25; c11 +$0.12;
  c13 -$0.1935. This confirms pair cash as real cash at pairing.
  Configuration D shows cash -$6.0424 against -$7.1524 explained
  (+$1.11 unexplained). The 1 Dec 20:00Z to 2 Dec 03:08Z window shows cash
  +$4.253 against -$1.42 explained (+$5.673 unexplained). The account is
  shared with the owner's manual trading and receives reward credits, so
  these residuals are not attributed here.

### 2.2 Account-wide readings (ledger service)

These fields were extracted by script from the ledger heartbeat at
2 Dec 03:26:20Z. The line itself is not reproduced.

| Field | Value | Note |
|---|---|---|
| available cash (`/v1/account/balances`) | $300.189 | same as the bot's `PILOT_PNL.cash.cash_usd` 2 Dec 03:08Z |
| all-time realized, attributed | -$74.2812 | `verified_l5_status` UNPROVEN_LEGACY_ATTRIBUTION; L5_STATUS (1 Dec) cites "about -$74.96" |
| UTC day 2 Dec realized | -$0.6296 | = ind-cle -1.42 + manual atl-mia prop +0.7904 |
| realized by origin | SPORTS -$17.8785 (54 mkts), MANUAL -$12.76 (4), BTC15M -$3.6173 (193), BTC5M $0 (0), UNKNOWN -$118.729 (298, of which 119 valued at the $1/contract upper bound) | the origin sum (-$152.98) is a different basis from the attributed total; the SPORTS origin does not equal the bot's -$23.52 for its 62 ledger-settled markets, so origin tags are not a reliable bot/manual split |
| venue basis (270 markets) | venue P&L -$57.4922, booked -$56.6516, fees $0.52, 46 VENUE_INCOMPLETE, 56 phantom positions | lifetime, account-wide, report only |

A full cash bridge from the 22 Nov cash ($319.26 at 22 Nov 20:03Z per
`PILOT_PNL.cash.baseline`) to $300.19 cannot be closed from these sources.
Deposits and withdrawals are not in any line read, and reward credits and
manual round trips land at different times.

## 3. Rewards: what was PAID, and why so little

### 3.1 Every reward row dated 19 Nov or later

The venue rows carry only `reward`, `programType` (always
`liquidityProgram`), `marketSlug`, `date` and `status`. They have **no
program id and no skip reason**. `REWARD_CHECK.rows_brief` logs the 50 newest
rows. On 2 Dec 03:06Z those 50 run from 30 Nov back to 18 Nov, so the list
below is complete for dates from 19 Nov. Totals at that time: 218 rows, PAID
127 / $25.10, SKIPPED 91 / $5.02, PENDING 0.

| Date | Market | Bot filled? | Status | $ |
|---|---|---|---|---|
| 21 Nov | aec-valorant-ele-tse, aec-valorant-w7m-man | no | SKIPPED | 0.02 each |
| 22 Nov | atc-sea-bol-udi-…-bol | yes (6 pairs) | **PAID** | 0.52 |
| 22 Nov | atc-sea-sas-gen-…-gen | yes (residual, -2.68) | **PAID** | 0.78 |
| 25 Nov | aec-atpdb-delanedelane-falcksuarez | yes | **PAID** | 0.59 |
| 25 Nov | aec-setkameua-slomyk-fasiva | yes | **PAID** | 0.10 |
| 25 Nov | aec-atp-jaskub-carove | yes | **PAID** | 0.01 |
| 25 Nov | aec-setkameua-tebyar-paryur | no | **PAID** | 0.01 |
| 25 Nov | shyole-tymole (setkameua) | yes | SKIPPED | 0.01 |
| 25 Nov | 5 utr markets (boymel-gobvic, dolhey-monmic, feragu-tistom, kawgab-duadan, measof-markat) | dolhey yes, others no | SKIPPED | 0.02, 0.02, 0.05, 0.01, 0.04 |
| 26 Nov | aec-atpdb-alvvalflores-alvesperez | yes | **PAID** | 0.30 |
| 26 Nov | 3 setkameua (hnorom-abaspa, kolval-volyur, paryur-stoole) | kolval, paryur yes | SKIPPED | 0.01, 0.04, 0.02 |
| 27 Nov | 6 atpdb, 6 setkameua, 1 wtadb | 6 of 13 filled | SKIPPED (all) | 0.67 total |
| 29 Nov | aec-nhl-min-chi, aec-setkamecz-vanmir-dvoada | min-chi yes | SKIPPED | 0.01 each |
| 30 Nov | aec-setkamecz-skyant-akoart, atc-sea-lec-ata | lec-ata yes | SKIPPED | 0.10, 0.01 |

PAID in scope: 7 rows, **$2.31**. This equals the change in PAID from
$22.79 (120 rows, 24 Nov 00:49Z) to $25.10 (127 rows, 2 Dec 02:47Z), so
**$22.79 of the $25.10 lifetime PAID was earned on market-days 15-18 Nov,
before these campaigns.** SKIPPED in scope: 28 rows, $1.06. No row exists
for any market-day 23, 24 or 28 Nov, or 1 Dec. **Every row dated 27 Nov or
later is SKIPPED.**

Timing: the 22 Nov rows went from PENDING to PAID by 24 Nov 19:29Z. The
25-26 Nov rows stayed PENDING until 1-2 Dec (29 PENDING rows, $1.92, at
1 Dec 05:55Z). They then resolved to 5 PAID ($1.01) and 26 SKIPPED, with no
PENDING left.

### 3.2 Why the rewards are low

1. **Most filled markets had no reward row at all.** 53 of the 72 filled
   markets have no row (all 8 CFB, 4 NBA, 1 NFL, 17 ATP, 7 UTR, 8+5 table
   tennis, 2 WTA, 1 LaLiga). Only 19 filled markets have a row. Another 16
   rows are on markets where the bot rested but never filled.
2. **Our share of the pool was negligible when we did rest.** For the only
   reward-program market of reward day 1 Dec, aec-nba-ind-cle
   (`nba_regular_moneyline_live_20261125`, live pool $30), the
   `REWARD_LEDGER` at 2 Dec 03:16Z shows:
   - 388 resting contract-seconds, 89 of them qualifying;
   - nothing resting for 4,908 s;
   - own score 0.48 against a competing score of 363,675 (competing depth
     about 450,442);
   - average pool share 1e-6, projected $0.000, below the $1 minimum.
   The other three 1 Dec groups (ATP live, table tennis day-of and live)
   had 0 resting seconds. Totals for the day: 388 resting / 89 qualifying
   contract-seconds against 43,646 s with nothing resting.
3. **Resting behind the best price mostly did not qualify.** On ind-cle,
   qualifying contract-seconds by ticks from best were:
   - 0 ticks: 83.4 of 83.4;
   - 1 tick: 0 of 95.0;
   - 2 ticks: 0 of 101.1;
   - 3 ticks: 0 of 73.6;
   - 4 ticks: 5.9 of 5.9.
   The one-tick-behind and ladder offsets earned nothing in this sample.
   Across the trading lane the heartbeat (`reward_led`, 2 Dec 03:22Z)
   reports 82 markets, 91.9 resting contract-hours, 7,068 qualifying seconds
   and 44.71 filled contracts. The line does not state the period covered.
4. **Size and minimums.** The bot quotes 2-3 contracts (`boot` rn1 qty 3;
   Route B settings qty 2; `reward_caps.qty` 5). Competing depth is in the
   hundreds of thousands. The ledger's $1 minimum per program/period/day
   could not be reached by any 1 Dec group. The day's 4 groups were all
   below the minimum, with $1.00 shortfall each.
5. **The SKIPPED rule is not identified.** Rows of $0.01 were PAID on
   25 Nov while other $0.01-$0.05 rows on the same date were SKIPPED. Both
   25 Nov ($0.86 of rows) and 26 Nov ($0.37) are below an account-day $1
   but were partly paid. So neither a per-row nor an account-day $1 minimum
   explains the split. The ledger itself lists `minimum_aggregation_scope`
   and `reward_row_to_programme_period_mapping` as unverified, and the
   venue row has no reason or program field. A per-program minimum remains
   possible (the 22 Nov esports pair summed to $1.30 and was paid) but
   cannot be tested without program ids on the rows.
6. **Rewards cannot offset the trading loss at this scale.** In scope,
   PAID $2.31 against a settled trading loss of $23.05. The paid markets
   include sas-gen (+$0.78 PAID, -$2.68 settled residual).

### 3.3 Accuracy of our reward accounting

| Check | Result | Evidence |
|---|---|---|
| ledger `paid_usd` equals the sum of PAID rows | **Yes**, at the level of the venue total: `REWARD_LEDGER.venue_rows.paid_usd` "25.1000000000000002" (n_paid 127) equals `REWARD_CHECK.by_status.PAID` (127, same string), and both come from the same response. All 127 rows cannot be re-summed independently, because only 50 rows per check are logged. The union of every logged row gives 85 rows (52 PAID $12.82, 33 SKIPPED $1.55). The 7 in-scope PAID rows reconcile exactly to the $2.31 change in the total. | `REWARD_CHECK` 24 Nov to 2 Dec; `account/reward_rows.csv` on `data/l5-sports-evidence` |
| projected leaking into P&L | **No leak found.** `CAMPAIGN_ECONOMICS.net_realized_usd` = settled trading + `rewards_paid_usd` only (its label); `PILOT_PNL` has no reward input; `REWARD_LEDGER` label "THEORETICAL except venue_rows.paid_usd", `calibration_applied` 0; `REWARD_LEDGER_RANK` `wired_into_selection` false; heartbeat `reward_label` "program rewards THEORETICAL; not in P&L"; `CRYPTO_PNL` "MODELLED, never money" | lines of 2 Dec 03:08-03:22Z |
| PAID attributed to campaigns | **Under-attributed.** `CAMPAIGN_ECONOMICS.rewards_paid_usd` is 0 for every campaign. The $2.30 PAID on bot-filled markets was credited on 24 Nov and 1-2 Dec, outside the window of any campaign line. `REWARD_LEDGER` reports all $25.10 PAID as `rows_outside_ledger_usd` (its tracking starts 30 Nov). No log line attributes the in-scope PAID to a campaign; this document does it by market. | `CAMPAIGN_ECONOMICS` 27 Nov to 2 Dec |
| campaign net excludes pair cash | **Inconsistency.** `CAMPAIGN_ECONOMICS.settled_trading_usd` / `net_realized_usd` count venue-resolved residuals only. Configuration D: -$7.2924 vs cash basis -$7.1524. 26 Nov 23:45Z window: -$6.6776 vs -$5.8631. `realized_cash_basis_usd` is the figure the cash meter confirms. Quote `realized_cash_basis_usd` (plus PAID) as the campaign result. | `CAMPAIGN_ECONOMICS`, `PILOT_PNL.cash` |
| `REWARD_CHECK.rows_on_our_markets` | **Misleading field.** It has read 50 on every line since 24 Nov because the rows are cut to 50 before filtering to our markets (`reward_check` in `src/pmus_sports_two_sided.py`). It is not a count of rows on our markets. | code on `dev/l5-favorite-simple`; `REWARD_CHECK` lines |
| amount precision | Status totals are float sums printed as strings ("25.1000000000000002"); harmless at this size, but not Decimal | `REWARD_CHECK` |
| venue `ACCOUNT_AUDIT` "settled realized" | -$57.3487 lifetime (79 markets since 14 Nov) excludes pair cash on flat markets, because venue trade rows lack realizedPnl. Do not quote it as total realized P&L. | `ACCOUNT_AUDIT` 2 Dec 03:08Z |

## 4. Outstanding inventory

- **Bot:** none. `PILOT_PNL` 2 Dec 03:08Z: outstanding_contracts 0,
  open_residual_worst 0. `ACCOUNT_AUDIT`: `6_unmatched_cost_open_usd` 0.0000
  and `6_unmatched_cost_pending_resolution_usd` 0.0000, source
  `venue_reconciled`; `settled_lookups_pending` 0.
- **Manual:** aec-nba-atl-mia-2026-12-01 (owner, NO 0.9 contracts, average
  0.3022). `L5_LIVE_SETTLED` 2 Dec 03:08:15Z records yes_value 0 with a
  settlement value of 0 and **no attestation**. It is not counted. If the
  owner's NO position was held to settlement, the attested figure would be
  positive.
- **Account-wide legacy:** the ledger's venue basis lists 56 phantom
  positions and 46 VENUE_INCOMPLETE markets (lifetime, report only). None is
  a bot market in this window.

## 5. Owner manual trades (separate from the bot)

| Market | Trades / contracts | Result | Label | Source |
|---|---|---|---|---|
| aec-nhl-veg-edm-2026-11-24 | 2 / 70.92 | **+$6.56** | settled (attested VENUE_ROUND_TRIP_CLOSED_BEFORE_SETTLEMENT) | `L5_VENUE_COST_ATTESTATION` 26 Nov 16:11:30Z |
| aec-cbb-duke-uconn-2026-11-25 | 2 / 938, avg 0.97 | **-$20.63** | settled (attested round trip) | same; the raw `L5_LIVE_SETTLED` 26 Nov 02:26Z value was -$469 at the $1/share bound before attestation |
| aec-atp-radtur-andche-2026-11-30 | 22 / 4.20 | **+$0.49** | settled (attested round trip) | attestation 1 Dec 21:29:16Z |
| aec-cs2-nti-dnt-2026-12-01 | 17 / 11.68 | **+$0.82** | settled (attested round trip) | attestation 1 Dec 20:28:03Z |
| astatc-nba-atl-mia-2026-12-01-pts-jaljoh-gte20 | 8 / 5.31, avg 0.8511 | **+$0.7904** | settled (attested) | `L5_LIVE_SETTLED` 2 Dec 03:00:10Z; attestation 2 Dec 03:19:16Z; `MANUAL_FILL_STUDY` 03:08Z realized 0.7904 |
| aec-nba-atl-mia-2026-12-01 | 7 / 0.90 NO | not counted | pending attestation | `L5_LIVE_SETTLED` 03:08:15Z; `MANUAL_ORDER_IDS` |
| **Total attested** | | **-$11.9696** | | |

The ledger's MANUAL origin reads -$12.76 over 4 markets. That is these
markets without the atl-mia prop, which appears in the 2 Dec day figure.

## 6. Data gaps and limits

- Railway `get-logs` returns the newest 500 lines per query. `PILOT_PNL`,
  `SETTLEMENT_RECORDED` and `CAMPAIGN_ECONOMICS` were read from 22 Nov
  00:08Z, 24 Nov 04:17Z and 27 Nov 12:51Z respectively (the first
  `CAMPAIGN_ECONOMICS` line failed with an ImportError). `FILL` lines were
  read only from 30 Nov; earlier fills rely on the per-window `PILOT_PNL`
  lines and on `fills.csv` in the evidence dataset. Nothing before 22 Nov
  00:08Z is covered for the bot. 21 Nov is covered only by the ledger
  service (BTC 5-minute markets) and by the 21 Nov-dated games that settled
  on 22 Nov.
- `PILOT_PNL.by_market` covers each window up to its last line. Seven
  markets were open at that point: jiecui-benhas, garcar-borvic,
  jaskub-carove, delanedelane-falcksuarez, slomyk-fasiva, vysmar-burvol and
  min-chi (first window). They are resolved from ledger attestations or
  `SETTLEMENT_RECORDED`. For delanedelane and slomyk the pair/residual split
  is unknown, so only their net (+$0.0476, +$1.12, ledger attested) is used.
- `REWARD_CHECK` logs 50 rows per check, so PAID rows dated 15-18 Nov
  ($22.79) cannot be itemised here (85 of 218 rows recovered). The rows
  have no program id or skip reason.
- The `REWARD_LEDGER` window read covers 1 Dec 19:58Z to 2 Dec 03:22Z only.
  Earlier qualifying-time measurements for 22-30 Nov were not retrieved.
- The cash bridge is not closed (section 2.2). Deposits and withdrawals
  were not available in any source read.
- Ledger origin tags (SPORTS / MANUAL / UNKNOWN) do not match the bot's
  market list, so the bot/manual split here uses the bot's own market book
  plus the owner's `MANUAL_FILL_STUDY` list.
