# PRE-REGISTRATION (FROZEN): RN1 sports inventory x intl fair value, held-out tests (2026-12-06)

Written 2026-12-06 ~04:25Z, BEFORE any held-out outcome was computed. The SHA-256 of this file is in
`PREREGISTRATION.sha256` and both are committed before the held-out run. Do not edit after commit.

Labels: every result is SIMULATED (1-share hypothetical orders replayed on recorded PUBLIC books;
maker fills under the BACK queue model of `scripts/intl_lead/il_sim.buy_fill`; held to the venue's
public `settlementPx`). Nothing is realized P&L. Rewards are MODELED upper bounds, never credited.

## Data

- **DESIGN (used for every choice below; not held out):** the five paired intl+PMUS tapes of the G1 /
  intl-lead studies (nov21, nov28, nov29us, nov29tn, dec02; 198 markets, 328 market-hours, 3 s).
  Design outputs: `design/q1_design.json`, `design/q1_design_improve.json`, `design/q2_design.json`,
  `design/q4_taker_completion_design.json`.
- **HO-A (primary held-out):** `scripts/rn1_inventory/fwd_recorder.py`, started 2026-12-06 04:09:39Z,
  keyless public GETs (PMUS `/v1/markets/{slug}/book` top 5 + cumulative sharesTraded; intl CLOB
  `/book` top 5), <= 1.8 req/s, up to 6 live mapped moneylines (cbb/cfb/nba/nhl/nfl/atp/wta), about
  6.5 s per market. Decision clock = intl receive time. **Cut: decision time < 2026-12-06T07:30:00Z
  (epoch 1796542200).** Settlements: one keyless `/bbo` per slug fetched >= 30 min after the cut; a
  market without `settlementPx` at that fetch is dropped (il_sim.prepare rule), as are markets failing
  the existing fair-coverage / mapping guards.
- **HO-B (secondary held-out, Q1 only):** the edge-taker prospective CBB sample
  (`reports/evidence/edge_taker_rc_20261205/prospective/seg01..12`, 5 Dec 23:00Z-6 Dec 02:00Z). It was
  used only for the TAKER entry rule, never for maker fills. Top of book only and NO volume, so the BACK
  model credits only fills where the ask reaches our price ("through-only"). Settlements by keyless
  `/bbo`. It cannot decide a PASS alone.
- **Stage B (confirmatory replication, optional):** HO-A with cut 2026-12-07T03:00:00Z (epoch
  1796612400), same commands and rules. Any Stage-A PASS stays NOT AUTHORIZED until Stage B also passes.

## Arms (frozen code: `scripts/rn1_inventory/inv_sim.py`, `inv_q1.py`, `inv_q2.py`, `inv_heldout.py`)

Q1 maker acquisition (one resting 1-share bid per side, 60 s replenish cooldown after a fill, price
band 0.20-0.92, reprice when the touch moves above us, place latency 1 s, cancel latency 2 s):
- `NOINTL_D0`: bid at the touch, no intl input (reference).
- `CUR_D0` / `CUR_D1`: the d40c7ebc1 RN1 path with the intl guard (touch / touch - 1 tick): new bid only
  on a settled 10 s intl band with P <= fair_lo - 1c and P <= fair - 1 tick; pulled when that fails.
- `M2_1_D0`: bid at touch iff P <= intl fair - 2c; pull when P > fair - 1c or no fresh fair.
- `IMP_M1_0` / `IMP_M2_1`: form a NEW level one tick inside the spread (first at it) iff fair >= P + 1c
  (2c); pull when fair < P + 0c (1c).
Metrics per arm: per-fill markout at 5/30/120/300 s and settled (c/share), price-through (PT) vs queue
(Q) fill class, $ per $ deployed, $ per market-hour; 90% CIs by game (market) cluster bootstrap.

Q2 inventory (OPEN -> EXTEND -> COMPLETE, 1-share clips, patient completion at <= PAIR_CAP - avg(heavy)):
`NOINTL|pc0.97|u2|cd60|d0`, `CUR|pc0.97|u2|cd60|d0`, `CUR|pc0.96|u1|cd60|d0`, `M3_2|pc0.96|u2|cd300|d0`
(u = max unpaired shares, cd = replenish cooldown s). Metric: settled $/market-hour, split into matched
pair value and directional residual.

Q4 selective taker completion: `CUR|pc0.97|u2|cd60|d0|TK3` = the CUR inventory arm plus: when a residual
is held and intl fair of the light side - its ask - taker fee/share (theta 0.0695, banker's per fill,
`src/pmus_fees`) >= 3c AND avg(heavy) + ask + fee/share < 1, buy the deficit IOC at that ask (displayed
size only), held to settlement.

Q3 rewards: `inv_q3.py` with the `/v1/incentives` rows fetched for the HO-A slugs (active, period live);
our 1-share score share bounded above by 1/(1 + others' discounted score in the recorded top 5).
Descriptive only. **Rule: a reward never rescues an arm whose SIMULATED trading value is negative.**

## Decision rules (90% CIs, game-clustered; minimum sample 30 filled shares in >= 8 markets, else BLOCKED)

1. **Q1 PASS-PROFIT** (the only rule that permits implementing code): for the arm on HO-A, per-fill
   settled > 0 AND per-fill mo300 > 0, both with CI lower bound > 0, AND both time halves (median fill
   time) have positive settled and mo300 point estimates; AND, if HO-B has >= 30 through-only fills for
   the arm, its settled CI upper bound >= 0.
2. **Q1 PASS-AS** (adverse-selection reduction; loss-reducing only, never counted as profit): mo30 and
   mo300 differences vs `NOINTL_D0` (paired market bootstrap) have CI lower bound > 0, AND the arm beats
   >= 7 of 8 same-volume random controls (no intl input; place probability bisected to the arm's filled
   shares; pull hazard equal to the arm's) at both mo30 and mo300. A PASS-AS is reported with the
   existing env knobs that express it; no code is written for it.
3. **Mechanism (BTC5m replication):** `NOINTL_D0` PT share >= 0.80 on HO-A; PT mo30 < Q mo30 if Q has
   >= 20 filled shares, else descriptive.
4. **Q2 PASS:** settled $/market-hour CI lower bound > 0 with >= 8 markets traded.
5. **Q4 PASS:** >= 20 taker-completion fills, their settled value net of fee CI lower bound > 0, and the
   arm's total settled $ exceeds its base arm `CUR|pc0.97|u2|cd60|d0`.
Multiplicity: five Q1 candidates; a PASS-PROFIT must also hold in both halves (rule 1), which is the
guard. No other arm, threshold or horizon is added after this file is committed.

## Expectations from DESIGN (stated so the test can embarrass them)

DESIGN BACK, c/share [90% CI]: NOINTL_D0 settled -3.36 [-4.61, -2.23], mo30 -2.50, PT share 0.987;
CUR_D0 settled -2.07 [-8.77, +4.72], mo30 -1.84 [-2.47, -1.20]; M2_1_D0 settled -0.74 [-7.38, +6.09],
mo30 -2.04; IMP_M1_0 mo30 -1.26 [-1.93, -0.68], mo300 -0.65; IMP_M2_1 mo300 +2.74 [+0.95, +4.73] but
settled -3.17 and mo30 -1.03. Every Q2 arm negative (pair value positive, residual larger and negative).
Q4 taker completions: mo30 +4.9c but settled -7.8c [-18.8, +2.9]. **Expected: no PASS-PROFIT; CUR and
IMP may PASS-AS; mechanism holds; Q2/Q4 FAIL or BLOCKED.**

## Commands (run once, after the cut and the settlement fetch)

```
python3 scripts/l5_sports_eval/refresh_settlements.py SLUGS_A.json reports/evidence/rn1_inventory_20261206/heldout/settle_ho_a.json
python3 scripts/l5_sports_eval/refresh_settlements.py SLUGS_B.json reports/evidence/rn1_inventory_20261206/heldout/settle_ho_b.json
INV_PROCS=4 python3 scripts/rn1_inventory/inv_heldout.py reports/evidence/rn1_inventory_20261206/heldout/heldout_result.json \
    <fwd1>/tape.jsonl reports/evidence/rn1_inventory_20261206/heldout/settle_ho_a.json 1796542200 \
    reports/evidence/rn1_inventory_20261206/heldout/settle_ho_b.json reports/evidence/edge_taker_rc_20261205/prospective/seg*
```
