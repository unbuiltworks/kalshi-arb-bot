# Gonzaga–UCLA edge-taker campaign: opportunity verification (read-only)

Campaign `aec-cbb-gnzg-ucla-2026-12-05`, window 04:35–06:35Z, on d40c7ebc1. Nothing here placed, previewed or cancelled an order, and no credential was read.

The questions asked were:
1. How close did we come to qualifying entries?
2. Are we missing opportunities because of latency?
3. Did other live markets offer better edges?

## 1. How close we came: not close

**Source.** The engine's own `CANDIDATE_EVAL` `taker_entry` lines from 04:49 to 05:43Z: 91 lines in `engine_candidate_eval_0449_0543.jsonl`.

The logger emits at most one line per 30 s per (slug, side), with `rate_dropped` 0. The engine evaluates about every 5 s, so these lines are a sample. Any passing evaluation would also have produced a `TAKER_TRADE` line, and there was none in the whole window.

**Results.**
- **Decisions.** All 91 were `rejected / edge_below_threshold`.
- **Edge.** Median −1.3c, p90 −0.4c, best **+1.38c** (05:21:54Z, NO side, fair 0.66 against ask 0.63). The threshold is 3c.
- **Expected round trip.** Best **−2.31c**. The rule requires at least +0.5c.
- **The binding gate is the round trip, not the 3c threshold.** From the rule's own algebra:

  `rt = −0.7·spread + 0.6·edge − 0.4·entry_fee − exit_fee − 0.005`

  With the observed spread of 1–2c and taker fees of 1.6–1.7c per contract per leg at 0.6–0.9 prices, the round-trip gate needs an edge of about **4.3–6.2c** (median 6.2c). The closest evaluation was about **4.7c short**.
- **The fair price was fresh.** Fair age p50 was 0.1 s and max 1.9 s, against a 10 s limit. The band was 2–3c, against a 5c limit.

## 2. Latency

### (a) Fair-feed and book latency did not cost us an entry

The public keyless gateway `GET /v1/markets/{slug}/book` and `/bbo` are **~30 s snapshots** from outside Railway. Measured at 06:03Z (`book_vs_bbo_0603.json`):
- `/book` `transactTime` age was p50 16.2 s and max 30.2 s;
- its touch differed from `/bbo` in 62 of 90 samples;
- both endpoints refresh about every 30 s (`run2` timestamp gaps of 30/31 s in 48 of 54 changes).

A 1 s independent sampler on these endpoints therefore showed apparent rule passes that are artifacts of the cache:
- 05:53:21–37Z: edge 6.5c, round trip +0.8c, on `/book`;
- 06:10:15–30Z: edge 9.5c, round trip +2.4c, on `/bbo`.

It also measured an apparent "international moves first, US follows" lag of about 25 s, which is the cache period, not the market.

The engine's own book is fed by the WebSocket. It moved **with** the international price, within about 1 s:

| Episode | International price | US book (engine `jump_pause` lines) |
|---|---|---|
| 05:53:20Z | Moved to 0.28/0.29 at about 05:53:20Z | 0.22/0.23 → 0.22/0.28 at 05:53:20.22, then → 0.26/0.28 at 05:53:20.44 |
| 06:10Z | 0.38/0.39 at 06:10:09 → 0.47/0.49 at 06:10:15 | 0.37/0.38 → 0.38/0.40 at 06:10:08.63, then → 0.47/0.48 at 06:10:14.74 |

The engine's next evaluations at 05:53:53 and 06:10:39 had edges of −1.9c and −1.2c.

Within the 1 s resolution here, the US book tied or **led** the international price. The opening is at most sub-second and under 3c, while about 6c is needed. No opportunity was lost to engine latency in this game.

### (b) A real latency defect that tonight never reached

When an entry passes every edge gate, the engine sizes it from `top_depth()` (src/pmus_sports_two_sided.py:5041 at d40c7ebc1). That function reads the same ~30 s-cached gateway `/book` and caches it again for `PMUS_TWO_SIDED_DEPTH_TTL_S`, default 10 s, so depth can be **up to ~40 s old**.

With `EDGE_TAKER_DEPTH_MATCH` on, the entry is declined (`TAKER_DEPTH_MISMATCH`) whenever that depth touch differs from the live touch. In a live game that was the case in **69 %** of samples, and almost certainly during the fast moves where an edge would appear.

The check is correct: it fails closed. But it means a genuine passing edge would usually have been declined. It never fired tonight because no entry passed the edge gates.

**Candidate fix (research, default off, not deployed):** take entry and exit depth from the engine's own WebSocket book (the source of `jump_pause` and the touch), not the cached REST `/book`.

### (c) Research tools that used the cached endpoints

- The pre-campaign scan (`scripts/intl_lead/et_prospective_sampler.py`, `live_scan_20261206_0318/`) used `/book`, so its count of "5 rule entries" is likely inflated by the same cache artifact.
- Any research that infers the US-versus-international lead or lag from keyless REST polling has the same problem. It must use a WebSocket tape, such as the recorder or the engine's `jump_pause` lines.

## 3. Other live markets

At 05:44Z the gateway's live list for cbb/cfb/nba/nhl/nfl/atp/wta/itfme/itfwo had 20 live moneylines. Only **two** mapped to an international market:
- Gonzaga–UCLA;
- N. Arizona–S. Dakota (cfb, a category not yet validated).

None of the 18 ATP/ITF tennis markets has an international counterpart by slug (gamma returns 0 rows), so the edge-taker cannot value them.

N. Arizona–S. Dakota, even on the stale `/bbo`:
- price 0.005–0.12, spread 0.5c;
- max round trip **+0.28c**, below the 0.5c minimum;
- **0** rule passes in 12.6 min.

Its apparent edges of 3–4.8c have the same cache artifact.

**No better live market was available** to this rule during the sampled period, 05:44–06:20Z.

**Limitation.** Markets earlier in the window (04:35–05:44Z) cannot be reconstructed for the international side. The recorder stores US books only.

## Files

| File | Content |
|---|---|
| `engine_candidate_eval_0449_0543.jsonl` | The engine's taker_entry evaluations |
| `fast_sampler.py`, `run1_book_samples.jsonl.gz` | 1 s sampler on `/book` (05:44–06:03Z) |
| `fast_sampler_bbo.py` | The same on `/bbo` (06:04–06:35Z); summary in the campaign close report |
| `bookvbbo.py`, `book_vs_bbo_0603.json` | Cache-age measurement |
| `an2.py` | Analysis |
