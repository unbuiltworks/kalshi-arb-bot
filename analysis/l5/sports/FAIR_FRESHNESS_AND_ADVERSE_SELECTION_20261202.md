# Fair freshness and adverse selection, 2 Dec 2026

Read-only analysis plus a logging-only code change (section B). There was no deploy, no Railway setting change, no order and no replay of money. The heartbeat (`L5_LIVE_HB`) was not read.

Labels used here:

* **OBSERVED**: read from a bot log line or from the committed evidence dataset.
* **DERIVED**: arithmetic on observed values.
* **INFERRED**: read from the code path, without a line that proves it at runtime.
* **Markout**: where the US book was h seconds after a fill. It is not realized and not an expected value.
* **Settled**: per-fill (1 or 0 minus px) × qty, using the venue settlement price.

Sources:

* Railway service `pmus-spring-l5-probe`, deployment `54557d4e` (release a2290e996). This covers MIN-POR on 2 Dec 04:13–06:05Z and IND-CLE on 2 Dec 01:30–01:55Z.
* The evidence dataset `data/sports_evidence` on `data/l5-sports-evidence` (`213cc50c3`), campaigns c02–c14, 22–30 Nov.
* `MINPOR_20261202_RECONSTRUCTION.md`.
* The code at `e4df6c228`.

Copies of the scripts, the IND-CLE log extract and the analyzer output are committed in `analysis/l5/sports/adverse_selection_20261202/`. The scripts expect the scratch layout (the `evid` worktree of `data/l5-sports-evidence` and `minpor/raw.jsonl`). Working files (scratch, not durable) are in `/tmp/claude-0/-home-user-kalshi-arb-bot/dfd6c478-98b1-5b09-ba6a-de4e42bef2ef/scratchpad/asel/`:

* `build.py` builds the unified per-fill table.
* `analyze.py` produces every table in section C.
* `fills_unified.json` is the table itself.
* `out.md` is the analyzer output.

---

## A. Is the ~33 s fair interval a logging limit or an input-freshness problem?

**Verdict: mostly a logging limit.**

* The ~33 s spacing between `LIVE_FAIR` lines comes from a 30 s log throttle. The fair itself is recomputed every engine step from a pushed international book. At computation, that book is 0.1 s old at the median and 2.1 s at the 95th percentile in MIN-POR.
* There is a smaller, real staleness problem, but it is in **decision-to-execution timing**, not in the feed:
  * Orders leave about 0.3–8 s after the fair was computed.
  * Resting best-bid orders are re-validated only once per engine step (about 5.5 s).
  * The band does not charge for either delay.
* A third issue: the **Kalshi** reading's "age" is the time since our last poll, not since its price changed. Kalshi sat about 2.5 c from the US book where intl sat 0.6 c. That caused 31 `live_fair_disagree` refusals in MIN-POR. This makes the bot fail closed (no fair, no new exposure). It does not cause adverse fills.

### A.1 What the code does (INFERRED from e4df6c228, confirmed by log cadence)

**International fair (push).**

* `IntlGuard`'s socket thread (`pmus_sports_xv._IntlSocket._ws_run`) folds every intl `book` and `price_change` frame into `IntlBook.top[token]`. It stamps `t = clock()` on **any** message for that asset, including deep-level changes.
* With `PMUS_INTL_SNAPSHOT_REFRESH` on (MIN-POR logged `INTL_SNAPSHOT_REJECT`, so it was on), a quiet book older than 5 s is re-confirmed by a REST snapshot at most every 6 s per token, 3 per 2 s cycle. This runs on its own thread.
* Each intl message also calls `on_change`, which enqueues a wake for the main loop.

**Kalshi fair (poll).**

* `KalshiRef` polls mapped tickers every `PMUS_LIVE_FAIR_KALSHI_POLL_S` (default 2 s) on a background thread.
* `reading()['age_s']` is the time since **our last successful poll**, not since the Kalshi price changed.

**Fair computation (every step).**

* `step_market` runs every `LOOP_S` (default 5 s) for each active market.
* It calls `rn1_directional_prob` → `rn1_live_fair` → `LiveFair.band(slug)` → `combine(readings)`, which reads both in-memory readings at that moment.
* `combine` refuses any reading older than `PMUS_LIVE_FAIR_MAX_AGE_S` (15). If no fresh source remains, the result is `live_fair_no_fresh_source`. With no fair, admission refuses (`bb_no_fair` / `acq_favorite:no_fair`).
* The band half-width grows by 0.001 per second of the primary source's age **at compute time**.

**LIVE_FAIR logging (throttled).**

* `LiveFair._log` writes at most one line per slug per 30 s for each of the `:ok` and `:no` keys (`log_every_s=30.0`).
* The throttle is only checked when `band()` runs, that is, once per step.
* So the line interval is 30 s plus the wait for the next step:
  * OBSERVED in MIN-POR over 238 consecutive ok intervals: overshoot p10 2.35 s, median 3.28 s, p90 4.85 s.
  * That is consistent with a step cadence of about 5–5.5 s.
* **Conclusion: the 33 s is the throttle, not the input.**

**Resting orders between steps.**

* `drain_intl_events → _intl_check` re-checks resting quotes on every intl move, but with two gaps:
  * **Unbalanced inventory:** it handles only stage `two_sided_extend`. The best-bid ladder uses `rn1_open`/`rn1_extend`, so none of the 79 NO ladder bids in MIN-POR were covered. MIN-POR was unbalanced almost throughout.
  * **Balanced inventory:** `PMUS_BEST_BID_ACQ_SKIP_NOT_CHEAP` lets a "not cheap" verdict pass to the next step.
* In practice, a resting best-bid order is re-judged against a fresh fair only at the next `step_market` (about 5.5 s) or by `react()` on a US touch move (jump/vol pause).

**Submission.**

* A ladder pass sends orders serially, each with a preview and then an order request.
* The fair used for every order in the pass is the one computed at the start of the step. It is not recomputed before each send.

### A.2 Fair age at decision time, from every place an age is logged

**MIN-POR (2 Dec 04:13–06:40Z), OBSERVED.**

| Measure | n | p25 | median | p90 | p95 | max |
|---|---|---|---|---|---|---|
| `LIVE_FAIR.by_source.intl.age_s` (at compute) | 275 | 0.0 | 0.1 | 1.2 | 2.1 | 4.7 |
| `LIVE_FAIR.by_source.kalshi.age_s` (poll age) | 271 | 0.7 | 1.3 | 2.0 | 2.1 | 2.2 |
| `RN1_CANCEL.fair_age_s` (intl top age at cancel) | 71 | 0.0 | 0.0 | 0.6 | 1.2 | 5.3 |
| `XV_PAPER.fv_age_s` (intl, paper scorer) | 28 | 0.2 | 0.8 | 1.8 | 1.9 | 2.0 |

These show the intl book in memory is fresh at decision time. The throttle selects lines independently of age, so the `LIVE_FAIR` sample represents the step instants.

**Outcomes of the 278 `LIVE_FAIR` lines.**

* 244 ok.
* 31 `live_fair_disagree`, with disagreement 0.045–0.08.
* 3 `live_fair_no_fresh_source`: at start-up, and at 06:28–06:29 after the game.

**Kalshi content staleness (DERIVED).** This used the 100 lines that carried both sources and had a US mid (`BEST_BID_QUOTE`/`jump_pause`) within 3 s.

* Mean |intl − US mid| = **0.0062**.
* Mean |Kalshi − US mid| = **0.0247**.
* Intl was closer in 59 cases and Kalshi in 7.
* In 25 of the 26 disagree cases with a US mid, the US book sat with intl, not Kalshi. In the other case (05:43:50, intl spread 0.02) it sat with Kalshi.

The 0.4–2.1 s Kalshi "age" therefore understates how stale its content is. The refusals are Kalshi lag, not intl staleness.

**Decision → submission (DERIVED from line timestamps).**

* First preview to ORDER within a burst (all 88 orders): median 1.84 s, p90 3.55 s, max 5.39 s. A preview-to-order round trip is about 1 s, and ladder levels are serial.
* Decision line (`BEST_BID_QUOTE`/`LIVE_FAIR`) to first preview (42 cases): median 0.31 s, p90 6.4 s, max 7.9 s. The tail includes passes that sent nothing until the next step, so it is an upper bound.
* The reconstruction found the third ladder level left 5.9–8.0 s after its decision.

**Estimated fair age when an order leaves (DERIVED, bounded):**

* typically about 2 s (0.1 s intl age plus 0.3 s plus 1.8 s);
* p90 roughly 5–10 s;
* worst case about 13 s. This adds the separate maxima (4.7 s + 7.9 s + 0.x s); it is a bound, not one observed order.

This is still inside the 15 s ceiling, but the band's age term charges only the compute-time part, at most 0.0047 here.

**Estimated fair age protecting a resting order at fill (INFERRED):** this is the time since the last step that re-judged it. That is spread over 0 to about 5.5 s, plus the intl age, unless a US-side jump or vol pause pulled it first. It is not logged anywhere today.

**Other campaigns (OBSERVED, `data/sports_evidence`).**

`LIVE_FAIR` intl age at compute, by sport:

| Campaign / sport | n | median | p90 | p99 | max |
|---|---|---|---|---|---|
| c12 NBA | 729 | 0.1 | 1.6 | 6.5 | 9.7 |
| c12 NHL | 249 | 0.1 | 1.3 | 3.9 | 6.1 |
| c12 NFL | 156 | 0.1 | 1.1 | 2.0 | 2.5 |
| c14 ATP | 656 | 0.6 | 4.2 | 12.1 | 14.6 |
| c14 WTA | 156 | 0.5 | 5.2 | 12.8 | 13.0 |
| c14 soccer (sea) | 205 | 0.5 | 4.3 | 12.3 | 12.4 |

* US team sports are fresh. Tennis and soccer books are quieter: their p99 reaches the 15 s ceiling, and values above 15 s are censored to `no_fresh_source`.
* c13/c14 `RN1_CANCEL.fair_age_s` for `setkamecz` (table tennis): median 21–25 s, max 254 s. Those markets had no usable intl fair, which is fail closed.
* Refusals: c12 had 67 `disagree` and 49 `no_fresh_source` out of 1,186 lines. c14 had 43 `no_fresh_source` out of 1,121 lines, with no Kalshi source.

### A.3 Answer, quantified

| Question | Answer |
|---|---|
| Is the ~33 s interval a logging limit? | **Yes.** 30 s throttle plus step cadence. The fair is recomputed every step, about 5.5 s. |
| Is the intl input stale at decision time? | **No** for NBA/NHL/NFL (median 0.1 s, p95 ≤ 2.3 s). **Partly** for tennis and soccer (p90 4–5 s, p99 about 12 s). |
| Does admission refuse a stale fair? | **Yes.** More than 15 s gives no fair and no new exposure. |
| Is there real staleness at the moment of risk? | **Yes, modest.** The submission lag (median about 2 s, tail 5–13 s) and the between-step resting window (up to about 5.5 s, not intl-guarded for ladder stages when unbalanced) are not in the band. |
| Is Kalshi's age meaningful? | **No.** It is poll age. Its content lags the US book by about 2.5 c on average. It causes `disagree` refusals: lost uptime, not bad fills. |

So the answer is **both, mostly logging.** The input stays fresh, while decisions and resting orders use it 2–13 s late. Section C shows this matters for short-horizon markouts but not for settled residual losses.

---

## B. Evidence capture (code, branch `dev/l5-evidence-capture`)

Measurement only. Nothing here is read by a decision. Every read is from memory, with no request.

The new module is `src/pmus_evidence_capture.py`. Changes elsewhere are small hooks:

* `pmus_sports_tape.Tape`: adds `active`, `depth` and `_deep()`.
* `pmus_sports_live_fair.LiveFair.band`: adds `last_t` and an `on_fair` hook.
* `pmus_sports_xv.IntlBook`: adds `_stamp`, which stores the venue message `timestamp` as `top['xts']`.
* `pmus_sports_two_sided`:
  * `_evidence_fields` on the ORDER and FILL lines;
  * `EVC.set_active(self.active())` once per loop;
  * `EVC.bind_tape(TAPE)` at boot.

None of the `_bb_*` / `best_bid_admit_simple` functions are touched.

| Piece | Default | Bound | Content |
|---|---|---|---|
| `ev` field on every ORDER and FILL line | **on** (`PMUS_EVIDENCE_ORDER=0` turns it off) | No extra lines. Omitted when nothing is known. | `fair` (ok/why, src, p/lo/hi, disagreement, per-source age and mid at compute, `ago_s` since compute), `intl_now` (bid/ask, age now, venue `xts`), `kalshi_now` (bid/ask, poll age), `book` (US touch bid/ask **with displayed sizes**, receipt age, venue ts) |
| Depth tape on the existing volume (`/state/.../tape/tape_YYYYMMDD.jsonl`, existing 40 MB/day cap, 60% book share, 7-day keep) | **on** (`PMUS_EVIDENCE_TAPE=0` turns it off) | Active markets only. The existing 1 s / on-change throttle per market. | `PMUS_EVIDENCE_DEPTH` levels (default 5) per side with sizes, `vts` (the frame's venue timestamp when present), `t` = local receipt time. Inactive markets keep the old 3-level record byte for byte. |
| Fair tape on the same volume | **on** (same flag) | Active markets only, at most 1 record per second per market | `{"k":"fair", t, slug, ok, why, src, p, lo, hi, dis, age{intl,kalshi}, mid{…}, spr{…}}` |
| `BOOK_TAPE` / `FAIR_TAPE` stdout lines | **off** (`PMUS_EVIDENCE_LOG=1` turns them on) | At most 1 per second per active market each | The same content, compact, so evidence survives without volume access |

* **Non-blocking.** Fair records and stdout lines go through one bounded queue (`PMUS_EVIDENCE_QUEUE_MAX`, default 2000) drained by a daemon thread. A full queue drops the record and counts it.
* **Visibility.** Counters appear in the heartbeat `tape.evidence` while any market is active.
* **Unchanged path.** Book records keep the existing synchronous writer on the socket thread, as before.

### B.1 Tests and parity

* **New tests:** `tests/test_pmus_evidence_capture.py`, 13 tests, all passing. They cover:
  * depth, sizes and venue time parsing;
  * an inactive-market tape record that is byte-identical;
  * active-market depth and venue time;
  * a bound of 5 lines per market in 5 s under 1,000 calls;
  * log lines off by default;
  * a sink that never blocks and counts 47 of 50 drops;
  * all fields present, with network patched to raise;
  * off or unknown giving `{}`;
  * the `LiveFair.band` result unchanged;
  * an engine ORDER line without `ev` when there are no sources, and with `ev` when an intl book exists.
* **Flag-off harness** (`analysis/l5/sports/throughput/flag_off_equivalence.py`), in four configs. Each new-tree output is **byte-identical** to the base tree (`e4df6c228`) in the same config:
  * `AB_SLOTS=3` (identical to `qa1.txt`);
  * `AB_SLOTS=4 AB_PD=1 AB_ROT=1` (identical to `qa2.txt`);
  * `AB_SLOTS=3 AB_REPORT=1`;
  * `AB_SLOTS=2 AB_ROT=2 AB_SAFETY=1`.

  `qa3.txt`/`qa4.txt` could not be reproduced byte for byte by the base tree itself. `qa4` differs from base `AB_SLOTS=3 AB_REPORT=1` only in fake-clock `late_s`/`age_s`/`resting_contract_s` values, so those two baselines came from another tree. Against base, **no line differs**: the harness has no intl book, live fair or tape, so `ev` is omitted.
* **Route B harness:** `AB_STRESS_ROUTE_B=1 AB_STEPS=400 flags_on_runtime.py` gives PASS, and the order stream is **identical** to `rb2_rcwt.stream`.
* **Extra check:** `AB_FC=quiet AB_STEPS=300` runs the real `IntlGuard`/`IntlBook`, so `ev.intl_now` is filled. It gives PASS (zero swallowed AttributeError/TypeError) and an order stream identical to base.
* **Full suite (sequential):** 26 failed, 8,190 passed and 28 skipped. The failure set is **identical** to the 26-test baseline (`rc_fail_ids.txt`).
* **Image manifest.** The first run also failed 4 image-completeness tests, because the new module was missing from the image manifest. The module is now added to `deploy/pmus_spring_l5/Dockerfile` (COPY) and `railway.json` (watch). Without this, a deploy would fail at import.

---

## C. Adverse selection across all our maker fills (read-only)

**Universe.** 233 fills in 71 markets:

* the evidence dataset c02–c14 (210 fills);
* IND-CLE on 1–2 Dec (3 fills, from bot `FILL`/`FILL_MARKOUT` lines);
* MIN-POR on 2 Dec (20 fills).

The two Dec markets settled YES.

**Coverage.**

* Settlement: all 233.
* Markout (h = 5/30/120/300 s): 98. c07 (103 fills) carries only ORDER and FILL.
* Book before fill: 99.
* `fair_before` (intl side-fair minus px at the moment the bot *saw* the fill, age not logged): 75.
* **Fair age at fill: 0 of 233** fills have a logged fair age. The closest proxies are `fair_before` and the sport class.

Roles come from the per-market fill sequence (DERIVED):

* **opening:** both sides flat before the fill;
* **hedge:** buys the short side;
* **reopen:** balanced and non-zero before;
* **avg_down:** same side, px below that side's average cost;
* **add_at_or_above_avg:** same side, px at or above average cost.

"Fav" means px ≥ 0.5.

The per-fill settled sum is −$21.31. The economics reconciliation gives −$23.05 for 21 Nov–2 Dec 03:08Z plus MIN-POR −$0.67. The $2.41 gap is unreconciled: c07/c08/c13 come from partial sources, and the market sets differ slightly.

### C.1 Overall and by role (OBSERVED markouts; settled per fill)

| Group | Fills | mk5 | mk30 (n) | mk120 | mk300 (n) | mk30 < 0 | Settled $/contract | Settled $ |
|---|---|---|---|---|---|---|---|---|
| all | 233 | −0.0014 | −0.0053 (98) | −0.0132 | −0.0166 (97) | 49/98 | −0.077 | −21.31 |
| opening | 71 | +0.0034 | −0.0017 (31) | +0.0012 | −0.0240 (30) | 15/31 | −0.048 | −5.10 |
| reopen | 10 | −0.0175 | −0.0100 (4) | −0.0430 | −0.0410 (5) | 3/4 | −0.002 | −0.03 |
| add at/above avg | 14 | −0.0183 | **−0.0433** (9) | −0.0922 | **−0.1078** (9) | **9/9** | −0.167 | −2.31 |
| averaging down | 46 | −0.0052 | −0.0064 (27) | −0.0181 | −0.0127 (27) | 10/27 | **−0.268** | **−12.66** |
| hedge | 92 | +0.0051 | +0.0051 (27) | +0.0069 | +0.0239 (26) | 12/27 | −0.013 | −1.22 |

Split by favourite:

| Group | Fills | mk30 | mk300 | Settled $ |
|---|---|---|---|---|
| opening fav | 30 | −0.014 | −0.028 | +3.55 |
| opening dog | 41 | +0.010 | −0.020 | −8.66 |
| avg_down fav | 15 | −0.013 | −0.017 | −2.05 |
| avg_down dog | 31 | +0.000 | −0.009 | **−10.61** |
| add fav | 6 | −0.059 | −0.143 | +0.68 |
| add dog | 8 | −0.024 | −0.064 | −2.98 |
| hedge fav | 39 | +0.003 | −0.011 | +3.26 |
| hedge dog | 53 | +0.006 | +0.037 | −4.47 |

### C.2 Book move around the fill and pause context

`move` is the side mid in the last book before the fill minus the side mid 5 s after the fill. It is positive when the book moved against us. The last book before the fill was 3.6 s old at the median and 7.9 s at p90.

| Group | Fills | mk30 | mk300 | mk30 < 0 | Settled $ |
|---|---|---|---|---|---|
| moved against ≥ 0.02 | 67 | **−0.0181** | −0.0242 | 43/67 | −9.28 |
| moved against 0.01 | 9 | −0.0028 | +0.0039 | 3/9 | −0.69 |
| flat or for us | 22 | +0.0326 | +0.0015 | 3/22 | −1.13 |
| jump/vol pause or reactive pull within −30 s to +2 s | 86 | −0.0097 | −0.0234 | 39/66 | −0.40 |
| calm | 11 | +0.0028 | −0.0028 | 1/9 | −6.82 |

* 67 of the 98 measurable fills (68%) happened while the book was moving through our price by 2 c or more. Those fills carry the negative markout.
* `entry_vs_mid` (side mid before minus px) was never negative: median +0.0225 and p10 +0.015. Our bid was filled as the book came down to it.

### C.3 Fair at fill (staleness proxies)

| `fair_before` (intl side-fair − px, at fill-seen time) | Fills | mk30 | mk300 | mk30 < 0 | Settled $ |
|---|---|---|---|---|---|
| ≤ 0 (fair already at or below our price) | 35 | **−0.0351** | −0.0468 | 25/34 | −3.75 |
| 0 to 0.01 | 13 | +0.0125 | −0.0021 | 5/13 | +2.97 |
| > 0.01 | 27 | +0.0151 | +0.0027 | 10/27 | −6.94 |
| not logged | 158 | | | | −13.59 |

* `fair_before` is read when the bot *sees* the fill: median 1.8 s late and p90 5.3 s. So part of the "fair at or below price" share is the fair moving *after* the fill. The share with `fair_before ≤ 0` rises with detection lag: 12/38 when seen in under 1.5 s, and 13/20 when seen in 3 s or more.
* Taken as an upper bound, in about 1/3 to 1/2 of fills the intl fair had moved to or through our price by the time the fill was known. Those fills have clearly adverse short-horizon markouts (−3.5 c at 30 s).
* This is consistent with A.1: a resting ladder bid is not re-validated against intl between steps.
* By sport (a fair-age proxy): US team sports, 64 fills, mk30 −0.016, settled −$0.49. Tennis, soccer and other, 169 fills, mk30 +0.003, settled −$20.83.
  * **The fresher fair did not have better markouts.** Team-sport books move faster, so short-horizon adverse selection is larger there.
  * The settled losses sit in tennis and soccer, mainly c07 reward-net ladders and c14.

### C.4 Do residual (one-sided) losses concentrate in stale-fair or moved-with-book fills?

| Group | Fills | mk30 | mk300 | Settled $/contract | Settled $ |
|---|---|---|---|---|---|
| residual side (the side that ended long) | 84 | −0.0131 | −0.0360 | **−0.291** | **−28.32** |
| other fills | 149 | +0.0025 | +0.0031 | +0.039 | +7.01 |
| residual, `fair_before` ≤ 0 | 15 | −0.0503 | −0.0710 | −0.227 | −1.91 |
| residual, `fair_before` > 0 | 23 | +0.0093 | −0.0215 | −0.268 | −7.99 |
| residual, moved ≥ 0.02 | 35 | −0.0226 | −0.0443 | −0.175 | −6.25 |
| residual, moved < 0.02 | 14 | +0.0107 | −0.0154 | −0.397 | −5.18 |
| residual, pause nearby | 30 | −0.0187 | −0.0510 | −0.198 | −5.82 |
| residual, calm | 10 | +0.0028 | −0.0028 | −0.450 | −4.87 |

Residual-side settled loss by role:

| Role | Residual-side fills | Settled loss |
|---|---|---|
| avg_down | 37 | −$14.35 |
| opening | 32 | −$10.77 |
| add at or above average | 13 | −$2.78 |
| reopen | 2 | −$0.43 |

**Reading.**

1. **Short-horizon adverse selection is real but small.** The mean markout is −0.5 c at 30 s and −1.7 c at 300 s per contract.
   * It concentrates where the book moved through our price (−1.8 c at 30 s) and where the intl fair was already at or below our price when the fill was seen (−3.5 c).
   * Adds at or above average cost were 9 of 9 adverse at 30 s (−4.3 c, −10.8 c at 300 s).
2. **Residual losses do *not* concentrate in the stale or moved fills.**
   * Residual-side fills lose about 29 c per contract at settlement, against about 3.6 c of 300 s markout.
   * Residual fills that were calm, had an unmoved book or had a positive fair lost **as much or more** at settlement (−27 to −45 c per contract) as the stale or moved ones (−18 to −23 c).
   * The residual loss is the outcome of holding one side to settlement, chiefly through averaging down: 37 residual avg-down fills lost $14.35, 31 of them as underdogs. Fill-time pickoff does not explain it.
3. **Implication.**
   * Fresher fairs at submission and between steps should cut the 1–4 c short-horizon markout, worth about $1–2 across these 233 fills.
   * They cannot fix the −$28 residual. That needs inventory policy: the averaging-down gate, completion, and the per-market residual cap, as in the MIN-POR counterfactual.

### C.5 What is and is not determinable

| Item | Status |
|---|---|
| Fair age at fill | **Not logged: 0/233.** Section B adds it from now on (`FILL.ev.fair.age` + `ago_s`, `ev.intl_now.age_s`). |
| Fair value at fill | 75/233, as the intl mid at fill-*seen* time (`FILL_MARKOUT.fair_before`), age unknown, which biases toward post-fill moves |
| Book at fill | 99/233, as the last book up to 5 s before (median age 3.6 s). The exact touch and size at fill are not logged; section B adds them. |
| Markouts | 98/233 (FILL_MARKOUT since c04; none in c07, and partial in c08/c13) |
| Pause context | 97/233 have events, but only 11 are "calm" in that set, so the calm cell is thin |
| Settlement | 233/233 |
| Maker/taker | All maker post-only or assumed maker. No taker fills are identified. |

The evidence is from one game per market and small cells: 9 add-above-average fills, 10–15 per residual sub-cell. Read the directions, not the decimals.
