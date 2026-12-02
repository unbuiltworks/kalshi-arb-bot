# Fair freshness fixes and odds-feed evaluation, 2 Dec 2026

Branch `dev/l5-freshness`, based on `dev/l5-hybrid-integ` at `dca327026`. This follows `FAIR_FRESHNESS_AND_ADVERSE_SELECTION_20261202.md` and the operator decisions in issue #251.

This was development only:

* No order, deploy, Railway change or subscription.
* No vendor sign-up or API key was used.
* The heartbeat (`L5_LIVE_HB`) was not read.
* Both behaviour changes are **default off**.

Labels used here:

* **OBSERVED**: read from a log or the code.
* **DERIVED**: arithmetic on observed values.
* **SIMULATED**: an offline counterfactual on one game, with no confidence interval.
* **VENDOR-CLAIMED**: a vendor's own documentation or marketing, not verified by us.

---

## 1. Event-driven re-check of resting best-bid and ladder bids

**Flag:** `PMUS_BEST_BID_INTL_RECHECK=1` (default 0 = off).

**Scope:** best-bid mode with the favourite simple profile only (`BEST_BID_MODE` and `_bb_simple()`). This is the `_bb_*` path.

**Gap it closes.** `drain_intl_events → _intl_check` runs on every intl book move. When inventory was unbalanced, it re-judged only `two_sided_extend` orders. The ladder's `rn1_open`/`rn1_extend` bids waited for the next `step_market`, about 5.5 s later, so none of the 79 MIN-POR ladder bids were covered.

**What it does.** `Engine._bb_intl_recheck` is called at the top of the same `_intl_check` hook, before the existing logic, which is unchanged:

1. It recomputes the fair **from memory**. This is the same `rn1_directional_prob` the step uses: the intl `IntlBook` top plus the polled Kalshi cache. It makes no request.
2. It re-runs every resting bid in the market through the unchanged admission, `_bb_admit`, with any avg-down or trend gates that are enabled.
3. A bid whose admission now fails is **cancelled** through the existing `_cancel_legs`. That path keeps its lanes, rate limits, batch cancel and race-to-fill read-back.
4. It never places, replaces or crosses.

**What it keeps.**

* A bid that pairs held inventory inside the pair cap (`_bb_pairing`) is kept. This is the same risk-reducing exemption the step's reconcile applies.
* When there is **no fair now**, it does nothing. The next step's fail-closed reconcile handles that case, as today.

**Logging and stats.**

* Each cancel writes one `BEST_BID_INTL_RECHECK_CANCEL` line: side, px, stage, admission net, fair p, source and age, intl-event-to-cancel latency in ms, and pos. It also writes an `RN1_CANCEL` with reason `best_bid:intl_recheck` when that log is on.
* Counters are kept in `engine._bb_irc_stats`: `checks`, `no_fair`, `cancelled` and `kept_pairing`.

**Cost when on.** One extra in-memory fair computation per market per intl event. Events are coalesced per slug by `drain_intl_events`. The only network activity is the cancels themselves.

**Not covered:**

* the non-simple best-bid profiles;
* the two-sided path, which keeps its existing hook;
* the guard's own `alt_fair` (source-aware guard).

## 2. Kalshi age since change, and an optional staleness exemption

**Always on (exposure and logging only, no decision change).**

* `pmus_sports_kalshi.KalshiFair` records `chg[ticker]`, the clock time the (bid, ask) last **changed**. A first sighting counts as a change. The shape of `top[...]` is unchanged.
* `KalshiRef.reading()` now adds `chg_age_s` (since the price last changed) alongside `age_s` (since our last poll).
* `combine()` copies `chg_age_s` into `by_source.kalshi`. It therefore appears in `LIVE_FAIR` lines and the evidence fair tape.
* The one existing test that compared the reading dict exactly now includes the new key.

**Flag:** `PMUS_LIVE_FAIR_KALSHI_STALE_S=N` (default 0 = off), with `PMUS_LIVE_FAIR_KALSHI_STALE_MOVE` (default 0.01).

* When the Kalshi price has not changed for N s or more **and** the intl mid moved by `_STALE_MOVE` or more over that same period, the Kalshi reading is passed to `combine(..., stale={"kalshi"})`.
* The movement is measured on `LiveFair`'s own bounded per-step intl history. That history is kept only when the flag is on.
* A **confirming** source in `stale` neither widens nor refuses the band. It is shown as `stale_ignored: true`, and `stats.kalshi_stale_ignored` counts it.
* A stale **primary** is used as before. The pregame Kalshi-led path is unchanged.
* With the flag off, `stale=None` and `combine` is byte-identical: Kalshi disagreement still refuses (fail closed).

**Why it is optional.** MIN-POR OBSERVED and DERIVED evidence:

* 31 of 278 fair checks were `live_fair_disagree` refusals.
* |Kalshi − US mid| averaged 0.024, against 0.006 for intl.
* In 25 of 26 disagreements the US book sat with intl.

A lead-lag pass on the same log (DERIVED, coarse, n = 70–103 per lag) gives:

| Lag | mean \|Kalshi − US mid(t − lag)\| | mean \|intl − US mid(t − lag)\| |
|---|---|---|
| 0 s | 0.024 | 0.006 |
| 10–30 s | 0.017–0.021 | 0.020–0.033 |

So Kalshi's REST content looks like the US book of about 10–30 s earlier. This is suggestive, not a measured delay.

**Not covered.** The source-aware intl guard (`_guard_alt_fair`) still uses `combine` without the exemption. A Kalshi-led `kalshi_says_not_cheap` there can still refuse.

## 3. Tests and regression

**New tests:** `tests/test_pmus_freshness_recheck.py`, 15 tests. Written failing first: 11 of 15 failed before the change. All 15 pass now.

Task 1 tests:

* the flag defaults off;
* flag off: an intl move leaves the ladder resting;
* flag on, flat inventory: the two failing levels (0.55, 0.54) are cancelled and 0.53 is kept. No order is placed, and network access is patched to raise;
* flag on, **unbalanced** inventory (the old hook's gap): the failing levels are cancelled. With the flag off they are left alone;
* admission still passing → nothing is cancelled;
* no fair → nothing is done (`no_fair` counted);
* a pairing NO bid whose own admission fails is kept;
* not the simple profile → nothing is touched.

Task 2 tests:

* the change time is tracked: an unchanged price keeps the old time while the poll time advances, and the `top` shape is unchanged;
* `chg_age_s` is exposed;
* `combine(stale=...)`: by default the old refusal stands; with stale it passes. A stale primary is never dropped;
* `LiveFair` with the flag off: the disagreement refuses;
* flag on: the intl move plus an unchanged Kalshi price gives an intl fair with `stale_ignored`;
* flag on with intl flat: the disagreement still refuses;
* flag on with a recent Kalshi change: the disagreement still refuses.

**Full suite, sequential** (`python -m pytest -q -p no:cacheprovider tests`): 26 failed, 8,269 passed, 28 skipped, 1 xfailed. The failing set is **identical** to the 26 baseline ids in `rc_fail_ids.txt`.

**Flag-off equivalence** (`flag_off_equivalence.py`), four configs. All are **byte-identical** to `qa1.txt`–`qa4.txt`:

* `AB_SLOTS=3`
* `AB_SLOTS=4 AB_PD=1 AB_ROT=1`
* `AB_SLOTS=2 AB_PS=1 AB_ROT=2 AB_SAFETY=1`
* `AB_SLOTS=3 AB_PILOT=6.5 AB_REPORT=1`

**Route B** (`AB_STRESS_ROUTE_B=1 AB_STEPS=400 flags_on_runtime.py`): the stream and stdout are **byte-identical** to `rb2_rcwt.stream` / `rb2_rcwt.stdout`, and the run reports PASS.

**Extra smoke run.** `AB_FC=quiet AB_STEPS=300` exercises the real `IntlGuard`. It was run with both new flags on and with both off. Both give PASS, with zero swallowed errors and identical streams.

No new `src` module was added, so the Dockerfile and `railway.json` are unchanged. The edited modules were already in both.

## 4. Offline replay of task 1 on MIN-POR, 2 Dec (SIMULATED, one game, no CI)

**Script:** `analysis/l5/sports/freshness_20261202/intl_recheck_replay.py`. Its output is in `intl_recheck_replay_output.txt` and `intl_recheck_result.json`.

**Fill model.** This is the trend replay's own `run()`:

* a kept order fills exactly as observed;
* a cancelled order never fills;
* nothing is invented;
* hedges are capped at the counterfactual unpaired quantity.

**Intl observations between steps.** These come from `RN1_CANCEL.fair_mid`, `XV_PAPER_ENTRY` fv and `LIVE_FAIR` intl mid, each stamped at log time minus the logged age.

**Step instants.** `BEST_BID_QUOTE` fair_p at the step instants is used only to *validate* the admission model, never to trigger a cancel. The model agreed with the engine's keep decision at 103 of 104 step checks. The one exception is a model "ok" where the engine cancelled.

**Admission model.** Conservative fair = p ∓ the latest step's band half-width. net = fair − px − fee − AS, which must be at least min_edge. The parameters are each order's own logged decision values.

| Result (lat = intl event → cancel effective) | Value |
|---|---|
| Non-hedge resting bids | 79 (17 filled) |
| Filled bids with at least one logged intl observation between placement and fill | 7 of 17. The other 10 filled within 0.8–11.8 s with no logged intl point. |
| Bids the hook would cancel **before their fill** (lat 0 / 0.5 / 1 / 2 s, stamps at age or log time) | **0** |
| Unfilled bids the hook would cancel earlier than they actually ended | 6 had a failing observation. 3 of them were more than 0.5 s earlier (by 4.6 s at most). No fill changes. |
| Settled, actual and every recheck variant | −$0.668 (pair +$0.051, residual −$0.719, 20 fills). **No change.** |
| Trend replay, and trend + recheck | −$0.468 both. **No change.** |

**Upper bounds (not evidence).** `FILL_MARKOUT.fair_before` is the intl fair at the moment the bot *saw* each fill, about 1–6 s after it.

* 12 of 17 filled bids show the intl fair at or through our price at that moment.
* 16 of 17 would fail conservative admission there.

If every one of those moves had come early enough before the fill:

| Bound | Settled | Instead of |
|---|---|---|
| at or through price | −$0.068 (7 fills) | −$0.668 |
| fails admission | +$0.018 (2 fills) | −$0.668 |

These are strict **upper** bounds, and outcome-biased: YES won, so removing any NO fill helps.

**Reading.**

* On the logged evidence, the event-driven re-check would not have changed a single MIN-POR fill.
* The fills arrived within about one step of placement. The logs hold no intl point that both precedes the fill and fails admission.
* The logged intl points are a sparse subset of what the hook would see, so "0" is a **lower** bound. The real effect lies between 0 and the upper bounds, and this game cannot locate it.
* The section B evidence tape (1 s fair records plus `FILL.ev`) is what will resolve it. It is already on in `dev/l5-evidence-capture`.
* The change is cheap and fail-safe, because it only cancels. Its benefit is unproven.

## 5. Feed evaluation (research only)

### 5.1 Existing sources, measured

All OBSERVED, from `FAIR_FRESHNESS_AND_ADVERSE_SELECTION_20261202.md` §A.2 and the MIN-POR log.

| Source | Transport | Age at decision | Content quality |
|---|---|---|---|
| Intl venue book (`IntlGuard`) | WebSocket push plus REST snapshot re-confirm | NBA/NHL/NFL median 0.1 s, p95 2.1–2.3 s. Tennis and soccer p90 4–5 s, p99 about 12 s. | Tracks the US book (\|intl − US\| 0.006) |
| Kalshi (`KalshiRef`) | REST poll every 2 s | Poll age p50 1.3 s, max 2.2 s | Content lags. \|Kalshi − US\| is 0.024, best matching the US book of about 10–30 s earlier (DERIVED, coarse). Causes `disagree` refusals: lost uptime, not bad fills. |
| Sportsbook shadow (`pmus_sports_sharp`) | REST, free tier | Pregame only, 900 s odds ceiling, 8 calls/day | No in-play rows |

Kalshi's own WebSocket (`orderbook_delta`, ticker) would remove the poll and content lag. Per Kalshi's public docs, it requires an authenticated handshake with an API key (VENDOR-CLAIMED / docs). That is an owner decision, not taken here.

### 5.2 Candidate paid feeds

All VENDOR-CLAIMED, from vendor docs and marketing reached through web search. Several vendor pricing pages (sharpapi.io, odds-api.io, therundown.io) could not be opened from this session, so prices are as quoted in search snippets and comparison pages, and the sources conflict. No benchmark is independent.

| Feed | Push / poll | Claimed in-play latency | Sports / props | Rate limits | Price per month |
|---|---|---|---|---|---|
| **Pinnacle API** (official) | REST | n/a | All major sports and specials | Odds/line endpoints **1 request per 2 min** per endpoint per sport. 2 IPs per client. | **Closed to the public since 23 Jul 2025.** Bespoke access only for "select high value bettors and commercial partners" (api@pinnacle.com). Funded account required. |
| Pinnacle resellers (pinnapi, PinnFeed, PinnWire, PinnOdds) | REST; PinnFeed has WebSocket | Unstated or unverified | Pinnacle lines | Varies | about $99/mo (pinnapi). PinnFeed WebSocket from €99. Continued availability is unverified, since Pinnacle restricts redistribution. |
| **Odds-API.io** | REST, plus WebSocket as a paid add-on | "milliseconds", "sub-second", "sub-100 ms" (inconsistent) | Many books (count by tier), props | Free tier 100 requests/h across 2 books | £49–£229 (one review) or £99–£179 (vendor comparison pages). WebSocket reportedly doubles the plan price. |
| **SharpAPI** | REST, plus SSE streaming | "sub-89 ms P50", "sub-100 ms" | US books, props, EV/arb tools | Free 12 requests/min | Streaming a $99 add-on on paid plans (about $178 with Hobby). Undelayed data from $79. Range $0–399. |
| **TheRundown** | REST delta cursor; WebSocket on **Ultra and above** | "real time, no batching" on Ultra. Starter has a 60 s delay, Pro 30 s. | US sports, props | WebSocket not counted against REST limits | Ultra **$399** (pricing page) or $599 (another vendor page) |
| The Odds API | REST poll | about **40 s** in-play refresh (official docs) | Major sports, props | Credits | $30–$249 |
| OpticOdds | SSE / RabbitMQ / REST | "sub-second", "under 800 ms" | 200+ books, enterprise | n/a | Not published. About $5,000 per sport per month (community-reported). |

### 5.3 Incremental economic benefit (DERIVED)

**What fresher fairs can save.**

* From §C of the freshness report: they save about 1–4 c per contract on fills where the book or fair was moving.
* That is about **$1–2 across all 233 of our maker fills** (22 Nov–2 Dec), or about **$0.1–0.2/day** at current size. Clips are 0.2–1 contract.
* The settled losses (−$21 to −$28) are **inventory-driven** (residual, averaging down). A feed cannot fix them.

**What a feed would have to beat.**

* Our in-play intl source is already pushed and 0.1 s fresh at the median for US team sports.
* A sportsbook feed would add value only if it **leads** the intl book. We have no evidence that it does.
* Every vendor latency figure is a claim about its own pipeline on top of the book's own latency.
* For tennis and soccer, where intl is quieter (p99 about 12 s), a feed could help uptime. The settled losses there were inventory-driven too.

**Break-even.**

* The cheapest plausible low-latency in-play option is about $99–$400 a month, which is $3–13 a day.
* That exceeds the measurable benefit by about **20–100×** at current size.
* Even at 10× size, $1–2/day would remain below the cost.

**Recommendation: no paid feed is justified now.** In order:

1. Deploy (when authorised) the logging-only evidence capture together with `chg_age_s`, so fair age at fill and pre-fill intl moves are measured rather than bounded.
2. Shadow-run `PMUS_BEST_BID_INTL_RECHECK` decisions from that tape. Promote it only if pre-fill cancels show up.
3. Fix inventory policy first: the avg-down gate, trend, and residual cap.
4. If Kalshi refusals still cost uptime, consider Kalshi's free authenticated WebSocket (an owner decision on API keys) or `PMUS_LIVE_FAIR_KALSHI_STALE_S` before any paid feed.
5. Revisit a paid feed only with a free-trial **lead-lag measurement** against the intl book. That would need explicit owner approval for sign-up, and it is not done here.

