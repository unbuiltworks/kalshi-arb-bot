# L5 read-only recorder service

One always-on container that replaces the five market-data recorders that
were running as detached processes inside a Claude sandbox (and died with
it). It is **read-only and keyless**: Python standard library only, public
unauthenticated `GET`s to three public hosts, no credential read from the
environment, and no trading module in the image
(`tests/test_l5_recorder_service.py` enforces all of that).

Nothing here is deployed by this commit. The steps below are for the session
that holds Railway access, and only with owner authorization.

## What runs

`recorder_main.py` supervises four child processes and restarts any that
exits or stops heart-beating (`L5_REC_STALL_S`):

| recorder | replaces (scratch) | writes under `$L5_REC_DIR` | row format read by |
|---|---|---|---|
| `sports` | `rec_driver.py` + `cross_venue_sampler.py` | `sports/cross_venue_YYYYMMDD_HHMM.jsonl.gz` | `src/pmus_directional_backtest.load_cross_venue` |
| `soccer` | `rec_driver_soccer.py` + `cross_venue_sampler_soccer.py` | `soccer/cross_venue_*.jsonl.gz` | `scripts/pmus_soccer_replay.load` |
| `mkts` | `market_types/mkt_driver.py` + `mkt_sampler.py` | `mkts/mkts_*.jsonl.gz` | `analysis/l5/sports/market_types/replay.load_mkts` |
| `crypto` | `reward_aware/poll.py`, `qpoll.py`, `index.py` | `crypto/{books,incent,mkt,qinc,index_1s}_*.jsonl.gz` | `analysis/l5/crypto_hourly/reward_aware/an_*.py` |

The fifth scratch recorder (the crypto Stage 0 harness) is **not** included:
it imports the trading controller (`src/pmus_sports_two_sided`), which this
image must never contain, and production now runs Stage 0 itself.

Also in the supervisor:

* **Slates rebuilt automatically** every `L5_REC_SLATE_S` (30 min) from
  `GET gateway.polymarket.us/v1/events?limit=100&offset=N&active=true&closed=false`
  (`rec_slates.py`); a failed rebuild keeps the previous slates and retries
  in 5 min. No hand-built slate, no human.
* **Rotation**: gzip JSONL, a new file at the top of every hour. The file
  being written is `*.jsonl.gz.part` (flushed every cycle, so a crash loses
  at most one cycle) and is renamed to `*.jsonl.gz` when closed.
* **Retention**: closed files older than `L5_REC_RETENTION_DAYS`, then the
  oldest closed files while the directory exceeds `L5_REC_MAX_GB`.
* **Pacing**: ONE token bucket shared by every recorder process
  (`_state/pacer.json`, flock): the total over all recorders and all three
  hosts never exceeds `L5_REC_RPS`. Any HTTP 429 backs every recorder off
  (10 s, doubling to 300 s, or `Retry-After` if longer).
* **Health**: `GET /healthz` (JSON: per recorder alive / restarts /
  last-write age / heartbeat age / files / bytes; request totals, 1-minute
  req/s, 429 count, back-off; slate age) and one `status {...}` log line per
  minute.

## Railway steps (parent session, with owner authorization)

1. In the existing project, **create one new service** from GitHub repo
   `unbuiltworks/kalshi-arb-bot`, branch `dev/l5-recorder-service`. Name it
   e.g. `l5-recorder`. Do not reuse or touch any existing service.
2. Service settings -> **Config-as-code path**:
   `deploy/l5_recorder/railway.json`. That file sets the Dockerfile
   (`deploy/l5_recorder/Dockerfile`), watch patterns
   (`deploy/l5_recorder/**`, `src/pmus_market_types.py` - commits elsewhere
   in the repo do not redeploy it), restart policy `ALWAYS`, healthcheck
   `/healthz`, one replica. Root directory stays the repo root.
3. **Attach a volume** to the service, mount path `/data`, 5 GB is enough
   for the defaults (see cost below).
4. **Variables: none are required, and no secret of any kind.** In
   particular do NOT attach the bot's shared variables / any `PMUS_*`,
   API-key or private-key variable to this service - it does not read them
   and must not have them. Optional variables are in the table below.
5. Deploy. `status` lines appear once a minute; `/healthz` answers on the
   port Railway injects (`PORT`).
6. Only if recordings are to be pulled over HTTP (see Retrieval): set
   `L5_REC_TOKEN` to a fresh random string of at least 24 characters
   (`python3 -c "import secrets;print(secrets.token_urlsafe(32))"`) and
   generate a public domain for the service. Without the token the
   `/files` endpoints answer 404 and the service needs no public domain at
   all.

Keep exactly **one** replica: two would write the same files and double
the request rate.

### Environment variables (all optional)

| variable | default | meaning |
|---|---|---|
| `L5_REC_DIR` | `/data` | data directory (the volume mount) |
| `PORT` | `8080` | health / download port (Railway sets it) |
| `L5_REC_ENABLE` | `sports,soccer,mkts,crypto` | recorders to run |
| `L5_REC_RPS` | `3` | TOTAL public requests per second, all recorders, all hosts |
| `L5_REC_BACKOFF_S` / `L5_REC_BACKOFF_MAX_S` | `10` / `300` | first and largest 429 back-off |
| `L5_REC_SLATE_S` | `1800` | slate rebuild period |
| `L5_REC_SLICE_S` | `1800` | how often each recorder re-picks its games |
| `L5_REC_SPORTS_MAX` | `20` | moneyline games sampled at once (earliest start first) |
| `L5_REC_SOCCER_MAX` | `12` | soccer legs sampled at once (4 matches) |
| `L5_REC_MKTS_MAX` | `16` | spread/total/prop pairs sampled at once |
| `L5_REC_{SPORTS,SOCCER,MKTS}_BACK_H` / `_AHEAD_H` | `3.5/4`, `2.5/1`, `3.5/1` | game window around now, hours |
| `L5_REC_SLATE_BACK_H` / `L5_REC_SLATE_AHEAD_H` | `6` / `36` | events kept in a slate |
| `L5_REC_RETENTION_DAYS` | `7` | delete closed recordings older than this |
| `L5_REC_MAX_GB` | `5` | then delete oldest until under this |
| `L5_REC_STALL_S` | `600` | restart a recorder with no heartbeat for this long |
| `L5_REC_RUN_UID` | `10001` | uid the service drops to after taking the volume (`0` = stay root) |
| `L5_REC_TOKEN` | unset | enables token-guarded read-only downloads |

### Request budget and fidelity (read before raising anything)

The production bot shares the venue's 25 req/s per-IP limit if Railway
egress is shared, so the default is a conservative **3 req/s total**. The
crypto recorder needs about 0.85 req/s at its fixed cadence; the pair
recorders share the rest, two requests (one per venue) per instrument per
cycle. At the defaults a full house (20 + 12 + 16 instruments) is sampled
about once every 45 s. The sandbox recorders sampled up to 60 + 60 + 44
instruments every 3-4 s, i.e. tens of requests per second, which is NOT
appropriate next to the production bot. To trade budget for fidelity, raise
`L5_REC_RPS` and/or lower the `*_MAX` counts; cycle time is roughly
`2 x instruments / (L5_REC_RPS - 0.85)` seconds, floor 3-4 s. Only about
60% of requests go to `gateway.polymarket.us` (the venue the bot trades
on); the rest go to the international public hosts.

### Cost drivers

Measured in the local soak of this image (see the commit message / report
for the run): CPU a few percent of one core, RAM about 120 MiB steady with a
short peak during each slate rebuild, well inside the smallest Railway
instance.

* **Soak 2026-11-29 14:40-15:03 UTC (22 min, all four recorders, defaults)**:
  3,924 requests (gateway.polymarket.us 2,432, clob 1,344, gamma 148),
  1-minute rate pinned at 2.999/3.0, zero 429s, zero restarts, zero
  tracebacks; supervisor + 4 children ~150 MiB RSS total (21-34 MiB each),
  ~0.3-0.4% CPU per child; 194 KB compressed in 22 min (~13 MB/day at that
  slate). sports 10 games, soccer 12 legs, crypto 5 streams; mkts had no
  game inside its 1 h-ahead window (first start 17:00 UTC), verified
  separately for 7 min with `L5_REC_MKTS_AHEAD_H=4` (16 pairs, 465 rows).
  Loaders: `load_cross_venue` (sports 10, soccer 12), `pmus_soccer_replay.load`
  (12), `market_types/replay.load_mkts` (16), `an_timing.py` all read it.
* **CPU / RAM**: negligible; the slate rebuild (49 listing pages, ~115 MB of
  JSON every 30 min) is the only spike.
* **Egress (billed)**: tiny - request headers only, plus whatever is
  downloaded through `/files`. The ~5-6 GB/day of listing/book responses is
  ingress.
* **Volume**: compressed output is on the order of 100-300 MB/day at the
  defaults; retention caps it at `L5_REC_MAX_GB` (5 GB) regardless.

## Retrieval (recordings must come back for replay)

Simplest that works without a shell on the box: the token-guarded HTTP
endpoint. With `L5_REC_TOKEN` set and a public domain generated:

```
export L5_REC_TOKEN=...            # the same value set on the service
python3 deploy/l5_recorder/rec_fetch.py https://<service-domain> ./l5rec \
        --legacy ./l5rec_legacy
```

`rec_fetch.py` lists `GET /files`, downloads every closed file it does not
already have (incremental; add `--parts` to also take the open hour), and
`--legacy` unpacks into the layouts the replay scripts were written for:
`rec/cross_venue_*.jsonl`, `rec_soccer/cross_venue_*.jsonl`,
`rec_mkts/mkts_*.jsonl`, `crw3/{books,incent,mkt,qinc,index_1s}.jsonl`.
The endpoint is GET-only, serves only `*.jsonl.gz[.part]` under the data
directory, compares the token in constant time (header
`Authorization: Bearer <token>` or `?token=`), and a token shorter than 24
characters leaves it disabled. The token guards recordings of public data
only; it is not a trading credential and the recorders never see it.

Alternative with no token and no public domain: `railway ssh` into the
service and `tar -C /data -cf - sports soccer mkts crypto | ...`, then
`python3 deploy/l5_recorder/rec_fetch.py --unpack <dir> <legacy_dir>`.

Replay loaders, as verified on soak output:

```
python3 - <<'E'                       # sports / soccer
from src import pmus_directional_backtest as B; import glob
print(len(B.load_cross_venue(sorted(glob.glob("l5rec/sports/*.jsonl.gz")))))
E
python3 analysis/l5/sports/market_types/replay.py l5rec_legacy/rec_mkts
python3 analysis/l5/crypto_hourly/reward_aware/an_timing.py l5rec_legacy/crw3
```

## Local run / build

```
L5_REC_RUN_UID=0 L5_REC_DIR=/tmp/l5rec PORT=18080 \
    python3 deploy/l5_recorder/recorder_main.py
docker build -f deploy/l5_recorder/Dockerfile -t l5-recorder .
docker run --rm -p 8080:8080 -v l5rec:/data l5-recorder
python3 -m pytest tests/test_l5_recorder_service.py -q
```
