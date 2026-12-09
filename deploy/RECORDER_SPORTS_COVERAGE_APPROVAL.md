# Recorder Sports coverage: approval package (DISARMED)

Service `pmus-ws-evidence-recorder` (`71b6ea99-ea6a-4b20-9602-fa873721ed35`),
production environment `f3642d27-26dc-4e21-9170-bc76290c076f`. Read-only
market-data service with no order path. Owner directive: #251 comment
7537638364. **Nothing is deployed and no variable is changed by this
package.** The owner's own approval is still needed, for the exact SHA,
before any deploy or variable change.

## 0. Why

The Sports fill calibration (`dev/l5-sports-fill-calib` `bf59d71f`) found
the following gaps:

- The recorder has never recorded NBA, NHL or soccer.
- Its Sports trade tape covers only the tennis and table-tennis add-on
  leagues, from about Dec 3.
- `PMUS_BOOK_ROWS` is filtered to BTC, and there are no Sports ladder rows.

Our own Sports fills are mostly `aec-` moneylines:

| Series | Fills |
|---|---|
| `aec-setkameua` | 64 |
| `aec-atp` | 41 |
| `aec-nba` | 35 |
| `aec-utr` | 28 |
| `aec-cfb` | 25 |
| `aec-atpdb` | 16 |
| `aec-setkamecz` | 11 |
| `aec-nhl` | 2 |

Soccer appears only as `atc-lal` / `atc-sea` props (scratch `sports_fills.csv`).

## 1. Exact SHAs

- **Code under approval: `e3e31a5b270af366bb0bceaad647e531f34f00d6`**, on top of `8e34412e`
  (book-cap code), on `dev/l5-recorder-book-cap`. **The code SHA changed.**
  `8e34412e` cannot select a bounded Sports set for ladders, because
  `PMUS_WS_LADDER_MARKETS` is exact-only and Sports slugs change every
  game.
- Default-unchanged: with the new variables unset, output is byte-identical
  to `8e34412e`. See section 7.
- Deployed today (read-only, 2026-12-09): deployment `f3ceecd3`, commit
  `071697c8`, branch `release/pmus-ws-recorder-subs-retention`.
  `e3e31a5b270af366bb0bceaad647e531f34f00d6` is two code commits on top of it: `8e34412e` and this change.
- **Candidate-file targeting (`PMUS_WS_CANDIDATES_URL` /
  `PMUS_WS_CANDIDATES_FILE`) is NOT supported by `071697c8` or by
  `8e34412e`.** Neither contains the names (`git grep`). It exists only as
  the patch in the Sports shadow RC `78a8e346`
  (`deploy/patches/recorder_sports_candidates_on_071697c8.patch` plus
  `src/pmus_sports_candidates.py`). That patch is not used here, for three
  reasons:
  1. When fresh, it **returns before** the series path, so BTC windows
     would arrive only through rolling-window forcing.
  2. It **raises the seat cap** up to 200.
  3. It depends on a publisher in the Sports service that is not deployed
     (RC `78a8e346`).

  This package uses the recorder's existing gateway add-on machinery
  instead. It has its own cap and needs no other service.

## 2. How markets are selected (code at `e3e31a5b270af366bb0bceaad647e531f34f00d6`; 8e34412e semantics unchanged)

| Variable | Format | Matching | Limits |
|---|---|---|---|
| `PMUS_WS_BOOK_LOG_MARKETS` (exists) | comma list | **substring** of the slug (`book_log_wanted`); empty = every market in state | only markets in the in-memory state, i.e. subscribed or idle under 2 h; rows per market per emission = `PMUS_WS_BOOK_LOG` (<= 400); 8 markets per line |
| `PMUS_WS_BOOK_LOG_MARKETS_PER_DOC` (**new**) | int | n/a | unset/<=0/non-int -> 8 (unchanged); clamped to [1, 8], so it can only shorten lines |
| `PMUS_WS_LADDER_MARKETS` (exists) | comma list | **exact** slugs only | plus the rolling BTC windows when `PMUS_WS_LADDER_ROLLING=YES` |
| `PMUS_WS_LADDER_SPORTS` (**new**) | exactly `YES` | adds the **exact** slugs of the current Sports cover set to the ladder selection | <= `PMUS_WS_SPORTS_MAX`; read from the cache only, never a pattern or a network read |
| `PMUS_WS_SPORTS_LEAGUES` (**new**) | comma list of event-slug heads (`nba,nhl,...`) | live events whose slug head is listed, from `/v1/events?live=true`, reward-eligible markets only (`/v1/incentives`), moneylines (`aec-`/`a5c-`) only | ranked by list order, then slug; **capped at `PMUS_WS_SPORTS_MAX`**; refreshed at most every `PMUS_WS_ADDON_REFRESH_S` (300 s); GET-only, paced <= 2 GET/s |
| `PMUS_WS_SPORTS_MAX` (**new**) | int | n/a | default 12; <=0/non-int -> 12; clamped to <= 32 |
| `PMUS_WS_SPORTS_PROPS` (**new**) | exactly `1` | also include props | default off |
| `PMUS_WS_ADDON_LEAGUES` / `_MAX` (exist, unchanged) | as today | tennis/table tennis add-on | its own cap; the Sports set has a **separate** cap, so the two never crowd each other out |
| `PMUS_WS_TRADES_LOG` (exists) | int | **no market filter**: every market in state | Sports trades are emitted automatically once subscribed |

Further behaviour of the cover set:

- **Seats.** The cover set is added to the planner's protected list
  **after** the BTC rolling windows, so BTC's seats are pinned first.
- **Lifecycle.** A game that ends leaves the live set at the next refresh.
  Its ladder is then released by `drop_stale_ladders`, and its seat is
  freed.
- **Shadow evaluator.** The BTC shadow-policy evaluator
  (`L5_SHADOW_POLICY_EVAL`) is **never fed a Sports book**, and its rollover
  `keep` set stays BTC-only.

## 3. Proposed coverage

**N = 12 Sports markets** (`PMUS_WS_SPORTS_MAX=12`), moneylines only, in
priority order NBA, NHL, then soccer:

- `nba` and `nhl` are confirmed by our own fills.
- `lal` and `sea` are seen in our fills as `atc-lal` / `atc-sea`.
- `epl` and `ucl` are unverified head names. A head that matches no live
  event costs nothing; the `sports_live_events` diagnostic in
  `PMUS_WS_STATUS` shows which matched.

The reasons for 12:

- Typical concurrent live NBA + NHL moneylines are about 6-15.
- The raw-tape retention cost below grows linearly with N.
- 12 keeps the high-activity case above one day of retention with the
  gzip change.
- Football (`nfl`, `cfb`) is traded by the lane too. It is left out per the
  directive, and can be appended to the list later at no code cost.

Scope limit: discovery is the **live** set only. Pre-game quoting before a
game is marked live is not covered.

## 4. Volume estimate (per added market and for N = 12)

### Measured inputs (read-only, 2026-12-09)

- **BTC 15m book tape:** 50 rows per 5.1 s emission, i.e. ~10 book states/s
  per live BTC market (`PMUS_BOOK_ROWS` 02:03:15-02:03:25Z,
  `cap_per_market` 400). Emission cadence is ~5 s.
- **Whole socket:**
  - 00:55-01:10Z: 47,026 book and 33,083 trade frames in 847 s, about
    55 book/s and 39 trade/s over 36-46 markets (`PMUS_WS_CONN` disconnect
    counts).
  - Other sessions are similar: 37-57 k book frames per 600-1,141 s.
  - About 20/s of the book frames are the live BTC 5m and 15m windows. That
    leaves about 1 book state/s per tennis/table-tennis market on average.
- **Raw tape:** ~2.4 GB/h for ~95 msgs/s, i.e. **~7.0 KB per frame**
  (from the book-cap package's 2.3-2.5 GB/h).
- **Row sizes (compact JSON):** book 136 B, ladder (4 rungs/side) 281 B,
  trade 154 B. Per-line envelope (schema and labels): about 1.1 / 1.0 /
  0.6 KB for book / ladder / trade.

### Assumed inputs

NBA, NHL and soccer have never been recorded, so their per-market rates
cannot be measured:

- **typical:** 1 book state/s and 0.3 trades/s, the measured tennis/TT
  average;
- **high:** 5 book states/s and 1 trade/s, i.e. half a live BTC window.

The post-deploy check measures the real rates, and N can be adjusted from
them.

### Log lines and bytes (book, ladder and trades)

Settings assumed: ladder cap 80 per 5 s; 2 markets per line for book (new
variable), ladder (fixed) and trades (book-cap package).

| Case | Per added market | N = 12 lines | N = 12 bytes |
|---|---|---|---|
| typical | 0.46 KB/s = **40 MB/day** (rows only) | <= 3.6 lines/s (<= 311 k/day) | **~0.76 GB/day** incl. envelopes |
| high | 2.24 KB/s = **193 MB/day** | <= 3.6 lines/s | **~2.6 GB/day** |

- **Rate limit.** Railway's limit is about 500 lines/s per replica. The
  addition is at most 3.6 lines/s, under 1% of it. Lines are printed only
  for markets with fresh rows.
- **Truncation.** The limit is 81,920 bytes per line.
  - With `PMUS_WS_BOOK_LOG_MARKETS_PER_DOC=2`, the worst book line (2
    markets at the BTC burst of 160 states) is about 43.5 KB.
  - A Sports book line is about 1.4 KB typical and 6.8 KB high.
  - Ladder lines (2 markets x 80 x 281 B) are at most ~45 KB.
  - At the default of 8 markets per line, a BTC burst could reach ~174 KB,
    hence the new variable.

### Subscription and websocket limits

- **PMUS docs:** the docs in the scratch `pmusdocs/` (orders, settlement,
  collateral, opposing sides, YES/NO) **contain no websocket or
  subscription limits**.
- **The binding limit** is the one measured live and enforced since
  `071697c8`: **10 subscribe frames per connection**
  (`PMUS_WS_PERSIST_MAX_SUBS=10`). With chunk 32 that is at most 160
  markets per connection.
- **Today:** 24-52 markets in 2-4 initial frames. With +12 the count is at
  most ~64, still 4 initial frames. Games starting add incremental frames,
  so `persist_refresh:sub_slots` refreshes may come a little more often.
  Today they come every 10-19 min, with gaps of 1.2-2.3 s, each recorded
  as a `PMUS_WS_GAP` row.
- **`PMUS_WS_MAX_MARKETS`** (its value was not read) must be at least the
  current subscription count + 12. **Owner: confirm >= 64.** The 2026-12-08
  read noted a discovery cap of 160.

### Raw tape and retention

- **Budget and pruning.** Every subscribed market's frames go to the raw
  tape. The budget is 20 GiB = 21.47 GB (`budget_bytes` from the status
  row), and the oldest parts are pruned first.
- **Formula.** The same as the book-cap package:
  retention ≈ (B − U·R) / (0.097·R) + U, where:
  - R = raw GB/h;
  - U = hours kept uncompressed (`PMUS_WS_RAW_GZIP_AFTER_HOURS`, code
    default 3, not set);
  - 0.097 = measured gzip ratio.
- **Frame-size assumption.** Sports frames are assumed to cost the same
  ~7 KB as today's average frame. That is pessimistic if Sports books are
  shallower than BTC.

| Case | Raw R | Retention, U = 3 (today) | Retention, **U = 1** |
|---|---|---|---|
| now (no Sports) | 2.40 GB/h | **~64 h** (book-cap doc: ~60 h without the +U term) | ~83 h |
| + 12 typical | 2.79 GB/h (+16%) | **~51 h** | **~70 h** |
| + 12 high | 4.22 GB/h (+76%) | **~25 h** | **~43 h** |

**Recommendation: set `PMUS_WS_RAW_GZIP_AFTER_HOURS=1` in the same change.**

- Code reference: `raw_gzip_after_hours()`, float, unparsable -> 3.
- It recovers more than the Sports cost in the typical case, and keeps the
  high case above 1.5 days.
- Hourly parts are closed every hour, and gzip runs on its background
  thread (35 parts compressed so far, verified lossless).

**Volume (disk).** About 32 GB of 48.9 GB is used. The raw budget caps
the tape, so Sports can only shorten retention; it cannot fill the volume.
`md_capture` has its own 8 GiB budget and is unchanged. No free-space
floor is enforced today (`PMUS_WS_RAW_MIN_FREE_BYTES` is unset); see the
book-cap package.

### Memory

Per market:

| Structure | Size |
|---|---|
| `bbo_history` (2,000 entries) | ~1 MB |
| `ladder_history` (240 x 16 rungs) | ~0.3 MB (code note) |
| trades (500) | ~0.25 MB |
| seen-sets | <= ~1 MB |
| **Total** | **~2.5 MB per market** |

- 12 live markets plus up to 12 recently ended ones (kept 2 h by
  `prune_state`) come to **~60 MB**.
- Service memory over 7 days was 0.35-3.75 GB (average 2.04) against a
  32 GB limit.
- `PMUS_WS_STATE_MAX_MARKETS` (1,500) still bounds the total.

## 5. Variables (exact)

Combined with the book-cap item (recommended), set after deploying
`e3e31a5b270af366bb0bceaad647e531f34f00d6` with nothing else changed first.

**Book cap (from `RECORDER_BOOK_CAP_APPROVAL.md`, unchanged):**

```
PMUS_WS_LADDER_HISTORY=240
PMUS_WS_LADDER_LOG_CAP=80
PMUS_WS_TRADES_LOG_MARKETS_PER_DOC=2
PMUS_WS_TRADES_LOG=500
```

**Sports coverage (this item):**

```
PMUS_WS_SPORTS_LEAGUES=nba,nhl,epl,lal,sea,ucl
PMUS_WS_SPORTS_MAX=12
PMUS_WS_LADDER_SPORTS=YES
PMUS_WS_BOOK_LOG_MARKETS_PER_DOC=2
PMUS_WS_BOOK_LOG_MARKETS=<existing value>,aec-nba-,aec-nhl-,aec-epl-,aec-lal-,aec-sea-,aec-ucl-
PMUS_WS_RAW_GZIP_AFTER_HOURS=1
```

- **`PMUS_WS_BOOK_LOG_MARKETS`.** The existing value was not read. The
  owner **appends** the six prefixes to whatever is there, so BTC stays
  selected. The log at 02:03Z shows `cpc-btc-updown-15m-*` selected.
- **Do not set** `PMUS_WS_SPORTS_PROPS`.
- **Do not change** `PMUS_WS_ADDON_LEAGUES` or `PMUS_WS_ADDON_MAX`.

### Separate-item alternative

1. Deploy `e3e31a5b270af366bb0bceaad647e531f34f00d6` and apply the book-cap variables only. Output is
   identical to `8e34412e`, so the book-cap package's checks apply
   unchanged.
2. After that item PASSes (at least 1 h), set the Sports variables.

### Preconditions (owner)

1. Approval in the owner's own words for `e3e31a5b270af366bb0bceaad647e531f34f00d6`.
2. Confirm `PMUS_WS_MAX_MARKETS` >= 64.
3. Confirm `PMUS_WS_LADDER_HISTORY` is 240. Sports ladders use the same
   history.
4. Take "before" log dumps (section 6) inside log retention, before the
   change.
5. The book-cap ladder check (`tools/check_recorder_ladder_cap.py`) PASSes,
   or both are checked together.
6. No live trading, arming or Sports-service change is part of this item.

## 6. Verification (read-only, after at least 1 h with a live NBA/NHL slate)

1. `list-deployments`: SUCCESS on `e3e31a5b270af366bb0bceaad647e531f34f00d6`, with no restart loop.
2. Dump the logs with `get-logs`, `limit: 500`, in 10-20 minute slices
   covering the hour, for each filter: `PMUS_BOOK_ROWS`,
   `PMUS_LADDER_ROWS`, `PMUS_TRADE_ROWS` and `PMUS_WS_GAP`.
   - Take "before" dumps the same way before the change.
   - Save them in a scratch directory, never in the repository.
3. Run:

   ```
   python3 tools/check_recorder_sports_coverage.py \
       --before before_*.json --after after_*.json \
       --sports-prefixes aec-nba-,aec-nhl-,aec-epl-,aec-lal-,aec-sea-,aec-ucl- \
       --max-sports 12 --expect-ladder --gap-s 60
   ```

   **PASS (exit 0)** requires all of:
   - no unparseable line and no line >= 81,920 B (no truncation);
   - BTC 5m **and** 15m present in both the book and ladder tapes;
   - BTC ladder rows per covered minute >= 0.8 x before;
   - at most 12 Sports markets per tape and at least 1 with book rows;
   - every Sports book market also has ladder rows;
   - no Sports inter-row gap over 60 s unless it overlaps a `PMUS_WS_GAP`
     record. Those are reported, not failed: a disconnect is recorded and
     never backfilled.

   The per-market output includes rows, span, gap p50/p99/max,
   emissions and at-cap counts. Exit 2 means fail, exit 3 means no data.
   It is tested on synthetic logs in
   `tests/test_check_recorder_sports_coverage.py`.
4. **BTC continuity:**
   - Run `python3 tools/check_recorder_ladder_cap.py --before ... --after ...`
     (book-cap PASS criteria).
   - From `dev/l5-btc5m-exp40` (`e0f8d6b1`), run
     `python3 analysis/l5/btc5m/exp40/analyze.py --recorder <dumps> --check-recorder <current BTC 5m slug(s)>`.
     It must print `"verdict": "PASS"`.
5. `PMUS_WS_STATUS`:
   - `discovery.sports_targets` <= 12, and `sports_error` is null;
   - `raw_retention` `kept_bytes` and `volume.free` follow the expected
     trend, with no new deletion error;
   - measure the real Sports frame rate from `PMUS_WS_CONN` counts. If the
     high case is reached, lower `PMUS_WS_SPORTS_MAX`.
6. No new `PMUS_WS_VENUE_ERROR`. `sub_slots` refreshes stay at no more than
   ~2x the hour before, each gap <= 3 s.

### Restart and resubscribe behaviour

The verification covers all of these:

- **Boot.**
  - The first discovery runs before the socket connects and fills the
    Sports cache (2-4 paced GETs), so the cover set is in the first
    subscribe.
  - The boot gap is written as a `gap` row with `reasons:["boot"]`.
  - Ladder and seen-sets are in memory only. Restart hydration replays the
    newest tape (`PMUS_WS_HYDRATE_MAX_BYTES`), so rows emitted shortly
    before a restart **can be emitted again** after it. This already
    happens for BTC today. Consumers dedupe on (slug, t), and the check
    tool does.
- **Persistent refresh** (`sub_slots`, `max_session`): one reconnect with
  exactly the wanted set, about 1-2 s blind, recorded in `PMUS_WS_GAP`
  with the market list. The check tool attributes Sports gaps to these
  records.
- **Cover-set change** (every 300 s, or when a game starts or ends):
  - added markets get a new subscribe frame, or a refresh when frames run
    out;
  - removed markets lose their pin and ladder at the next plan cycle;
  - with `PMUS_WS_PERSIST_UNSUB`, a removed market is also released when
    its whole frame is dead.
- **Gateway failure:** the add-on machinery degrades to what it gathered,
  with the error in `sports_error`. It never raises, and BTC series
  discovery is independent of it.

## 7. Default-unchanged proof and tests

- **A/B byte check** (`bytecheck/ab2.py`, kept out of the repository).
  - It imports the recorder from `8e34412e` (`git archive`) and from
    `e3e31a5b270af366bb0bceaad647e531f34f00d6`, with every `PMUS_*` and `L5_*` variable cleared except
    the book log, ladder list and trade cap.
  - It drives `apply_events` with random book and trade frames for 2 BTC
    and 4 Sports/tennis slugs over 40 rounds, emitting book, ladder and
    trade rows and calling `_with_addon` and `ladder_markets`.
  - Result: sha256 `1227598e…5017a`, 364,100 bytes, 28 book / 26 ladder /
    27 trade lines, **identical** for both trees. The only normalisation is
    the emission wall-clock timestamp.
- **New tests:**
  - `tests/test_pmus_ws_recorder_sports_cover.py` (20) pins:
    - off by default;
    - the exact, bounded cover set, moneylines only;
    - the cap parsing;
    - no GET inside the refresh window;
    - degradation on gateway failure;
    - the order base, then Sports, then add-on;
    - the ladder set being exactly the cover set;
    - BTC ladders unaffected;
    - the shadow evaluator never seeing a Sports book;
    - book-line splitting being lossless and bounded.
  - `tests/test_check_recorder_sports_coverage.py` (6) covers the check
    tool.
- **Focused recorder set:**
  - files: `log_caps`, `ladder_retention`, `rollover_extra`,
    `series_discovery`, `persistent_subs`, both check tools, and the new
    file;
  - result: **143 passed**.
- **Full suite:** `tests/` on the code SHA (2026-12-09): 24 failed,
  11597 passed, 27 skipped, 1 xfailed, 72 errors. The errors are environmental:
  the container disk was full (`/` 100%, 325 MB free), so pytest could not
  create `tmp_path` directories (`OSError: could not create numbered dir`).
  The errored recorder files were rerun with `--basetemp` in scratch:
  `persistent_subs`, `sports_cover`, `rollover_extra`, `series_discovery`
  and the check tool gave **97 passed**. The 14 `test_pmus_status_live_handoff.py`
  errors remain, which is the same count reported as pre-existing in
  `RECORDER_BOOK_CAP_APPROVAL.md`. The 24 failures are in
  gemini/lineage/auth/graft/lane-a/chain files and 4 in
  `test_pmus_ws_recorder_persistent_subs.py`; the persistent_subs failures
  are the pre-existing test-order dependence documented in the book-cap
  package, and that file passes in isolation. No failure is in a file this
  change touches.

## 8. Rollback

- **Sports only:** unset `PMUS_WS_SPORTS_LEAGUES`, `PMUS_WS_SPORTS_MAX`,
  `PMUS_WS_LADDER_SPORTS` and `PMUS_WS_BOOK_LOG_MARKETS_PER_DOC`, and
  restore `PMUS_WS_BOOK_LOG_MARKETS` to its previous value. The service
  restarts and output is byte-identical to `8e34412e`.
- **Retention:** unset `PMUS_WS_RAW_GZIP_AFTER_HOURS` to go back to 3 h.
  Parts already gzipped stay gzipped, and readers accept both.
- **Full rollback:** Railway rollback to deployment `f3ceecd3`
  (`071697c8`). No state migration is needed; Sports rows already on the
  tape simply remain until pruned.
