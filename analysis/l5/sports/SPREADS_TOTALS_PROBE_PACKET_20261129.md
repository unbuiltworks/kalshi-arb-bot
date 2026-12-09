# Spreads and totals — bounded live probe packet (29 Nov 2026, 14:00Z)

Branch `dev/l5-sports-markets`. DEV only: nothing here is deployed and no limit changes. Every figure from a replay or evaluator is THEORETICAL.

**Recommendation.** The earliest defensible live validation is **Window C (30 Nov 00:10–04:00Z, Sunday Night Football)** for `nfl:spread:fg` and `nfl:total:fg`, on one condition: tonight's recording of the early and late NFL windows passes the readiness check below (one command, run at about 23:30Z). If it does not pass, the same packet applies to Window D (30 Nov 23:30Z–1 Dec 05:30Z) with whichever NFL / NBA families pass by then. The readiness check is built so that one NFL slate can satisfy it; it does not wait for a fill count.

## 1. Why 487 modelled orders produced 0 fills

Three causes, in order of weight. None of them is specific to the 3c width rule alone.

**Cause 1 — the policy never bids at the touch, and its bids live about 12 seconds.** Every modelled opening order on a line market rested one tick or more behind the US best bid, behind a median 300–1,250 contracts, and died after a median 12–20 s. To fill, the US ask had to fall at least 2c inside that life. The same is true of CFB moneylines on the same harness: **5 fills in 1,718 orders (0.3%)**. At that rate 487 line orders would be expected to produce 1.4 fills; observing 0 has a probability of about 25%. The zero is not evidence that line markets are worse than the moneylines we trade. It is what this quoting policy produces on any book over two hours.

| Book | Orders | Filled | At touch | 1 tick behind | 2+ ticks behind | Queue ahead (median) | Closest the ask came (median) | Ask within 1c at some point | Lifetime (median / p90) |
|---|---|---|---|---|---|---|---|---|---|
| CFB moneyline (28 Nov) | 1,718 | 5 | 0% | 32% | 68% | – | 2.5c | 11% | 15 s / 99 s |
| CFB spread | 205 | 0 | 0% | 30% | 70% | 558 | 2.5c | 22% | 12 s / 136 s |
| CFB total | 179 | 0 | 0% | 100% | 0% | 1,257 | 2.0c | 1% | 12 s / 124 s |
| NHL spread | 59 | 0 | 0% | 100% | 0% | 118 | 2.0c | 0% | 12 s / 88 s |
| NHL total | 19 | 0 | 0% | 100% | 0% | 312 | 2.0c | 0% | 20 s / 80 s |
| CBB spread / total | 18 / 7 | 0 | 0% | 100% | 0% | 479 / 1,050 | 4.0c / 2.0c | 0% | 16 s / 20 s |

**Cause 2 — the international line book is structurally wider than its moneyline book, so the fair exists about half as often.**

| Book | Intl width p25 / p50 / p75 / p90 | Intl ≤ 3c (share of time) | Intl ≤ 5c | Fair settled (share of open time) | Hours a bid rested |
|---|---|---|---|---|---|
| CFB moneyline (28 Nov) | 1 / 1 / 1 / 3c | 92% | 95% | 82% | 29.6 of 108.5 market-h |
| CFB spread | 1 / 3 / 11 / 58c | 53% | 60% | 41% | 2.4 of 11.9 |
| CFB total | 1 / 4 / 24 / 88c | 46% | 51% | 35% | 1.8 of 13.7 |
| NHL spread | 1 / 2 / 4 / 8c | 72% | 84% | 53% | 0.6 of 2.6 |
| NHL total | 1 / 3 / 6 / 13c | 50% | 68% | 38% | 0.2 of 2.0 |
| CBB spread / total | 3 / 4 / 7 / 98c | 27% / 20% | 65% / 47% | 20% / 11% | 0.2 / 0.1 of 2.0 |

In-play college and hockey line books are 1c wide a quarter of the time and 10c or more a quarter of the time. This is why "no fair" outnumbers every other reason on line markets, where "no edge at 2c" dominates on moneylines. NFL and NBA full-game line books were 1c wide in every pre-game sample; whether that holds in play is what tonight measures.

**Cause 3 — small sample.** 5.2 hours of resting bids across all line markets, against 29.6 on the moneyline tape.

Not causes: pauses suppress 14–26% of settled-fair time on line markets against 15% on moneylines (similar). The fair disagrees with the US mid by about 1c on average for both (0.9–1.5c on lines, 0.6c on moneylines) and the gap halves in 6–27 s. The late-game cutoff is not modelled by the harness on either book.

Detail: `market_types/DIAGNOSE_SAT_20261129.txt` (`diagnose.py`).

## 2. Market-specific rules, tuned on the Saturday tape only

A separate explicit evaluator (`rules.py`: one contract per fill, 3 s latency, gap guard, markouts against the US mid, settlement at the venue's result) compares maker-only rules that all use an international fair.

| Rule | Line markets: quote-hours | Fills (spread / total) | Fills per market-hour | US markout +30 s | CFB moneyline: fills per market-hour | US markout +30 s / +120 s |
|---|---|---|---|---|---|---|
| Production (mid − 2c, 3c width, one tick behind) | 27.9 | 1 / 0 | 0.03 | −5.3c (n = 1) | 0.17 | −1.67 ± 0.32c / −1.99 ± 1.01c |
| Join the touch (mid − 2c, 3c width) | 27.8 | 2 / 1 | 0.09 | −2.4 ± 2.9c | 0.17 | −1.86 ± 0.32c / −2.18 ± 0.98c |
| **Book edge − 2c** (YES ≤ intl best bid − 2c; no width refusal) | 42.3 | 1 / 0 | 0.03 | −5.3c (n = 1) | 0.15 | −1.14 ± 0.47c / −1.25 ± 1.19c |
| Book edge − 1c | 42.4 | 5 / 2 | 0.20 | −0.8 ± 1.5c | 0.36 | −0.83 ± 0.32c |
| Book edge − 0c (gauge only) | 42.3 | 22 / 15 | 1.08 | +0.0 ± 0.6c / −0.4 ± 1.2c | 1.98 | −0.66 ± 0.19c / −0.43 ± 0.29c |
| Lag entry (intl moved ≥ 1c our way, US has not) | 3.6 | 0 / 0 | 0 | – | 0 | – |

What this says:

1. **No rule tested shows positive markouts**, on line markets or on the moneylines we trade. A maker bid at fair − x is filled mostly when the price is moving through it: measured adverse selection on CFB moneylines is 1.7c at +30 s and 2.0c at +120 s for the production rule. That is the size of the 2c edge. **There is no evidence for an entry edge below 2c on any family, and none is proposed.** A larger edge would be the evidence-based direction, but on this tape it produces no fills to measure.
2. **Line markets are not measurably worse than moneylines.** On gauge fills (the only sample large enough) spreads are +0.0 ± 0.6c and totals −0.4 ± 1.2c at +30 s against −0.66 ± 0.19c on moneylines.
3. **The book-edge fair is the better way to handle a wide international book.** It never gives a higher bid than the mid rule, it replaces the 3c refusal with a lower price, and it adds 52% quote-hours (42.3 against 27.9). It did not add fills on this tape. Implemented as `PMUS_RN1_MKT_FAIR_MODE=book` (default `mid`), width limit 8c, 2c edge unchanged; the production shadow logs both rules side by side (`would` and `would_book`).
4. **Lag entry** quotes 4% of the time and filled nothing. Not pursued.
5. Spreads against totals, in play: the same picture for both. Pre-game was not recorded on Saturday.

Rule chosen for the probe: `mid` for NFL and NBA full-game lines (their international books are 1c wide, so the two modes coincide) — it is the rule already reviewed. `book` is the recommended mode for NHL and college lines when they are probed.

Detail: `market_types/RULES_SAT_20261129.txt`. Today's NFL / NBA / CBB recordings are the hold-out; nothing above was fitted to them.

## 3. Readiness criterion (replaces "20 fills on 10 games")

A bounded probe risks three things: trading the wrong contract or side, trading against a fair that is not there, and being picked off worse than on the book we already trade. Each has a check that quote counts, not fill counts, can satisfy.

| | Check | Threshold | Why it is enough |
|---|---|---|---|
| (a) hard gate | Every recorded, strictly resolved pair that has settled on both venues settled **the same way** | ≥ 6 pairs in the family, zero disagreements | Direct test of mapping, orientation and settlement equivalence. One disagreement = REJECT |
| (b) | In play, the international book is two-sided and inside the rule's width (3c `mid`, 8c `book`) | ≥ 50% of in-play time | Below that the family mostly sits out and a probe learns nothing |
| (c) | Adverse selection is not worse than on CFB moneylines: markout of gauge fills (a maker bid at min(US touch, international best bid), every time the US book reaches it) at +30 s and +120 s, against the moneyline benchmark on the same evaluator | ≥ 15 gauge fills; (family mean − benchmark mean) + 2 SE ≥ 0 at both horizons | The probe bids 2c below the gauge price, so its fills are a subset reached later. The gauge gives 20–40 observations per slate where the probe rule gives 0–3 |
| (d) | Worst case under the probe's limits | stated in section 5 | Not data-dependent |

`readiness.py <rec_dir> [--from <epoch>] [--mode mid|book]` prints the verdict per family.

Stated limits of the criterion: the thresholds (6, 50%, 15) were set after looking at the Saturday tape. Check (c) is a "not significantly worse" test with a standard error of 1–2c, so it cannot exclude 1–2c of extra adverse selection; the dollar bound in (d) is what covers that. It says nothing about profit — on the benchmark book itself the markouts are negative.

**Saturday tape (tuning set):**

| Family | (a) same / both | (b) `mid` / `book` | (c) gauge fills, markout +30 s | Verdict |
|---|---|---|---|---|
| `cfb:spread:fg` | 35 / 35 | 57% / 71% | 16, −0.45 ± 0.74c | READY-FOR-PROBE (season over; no slate to probe) |
| `cfb:total:fg` | 33 / 33 | 50% / 62% | 13, −0.35 ± 1.33c | not yet (13 of 15 gauge fills) |
| `nhl:spread:fg` | 5 / 5 | 64% / 87% | 5, +0.10 ± 0.40c | not yet (5 of 6 pairs, 5 of 15 fills) |
| `nhl:total:fg` | 6 / 6 | 57% / 87% | 2 | not yet (2 of 15 fills) |
| `cbb:spread:fg`, `cbb:total:fg` | 7 / 7, 6 / 6 | 15–18% / 42–43% | 1, 0 | not yet — fails (b) even in `book` mode |

Across all families: **94 of 94 pairs settled the same way on both venues** (`SETTLE_CHECK_SAT_20261129.txt`).

**Who can meet it tonight:**

| Family | Can it pass before Window C? | Why |
|---|---|---|
| `nfl:spread:fg`, `nfl:total:fg` | **Yes, plausibly** | Early window (18:00Z, about 7 games) settles by about 21:30Z: ≥ 6 settled pairs per type for (a); 23 in-play hours per type for (b); Saturday's rate of about 1 gauge fill per market-hour would give (c) its 15 fills. Late window (21:05 / 21:25Z) adds to it by 00:45Z |
| `nba:spread:fg`, `nba:total:fg` | Unlikely for Window C; likely for Window D | First tip 20:30Z; most games settle after 23:00Z, so (a) has few settled pairs before 00:10Z |
| `nhl:*` | Possibly for Window D | Needs one more slate for (a) and (c) |
| `cbb:*` | No | International book too wide in play |
| `cfb:*` | Passed, but no games | – |

## 4. Recorder (today's hold-out)

- Supervised (`run_rec.sh` restarts the driver within 60 s if it dies), alive at 13:25Z, runs until 1 Dec 06:30Z. It reads the slate itself each 30-minute slice, so no slate file can go stale.
- Records full-game spreads and totals only, one of each per game (the line nearest 50/50, two-sided US book, strictly verified international twin), games ordered NFL, NBA, NHL, CBB, CFB, at most 36 pairs. A dry run with a 6-hour lead filled the first 24 of 36 slots with NFL lines, then CBB and NHL.
- Reward programme presence is checked per chosen symbol with repeated `symbols=` parameters and stored in the pairs file: 26 of 36 pairs in the dry run had a published programme, including every NFL line (`nfl_spreads_live` $5,500, `nfl_spreads_day_of` $7). Payout eligibility is **not** verified.
- Public request rate at the cap: 36 pairs every 4 s = **9 requests a second to the US gateway and 9 to the international book endpoint**, plus per 30-minute slice one listing read, two reads per game and four programme reads. Lower `MKT_MAXP` to reduce it (18 pairs = 4.5 a second each).
- A sandbox restart kills the supervisor too; it must then be started again by hand: `setsid nohup bash <scratchpad>/mk_inv/run_rec.sh &`.

## 5. The packet

**Release requirement.** The next integrated release that contains `dev/l5-sports-markets` at or after the commit named in the hand-off report (it must include `src/pmus_market_types.py`, `pmus_market_hooks.py`, `pmus_market_shadow.py`, `pmus_devig.py`). Full pytest at parity and flag-off equivalence are recorded on the branch.

**Pre-condition, checked at about 23:30Z (repo root):**

```
python3 analysis/l5/sports/market_types/readiness.py <rec_dir> --from $(date -u -d '2026-11-29 16:00' +%s) --mode mid
```

Proceed only with the families printed READY-FOR-PROBE. If neither NFL family is READY, do not arm; rerun before Window D.

**Variables (added to the release's current trading-first configuration):**

| Variable | Value |
|---|---|
| `PMUS_RN1_MARKET_TYPES` | `moneyline,spread,total` |
| `PMUS_RN1_MKT_FAMILIES` | the READY families, e.g. `nfl:spread:fg,nfl:total:fg` |
| `PMUS_RN1_EVENT_MULTI` | `0` (one market per game) |
| `PMUS_RN1_MKT_PERIODS` | `fg` |
| `PMUS_RN1_MKT_FAIR_MODE` | `mid` |
| `PMUS_RN1_MKT_MAX_INTL_SPREAD` | `0.03` |
| `PMUS_RN1_MKT_PER_EVENT` | `1` |
| `PMUS_RN1_MKT_MAX_ACTIVE` | `2` (probe bound: at most two line markets held at once) |
| `PMUS_RN1_MKT_REFRESH_S` / `PMUS_RN1_MKT_MAX_AGE_S` | `120` / `360` |
| `PMUS_RN1_MKT_SHADOW` | `spread,total` (stays on, for comparison) |
| `PMUS_RN1_MKT_SHADOW_MAX` | `24` |
| unchanged | `PMUS_TWO_SIDED_INTL_GUARD=1`, `PMUS_TWO_SIDED_INTL_GUARD_REQUIRE=1`, every limit variable, `PMUS_SHARP_DEVIG_BAND=0` |

**Limits (existing, unchanged):** clip 2 contracts; $12 per market, applied per game (a line market and its game's moneyline cannot both be held); $60 campaign; $10 unpaired; loss stop ≤ $6.50; maker-only; 2c entry edge against the conservative international fair.

**Probe-specific bound:** at most 2 line markets at once (`PMUS_RN1_MKT_MAX_ACTIVE=2`). In Window C with NFL families only there is one NFL game, so at most one line market is live.

**Worst case (d).** A line market can lose at most what it holds unpaired, which the existing per-market unpaired cap bounds; two line markets at once bound the probe's line exposure at twice that cap and never more than the $10 campaign unpaired cap. New exposure of every kind stops at the existing $6.50 loss stop, which counts resting bids. The probe adds no risk the campaign limits do not already bound; it changes which markets may use them.

**Fail-closed conditions (already in code):** no fresh strict verification (360 s) → no new line bids; guard missing, not in require mode, or holding a different token → refused; international book wider than 3c or not two-sided → refused; game started with no live state → refused; family not allowlisted → never read; unknown word in `PMUS_RN1_MARKET_TYPES` → moneylines only. Completions are never withheld.

**Stop immediately if:** any `market_type:guard_token_mismatch`; `event_cap_blocks` > 0 or two markets of one game in `events_at_risk`; a line market not showing its game's `late:` reason in the fourth quarter; `refused_top` shows `orientation_price_reversed`, `team_identity_unverified` or `settlement_*` on an allowlisted family; any existing loss stop or halt.

**Success, judged after settlement:**

1. Every line-market fill settles as the international twin did (hand-check side and line on the first three).
2. No stop condition fired.
3. Live fills' markouts at +30 s and +120 s are not worse than the concurrent moneyline fills' by more than 2 SE (with 0–3 fills this will usually be "no evidence against").
4. Slot use: fills per slot-hour on line markets reported next to moneylines.

A probe with zero line fills and no stop condition is a **clean pass on safety and a null on economics**; it justifies repeating on the next slate with the same bounds, not widening them.

**Rollback:** set `PMUS_RN1_MARKET_TYPES=moneyline`. Held line markets report `market_type:disabled:<kind>` for new exposure and are completed or settled normally. The shadow can stay on.

**Authorization block (paste-ready):**

> AUTHORIZE bounded live probe: spreads and totals.
> Release: integrated release containing dev/l5-sports-markets at `<commit>`.
> Window: `<C: 2026-11-30 00:10Z–04:00Z | D: 2026-11-30 23:30Z–2026-12-01 05:30Z>`. No automatic repeat.
> Families: `<output of readiness.py marked READY-FOR-PROBE; expected nfl:spread:fg,nfl:total:fg>`.
> Variables: PMUS_RN1_MARKET_TYPES=moneyline,spread,total; PMUS_RN1_MKT_FAMILIES=`<families>`; PMUS_RN1_EVENT_MULTI=0; PMUS_RN1_MKT_PERIODS=fg; PMUS_RN1_MKT_FAIR_MODE=mid; PMUS_RN1_MKT_MAX_INTL_SPREAD=0.03; PMUS_RN1_MKT_PER_EVENT=1; PMUS_RN1_MKT_MAX_ACTIVE=2; PMUS_RN1_MKT_REFRESH_S=120; PMUS_RN1_MKT_MAX_AGE_S=360; PMUS_RN1_MKT_SHADOW=spread,total; PMUS_RN1_MKT_SHADOW_MAX=24.
> Limits unchanged: clip 2; $12 per market applied per game; $60 campaign; $10 unpaired; loss stop ≤ $6.50; maker-only; 2c entry edge vs the conservative international fair. One market per game; at most 2 line markets at once.
> Pre-condition: readiness.py on today's recording prints READY-FOR-PROBE for each family listed, with zero settlement disagreements.
> Stop and roll back (PMUS_RN1_MARKET_TYPES=moneyline) on any stop condition in the packet. Realized P&L is settlement-only.

## 6. Shin on real quotes

`PMUS_SHARP_DEVIG_BAND` stays 0 and must not influence live orders yet.

- New observation flag `PMUS_SHARP_LOG_RAW_ODDS=1` (default 0): `SHARP_SHADOW` rows gain `raw_odds` — the YES team's feed name and, per fresh book (Pinnacle first, up to 8), the untouched decimal h2h prices and their age; each priced soccer three-way outcome logs a `SHARP_SOCCER_ROW` with the raw three-way prices. It changes no fair, no state and no decision.
- `market_types/shin_compare.py <log files>` recomputes both rules from those rows: band width by price, how many touch bids pass the 2c edge under each fair, and — for modelled shadow fills — the markout of fills the band also admits against fills only the point fair admits.
- Result that would justify turning the band on, fixed in the script before any data: on at least 200 modelled fills, the fills only the point fair admits are at least 1c worse in mean markout than the fills the band also admits, by more than 2 standard errors. Otherwise leave it off.
- Exact-line fairs (spreads, totals) are not logged per market by the sportsbook shadow (`SHARP_LINES` is an aggregate), so the comparison covers moneylines and soccer three-way only.

## 7. Flags added in this round (all default off)

`PMUS_RN1_MKT_FAIR_MODE` (`mid`), `PMUS_RN1_MKT_BOOK_MAX_WIDTH` (0.08), `PMUS_RN1_MKT_MAX_ACTIVE` (0 = no extra bound), `PMUS_SHARP_LOG_RAW_ODDS` (0).
