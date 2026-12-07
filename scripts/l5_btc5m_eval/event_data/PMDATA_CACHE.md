# PMData raw cache, quota buckets and re-acquisition plan

Scope: PMData Polymarket US raw parquet (`l2`, `trades`). All P&L built on this tape is SIMULATED, never realized.

## Why

The raw files lived in the untracked `data/pmdata/` folder and were lost on a container restart. Every one of them
had been paid for out of the free download allowance. This tooling makes a downloaded file durable once, and makes a
second download of the same file impossible without an explicit, counted `--allow-refetch`.

## Ledger facts (read before deciding)

- `reports/evidence/pmdata_20261206/download_ledger.jsonl` (this branch, based on `dev/l5-hybrid-shadow` @ 03f0ba031)
  has **361 status-200 rows**: 180 market-days x (l2 + trades) downloaded on 2026-12-06, plus row 392 (below).
  The "80 downloads + one 401" view is the ledger as of commit `d64a13353` (rows 1-81). Commits `bda9ec5b9`,
  `b09462225`, `7cc6cab0a`/`025629d97` added 280 more 200s (and 30 l2 410s for Nov 7).
- If the free tier was 600 downloads at signup and nothing else was used, the remaining allowance would be about
  **Dashboard (2026-12-07): 289 / 650 left, 361 used**, matching the ledger exactly. The free tier is 650, not 600. Check the PMData
  dashboard before any counted run and lower `global_cap` in `quota_buckets.json` if needed.
- All raw files of all 180 market-days are lost, not only the first 80.
- Row 392 = the manual key-check refetch of `trades 2026-11-14 cpc-btc-updown-5m-2026-11-14-0010z`
  (sha256 `86e2f25f...82d3`, 66000 bytes, 04:57:11Z). The owner called it "row 81"; row 81 is taken in the full
  ledger, so it is appended as row 392 with `refetch=true, counted=false` (it predates the quota epoch 04:58Z and is
  already netted out of 519). That file is NOT part of the first 80 (it came from the Nov 13-14 batch), so the
  first set still needs all 80 files.

## Cache: branch `data/pmdata-raw`

Orphan branch, layout:

```
MANIFEST.jsonl                                       url, type, date, slug, bytes, sha256, fetched_utc, ledger_row_id[, refetch]
README.md
polymarket_us/{type}/{YYYY}/{MM}/{DD}/{slug}.parquet
```

`pmdata_cache.py` (local working copy default `data/pmdata-cache/`, gitignored, its own sparse blob-filtered clone):

| function | does |
|---|---|
| `ensure_local(root, remote=None)` | init/fetch the branch with `--filter=blob:none`, sparse-checkout only MANIFEST/README; creates the orphan branch if the remote has none |
| `lookup(type, date, slug)` | manifest row + `local_path`; adds the file to the sparse set (lazy blob fetch), verifies sha256, self-heals a modified working file from the committed blob |
| `put(file, type, date, slug, sha256, ...)` | verifies sha256, refuses different content for an existing key, no-op for identical content, appends manifest, commits, pushes with retry (fetch + rebase on rejection, backoff 2/4/8/16 s) |
| `link_legacy()` | symlinks materialized files into `data/pmdata/{type}/{YYYY-MM-DD}/{slug}.parquet` for `hbt_benchmark.pmdata_windows` and the completion-gate scripts |

Remote: `$PMDATA_CACHE_REMOTE`, else the repo's `origin`. Optional `$PMDATA_CACHE_COMMIT_TRAILER` is appended to
cache commit messages.

**Push guard (licensed data).** `put()` pushes only when `PMDATA_CACHE_PUSH_PRIVATE_CONFIRMED=1`. The GitHub repo
`unbuiltworks/kalshi-arb-bot` is **public** (checked 2026-12-07), and the earlier `.gitignore` note says the raw files
are licensed and stay local. So the branch was built and committed locally (also mirrored as a local branch in the
main checkout) but **not pushed**. To make it durable: point `PMDATA_CACHE_REMOTE` at a private repository (or make
this repo private), then `PMDATA_CACHE_PUSH_PRIVATE_CONFIRMED=1 python3 -I pmdata_cache.py push`.

## Fetch order and quota (`pmdata_fetch.py`)

Per file: 1) local cache -> 2) data-branch manifest -> 3) historical ledger (any 200 row => `REFETCH_BLOCKED` unless
`--allow-refetch`) -> 4) quota check -> one GET -> `put()` into the cache. Trades are requested only when the
market-day's l2 is available.

`quota_buckets.json` (hard ceilings, epoch `2026-12-07T04:58:00Z`):

| bucket | cap |
|---|---|
| own_live_overlay (own live BTC5m windows) | 120 |
| btc5m_hist (NEW stratified windows only) | 80 |
| sports_reward (reward-eligible sports) | 50 |
| crypto_other (ETH/SOL/XRP) | 30 |
| reserve | 9 |
| global | 289 (dashboard-verified 2026-12-07: 289/650 left, 361 used) |

Split per #251 (2026-12-07 05:43Z). No blanket re-download of the lost Nov 8-14 set. Ceilings, not targets.

A counted download = ledger row with `status 200, counted=true, utc >= epoch`, tagged with its bucket and `refetch`.
Refusal when bucket+1 or global+1 would exceed the cap. 401/403/404/410/5xx/network errors are logged with
`counted=false`. Rows never contain headers or keys (asserted). The key header is sent only if `PMDATA_API_KEY` is
set; otherwise the proxy injects it.

```
python3 -I pmdata_fetch.py --quota
python3 -I pmdata_fetch.py --manifest M.json --bucket btc5m_hist --dry-run [--allow-refetch]
python3 -I pmdata_fetch.py --manifest M.json --bucket btc5m_hist [--allow-refetch]      # spends quota
```

## Plans (dry-run only; nothing was downloaded)

Generated by `pmdata_plan.py` from the free catalog `public-data.pmdata.dev/v1/polymarket_us/markets.parquet` and the
ledger; files in `reports/evidence/pmdata_cache_20261207/` (`dry_run_out.txt` holds the raw output).

| plan | manifest | without `--allow-refetch` | with `--allow-refetch` (btc5m_hist) |
|---|---|---|---|
| first set (ledger rows 1-81) | `reacq_original80.json`, 40 days | 40 l2 `REFETCH_BLOCKED`, 0 counted | **80 counted refetches**, bucket 160 -> 80 left |
| all lost | `reacq_all_lost.json`, 180 days | 180 l2 `REFETCH_BLOCKED`, 0 counted | 359 needed (360 minus the cached file); refused at **160** (BUCKET_CAP) |
| new stratified | `btc5m_hist_candidates.json`, 80 days | **160 counted new**, bucket full | n/a |

The bucket holds 160, so the owner chooses: re-buy the first 80 files plus 40 new market-days, or 80 new market-days,
or raise the bucket from `reserve` / `own_live_overlay`. A full re-buy of all 359 lost files does not fit the 239
that the ledger implies are left.

Stratified candidates: BTC5m windows dated 2026-11-08..2026-11-15 (free = before 2026-11-16, 21 days before
2026-12-07), not in the ledger in any status, settlement-checkable (catalog close 300-360 s after the slug start and
the record span covers the day). 42 strata = weekday x 4-hour block, round-robin, all 24 UTC hours (2-4 each),
weekdays 11-12 each, by date Nov 8:5, 9:12, 10:12, 11:11, 12:11, 13:12, 14:11, 15:6. Pool 2118 windows; seeded and
outcome-blind. The volatility stratum is a PROXY (UTC-hour regime low/mid/high = 30/30/20) because the catalog has no
prices; realized volatility is measured from the tape after download. Settlement is still inferred from the tape
(`hbt_benchmark.infer_settlement`); the catalog check only shows a normal 5-minute close.

## Catalog coverage for `sports_other` (catalog only, free window = market_end before 2026-11-16)

- Sports: 1,275,296 free markets across 97,131 events. By type: props 644,932, totals 252,853, spreads 201,874,
  moneyline 77,084, drawable_outcome 76,699, futures 21,854. Top leagues by slug: cfb, mlb, nba, nfl, setkameua
  (table tennis), nhl, atp, cbb, wta, mls, cs2 (esports), epl, lal, bun. Every day of Nov 2-15 has 11k-40k markets.
- Other crypto: 527,053 free markets: BTC/ETH/SOL/XRP hourly range and strike ladders dominate; L5-like up/down
  families: btc 15m 5,084, eth/sol/xrp 5m about 3,920 each, eth/sol/xrp 15m about 2,950 each, 1h about 750-1,300.
- With 40 downloads (20 market-days), sports_other covers a pilot only. Choose moneyline markets with deep books first.
