"""L5 read-only recorder service (deploy/l5_recorder): supervisor restart,
slate rebuild, hourly rotation, retention, pacing / 429 back-off, health and
the token-guarded download endpoint, row formats, and the KEYLESS guarantee
(standard library only, nothing that can sign or place an order)."""
import ast
import gzip
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "deploy" / "l5_recorder"
sys.path.insert(0, str(PKG))
import rec_common as C  # noqa: E402
import rec_crypto  # noqa: E402
import rec_fetch  # noqa: E402
import rec_mkts  # noqa: E402
import rec_pairs  # noqa: E402
import rec_slates  # noqa: E402
import recorder_main as RM  # noqa: E402


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t
        self.slept = []

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


# ------------------------------------------------------------- pacing
def test_pacer_caps_total_rate_across_instances(tmp_path):
    ck = Clock()
    a = C.Pacer(str(tmp_path / "p.json"), rps=2.0, clock=ck, sleep=ck.sleep)
    b = C.Pacer(str(tmp_path / "p.json"), rps=2.0, clock=ck, sleep=ck.sleep)
    t0 = ck.t
    for i in range(10):                 # two "processes" share one bucket
        (a if i % 2 else b).acquire("h")
    assert ck.t - t0 == pytest.approx(4.5)     # 10 requests at 2/s
    snap = a.snapshot()
    assert snap["n"] == 10 and snap["hosts"] == {"h": 10}


def test_pacer_does_not_bank_idle_time(tmp_path):
    ck = Clock()
    p = C.Pacer(str(tmp_path / "p.json"), rps=1.0, clock=ck, sleep=ck.sleep)
    p.acquire()
    ck.t += 100                          # long idle: no burst afterwards
    t0 = ck.t
    for _ in range(3):
        p.acquire()
    assert ck.t - t0 == pytest.approx(2.0)


def test_pacer_backs_off_on_429_exponentially_and_recovers(tmp_path):
    ck = Clock()
    p = C.Pacer(str(tmp_path / "p.json"), rps=5.0, backoff_base=10,
                backoff_max=35, clock=ck, sleep=ck.sleep)
    p.acquire()
    assert p.penalize() == 10
    assert p.penalize() == 10            # same burst counts once
    t0 = ck.t
    p.acquire()                          # everyone waits out the back-off
    assert ck.t - t0 == pytest.approx(10)
    assert p.penalize() == 20            # next 429 doubles
    ck.t += 20
    assert p.penalize() == 35            # capped
    ck.t += 35
    assert p.penalize(retry_after=1000) == 35   # Retry-After capped too
    assert p.snapshot()["n429"] == 5
    ck.t += 35 + 2 * 35 + 1              # quiet period: level forgotten
    p.ok()
    assert p.snapshot()["backoff"] == 0.0
    assert p.penalize() == 10


def test_get_json_paces_and_penalizes_429(tmp_path):
    ck = Clock()
    p = C.Pacer(str(tmp_path / "p.json"), rps=1.0, backoff_base=7,
                clock=ck, sleep=ck.sleep)
    seen = []

    class R(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def ok(req, timeout):
        seen.append(req)
        return R(b'{"a": 1}')

    def limited(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 429, "slow down",
                                     {"Retry-After": "30"}, None)
    assert C.get_json("https://x.test/a", _pacer=p, _open=ok) == {"a": 1}
    # keyless: no auth-like header is ever sent
    assert {k.lower() for k in seen[0].headers} == {"user-agent", "accept"}
    with pytest.raises(urllib.error.HTTPError):
        C.get_json("https://x.test/a", _pacer=p, _open=limited)
    s = p.snapshot()
    assert s["n429"] == 1 and s["backoff"] == 30
    t0 = ck.t
    C.get_json("https://x.test/a", _pacer=p, _open=ok)
    assert ck.t - t0 >= 30
    assert s["hosts"] == {"x.test": 2}


# ----------------------------------------------------------- rotation
def test_writer_rotates_hourly_and_repeats_header(tmp_path):
    ck = Clock(1_800_000_000.0 - (1_800_000_000 % 3600) + 3000)   # hh:50
    w = C.RotatingWriter(str(tmp_path), "cross_venue", clock=ck)
    w.set_header({"games": [{"slug": "g"}]})
    w.write({"slug": "g", "n": 1})
    w.flush()
    part = [n for n in os.listdir(tmp_path)]
    assert len(part) == 1 and part[0].endswith(".jsonl.gz.part")
    # a .part is readable up to the last flush while still open
    assert list(C.read_jsonl(str(tmp_path / part[0]))) == [
        {"games": [{"slug": "g"}]}, {"slug": "g", "n": 1}]
    ck.t += 900                                                   # next hour
    w.write({"slug": "g", "n": 2})
    w.close()
    names = sorted(os.listdir(tmp_path))
    assert len(names) == 2 and all(n.endswith(".jsonl.gz") for n in names)
    assert names[0][:-len(".jsonl.gz")].split("_")[-1].endswith("50")
    assert names[1][:-len(".jsonl.gz")].split("_")[-1].endswith("05")
    rows = [[json.loads(x) for x in gzip.open(tmp_path / n, "rt")]
            for n in names]
    assert rows[0] == [{"games": [{"slug": "g"}]}, {"slug": "g", "n": 1}]
    assert rows[1] == [{"games": [{"slug": "g"}]}, {"slug": "g", "n": 2}]


def test_writer_finalizes_crash_leftover_and_never_overwrites(tmp_path):
    ck = Clock()
    w = C.RotatingWriter(str(tmp_path), "books", clock=ck)
    w.write({"a": 1})
    w.flush()
    del w                                 # "crash": .part left behind
    w2 = C.RotatingWriter(str(tmp_path), "books", clock=ck)
    assert all(not n.endswith(".part") for n in os.listdir(tmp_path))
    w2.write({"a": 2})                    # same minute: a new name
    w2.close()
    names = sorted(os.listdir(tmp_path))
    assert len(names) == 2
    got = [r for n in names for r in C.read_jsonl(str(tmp_path / n))]
    assert sorted(r["a"] for r in got) == [1, 2]


# ---------------------------------------------------------- retention
def _mk(root, rel, size, age, now):
    p = Path(root) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x" * size)
    os.utime(p, (now - age, now - age))


def test_retention_age_then_size_oldest_first(tmp_path):
    now = 1_800_000_000.0
    _mk(tmp_path, "sports/a.jsonl.gz", 100, 9 * 86400, now)       # too old
    _mk(tmp_path, "sports/b.jsonl.gz", 400, 3 * 3600, now)
    _mk(tmp_path, "crypto/c.jsonl.gz", 400, 2 * 3600, now)
    _mk(tmp_path, "crypto/d.jsonl.gz", 400, 1 * 3600, now)
    _mk(tmp_path, "crypto/e.jsonl.gz.part", 400, 10, now)         # in use
    _mk(tmp_path, "_state/slate_sports.json", 5000, 9 * 86400, now)
    _mk(tmp_path, "notes.txt", 5000, 9 * 86400, now)     # not a recording
    gone = RM.enforce_retention(str(tmp_path), 7 * 86400, 1000, now)
    assert gone == ["sports/a.jsonl.gz", "sports/b.jsonl.gz",
                    "crypto/c.jsonl.gz"]
    left = sorted(f[0] for f in RM.data_files(str(tmp_path)))
    assert left == ["crypto/d.jsonl.gz", "crypto/e.jsonl.gz.part"]
    assert (tmp_path / "_state" / "slate_sports.json").exists()
    assert (tmp_path / "notes.txt").exists()
    # an abandoned .part (2 h stale) is reclaimable
    _mk(tmp_path, "crypto/e.jsonl.gz.part", 400, 3 * 3600, now)
    assert RM.enforce_retention(str(tmp_path), 7 * 86400, 500, now) == [
        "crypto/e.jsonl.gz.part"]


# --------------------------------------------------------- supervisor
def _sup(tmp_path, specs, slate_cmd=(), ck=None, **env):
    old = dict(os.environ)
    os.environ.update({k: str(v) for k, v in env.items()})
    try:
        return RM.Supervisor(str(tmp_path), specs=specs,
                             slate_cmd=list(slate_cmd), clock=ck or time.time)
    finally:
        os.environ.clear()
        os.environ.update(old)


def test_supervisor_restarts_exited_child_with_backoff(tmp_path):
    ck = Clock()
    sup = _sup(tmp_path, {"sports": [sys.executable, "-c",
                                     "import sys; sys.exit(3)"]}, ck=ck)
    try:
        sup.tick()
        c = sup.children["sports"]
        assert c.starts == 1
        c.proc.wait(10)
        sup.tick()                       # sees the exit, schedules restart
        assert (c.restarts, c.last_exit, c.proc) == (1, 3, None)
        assert c.delay == 2.0
        sup.tick()                       # still inside the back-off
        assert c.starts == 1
        ck.t += 2.1
        sup.tick()
        assert c.starts == 2
        c.proc.wait(10)
        sup.tick()
        assert c.restarts == 2 and c.delay == 4.0
        h = sup.health()
        assert h["recorders"]["sports"]["restarts"] == 2
        assert h["recorders"]["sports"]["alive"] is False
    finally:
        sup.stop()


def test_supervisor_kills_stalled_child_and_restarts(tmp_path):
    ck = Clock(time.time())
    sup = _sup(tmp_path, {"crypto": [sys.executable, "-c",
                                     "import time; time.sleep(60)"]},
               ck=ck, L5_REC_STALL_S=600)
    try:
        sup.tick()
        c = sup.children["crypto"]
        p1 = c.proc
        ck.t += 300
        sup.tick()
        assert p1.poll() is None         # heartbeat not stale yet
        ck.t += 400                      # no heartbeat for 700 s
        sup.tick()
        p1.wait(10)
        sup.tick()
        assert c.restarts == 1
        ck.t += 61
        sup.tick()
        assert c.starts == 2 and c.proc is not p1
    finally:
        sup.stop()


def test_supervisor_rebuilds_slates_on_schedule_and_retries_failure(tmp_path):
    ck = Clock()
    marker = tmp_path / "runs.txt"
    cmd = [sys.executable, "-c",
           "open(%r, 'a').write('x')" % str(marker)]
    sup = _sup(tmp_path, {}, slate_cmd=cmd, ck=ck, L5_REC_SLATE_S=1800)
    try:
        sup.tick()                       # built at start-up
        sup.slate_proc.wait(10)
        ck.t += 60
        sup.tick()
        assert sup.slate_runs == 1 and sup.slate_proc is None
        ck.t += 1000
        sup.tick()
        assert sup.slate_proc is None    # not due yet
        ck.t += 800
        sup.tick()                       # due: 1860 s after the first
        sup.slate_proc.wait(10)
        sup.tick()
        assert sup.slate_runs == 2 and marker.read_text() == "xx"
        # a failing build is retried after 5 min, not after 30
        sup.slate_cmd = [sys.executable, "-c", "raise SystemExit(1)"]
        ck.t += 1800
        sup.tick()
        sup.slate_proc.wait(10)
        sup.tick()
        assert sup.slate_fail == 1
        assert sup.slate_next - ck.t == pytest.approx(300)
    finally:
        sup.stop()


def test_children_never_receive_the_download_token(tmp_path):
    sup = _sup(tmp_path, {}, L5_REC_TOKEN="t" * 32)
    assert "L5_REC_TOKEN" not in sup.env
    assert sup.env["L5_REC_DIR"] == str(tmp_path)


# ------------------------------------------------------- health / http
def _http(port, path, token=None):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path))
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.build_opener(
                urllib.request.ProxyHandler({})).open(req, timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_health_and_token_guarded_downloads(tmp_path):
    now = time.time()
    _mk(tmp_path, "sports/cross_venue_20261129_1300.jsonl.gz", 321, 42, now)
    _mk(tmp_path, "_state/pacer.json", 2, 1, now)
    (tmp_path / "_state" / "pacer.json").write_text(
        json.dumps({"n": 77, "n429": 2, "backoff": 10.0}))
    (tmp_path / "secret.txt").write_text("outside")
    sup = _sup(tmp_path, {"sports": [sys.executable, "-c",
                                     "import time; time.sleep(30)"]})
    tok = "k" * 40
    off = RM.serve(sup, 0, "")
    on = RM.serve(sup, 0, tok)
    try:
        sup.tick()
        code, body = _http(off.server_address[1], "/healthz")
        h = json.loads(body)
        assert code == 200 and h["ok"] is True
        r = h["recorders"]["sports"]
        assert r["alive"] and r["files"] == 1 and r["bytes"] == 321
        assert 40 <= r["last_write_age_s"] <= 60 and r["restarts"] == 0
        assert h["requests"]["total"] == 77 and h["requests"]["n429"] == 2
        assert h["requests"]["rps_cap"] == 3.0
        # downloads are OFF without a token
        assert _http(off.server_address[1], "/files")[0] == 404
        assert _http(off.server_address[1],
                     "/files/sports/cross_venue_20261129_1300.jsonl.gz")[0] \
            == 404
        # ON: token required, constant-time compared
        port = on.server_address[1]
        assert _http(port, "/files")[0] == 401
        assert _http(port, "/files", "wrong")[0] == 401
        assert _http(port, "/files?token=" + tok)[0] == 200
        code, body = _http(port, "/files", tok)
        files = json.loads(body)["files"]
        assert [f["path"] for f in files] == [
            "sports/cross_venue_20261129_1300.jsonl.gz"]   # recordings only
        assert _http(port, "/files/secret.txt", tok)[0] == 404
        code, body = _http(
            port, "/files/sports/cross_venue_20261129_1300.jsonl.gz", tok)
        assert code == 200 and body == b"x" * 321
        # no traversal, no internal state
        assert _http(port, "/files/../../etc/passwd", tok)[0] == 404
        assert _http(port, "/files/%2e%2e/%2e%2e/etc/passwd", tok)[0] == 404
        assert _http(port, "/files/_state/pacer.json", tok)[0] == 404
        assert _http(port, "/healthz")[0] == 200       # health needs no token
        # read-only: nothing but GET/HEAD exists
        req = urllib.request.Request(
            "http://127.0.0.1:%d/files/x" % port, data=b"1", method="POST",
            headers={"Authorization": "Bearer " + tok})
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.build_opener(
                urllib.request.ProxyHandler({})).open(req, timeout=10)
        assert e.value.code == 501
    finally:
        sup.stop()
        off.shutdown()
        on.shutdown()


def test_health_goes_unhealthy_when_supervision_stops(tmp_path):
    ck = Clock()
    sup = _sup(tmp_path, {}, ck=ck)
    sup.tick()
    assert sup.health()["ok"] is True
    ck.t += 31
    assert sup.health()["ok"] is False


# -------------------------------------------------------------- slates
def _ev(slug, start, markets, n=1):
    return {"slug": slug, "startTime": start,
            "markets": [{"slug": m} for m in markets],
            "marketCounts": {"numMarkets": n}}


def test_slate_fold_and_atomic_write(tmp_path):
    now = rec_slates.ts("2026-11-29T12:00:00Z")
    page = [
        _ev("nba-bos-sa-2026-11-29", "2026-11-29T21:00:00Z",
            ["aec-nba-bos-sa-2026-11-29", "asc-nba-bos-sa-x"], 642),
        _ev("ahl-a-b-2026-11-29", "2026-11-29T20:00:00Z",
            ["aec-ahl-a-b-2026-11-29"], 1),
        _ev("nba-champ-2027-06-18-w", "2026-11-29T20:00:00Z",
            ["tec-nba-champ-2027-06-18-w-sas"], 30),        # futures
        _ev("epl-ars-che-2026-11-29", "2026-11-29T16:30:00Z",
            ["atc-epl-ars-che-2026-11-29-ars",
             "atc-epl-ars-che-2026-11-29-draw",
             "atc-epl-ars-che-2026-11-29-che"], 3),
        _ev("nfl-a-b-2026-12-06", "2026-12-06T18:00:00Z",
            ["aec-nfl-a-b-2026-12-06"], 300),               # too far ahead
        _ev("cbb-old-game-2026-11-28", "2026-11-28T18:00:00Z",
            ["aec-cbb-old-game-2026-11-28"], 9),            # long finished
        {"slug": "no-start"},
    ]
    calls = []

    def get(url, timeout=30):
        calls.append(url)
        return {"events": page if "offset=0&" in url else []}
    out, meta = rec_slates.build(get=get, now=now)
    assert calls[0].startswith(
        "https://gateway.polymarket.us/v1/events?limit=100&offset=0&active=")
    assert out["sports"] == {
        "nba-bos-sa-2026-11-29": "2026-11-29T21:00:00Z",
        "ahl-a-b-2026-11-29": "2026-11-29T20:00:00Z"}
    assert sorted(out["soccer"]) == [
        "epl-ars-che-2026-11-29-ars", "epl-ars-che-2026-11-29-che",
        "epl-ars-che-2026-11-29-draw"]
    # mkts keeps the fields mkt_driver read from the full listing
    assert list(out["mkts"].values()) == [
        {"slug": "nba-bos-sa-2026-11-29", "startTime": "2026-11-29T21:00:00Z",
         "marketCounts": {"numMarkets": 642}},
        {"slug": "nba-champ-2027-06-18-w",
         "startTime": "2026-11-29T20:00:00Z",
         "marketCounts": {"numMarkets": 30}}]
    m = rec_slates.write(out, meta, str(tmp_path))
    assert (m["sports"], m["soccer"], m["mkts"], m["pages"]) == (2, 3, 2, 1)
    assert json.load(open(tmp_path / "slate_sports.json")) == [
        ["ahl-a-b-2026-11-29", "2026-11-29T20:00:00Z"],
        ["nba-bos-sa-2026-11-29", "2026-11-29T21:00:00Z"]]
    # the recorders' window pick reads that file format
    assert rec_pairs.pick(json.load(open(tmp_path / "slate_sports.json")),
                          rec_slates.ts("2026-11-29T17:30:00Z"), 3.5, 4.0) \
        == ["ahl-a-b-2026-11-29", "nba-bos-sa-2026-11-29"]
    live = rec_mkts.live_games(json.load(open(tmp_path / "slate_mkts.json")),
                               rec_slates.ts("2026-11-29T20:30:00Z"))
    assert [s for _t, s in live] == ["nba-champ-2027-06-18-w",
                                     "nba-bos-sa-2026-11-29"]


def test_slate_build_failure_keeps_previous_slates(tmp_path, monkeypatch):
    monkeypatch.setattr(rec_slates.time, "sleep", lambda s: None)
    (tmp_path / "slate_sports.json").write_text('[["keep", "x"]]')

    def boom(url, timeout=30):
        raise OSError("down")
    with pytest.raises(OSError):
        rec_slates.write(*rec_slates.build(get=boom), str(tmp_path))
    with pytest.raises(RuntimeError):      # an empty listing is a failure
        rec_slates.build(get=lambda u, timeout=30: {"events": []})
    assert json.load(open(tmp_path / "slate_sports.json")) == [["keep", "x"]]


# -------------------------------------------------------- row formats
US_BOOK = {"marketData": {
    "bids": [{"px": {"value": "0.41"}, "qty": "10"},
             {"px": {"value": "0.42"}, "qty": "5"}],
    "offers": [{"px": {"value": "0.45"}, "qty": "7"},
               {"px": {"value": "0.44"}, "qty": "3"}],
    "state": "MARKET_STATE_OPEN", "stats": {"sharesTraded": "12.0000"}}}
INTL_BOOK = {"bids": [{"price": "0.40", "size": "100"},
                      {"price": "0.43", "size": "50"}],
             "asks": [{"price": "0.46", "size": "70"},
                      {"price": "0.44", "size": "30"}]}


def _fake_get(urls):
    def get(url, timeout=10):
        urls.append(url)
        if "clob.polymarket.com" in url:
            return INTL_BOOK
        if url.endswith("/book"):
            return US_BOOK
        raise OSError("unexpected " + url)
    return get


def test_pair_rows_are_the_legacy_sampler_format_and_load(tmp_path):
    urls = []
    g = {"slug": "nba-bos-sa-2026-11-29", "tok": "123"}
    row = rec_pairs.sample(g, "aec-", get=_fake_get(urls))
    assert urls == [
        "https://clob.polymarket.com/book?token_id=123",
        "https://gateway.polymarket.us/v1/markets/"
        "aec-nba-bos-sa-2026-11-29/book"]
    # exactly the keys (and order) cross_venue_sampler.py wrote
    assert list(row) == ["slug", "ti", "ib", "ia", "ibq", "iaq", "tu", "ub",
                         "ua", "us", "ubq", "uaq", "ub3", "ua3", "ush"]
    assert (row["ib"], row["ia"], row["ibq"], row["iaq"]) == \
        (0.43, 0.44, 50.0, 30.0)
    assert (row["ub"], row["ua"], row["ubq"], row["uaq"]) == \
        (0.42, 0.44, 5.0, 3.0)
    assert row["ub3"] == [(0.42, 5.0), (0.41, 10.0)]
    assert row["us"] == "MARKET_STATE_OPEN" and row["ush"] == "12.0000"
    row2 = rec_pairs.sample(g, "atc-", get=_fake_get(urls))
    assert "/markets/atc-nba-bos-sa-2026-11-29/book" in urls[-1]
    # failures keep the legacy "ie"/"ue" markers

    def down(url, timeout=10):
        raise TimeoutError()
    assert rec_pairs.sample(g, "aec-", get=down) == {
        "slug": g["slug"], "ie": "TimeoutError", "ue": "TimeoutError"}
    # and the production replay loader reads a rotated gzip file as is
    w = C.RotatingWriter(str(tmp_path), "cross_venue")
    w.set_header({"games": [g]})
    w.write(row)
    w.write(row2)
    w.close()
    from src import pmus_directional_backtest as B
    fr = B.load_cross_venue([str(tmp_path / n) for n in os.listdir(tmp_path)])
    f = fr["aec-nba-bos-sa-2026-11-29"]
    assert len(f) == 2 and str(f[0]["yes_bid"]) == "0.42"
    assert str(f[0]["ib"]) == "0.43" and f[0]["vol"] == 12.0
    assert f[0]["bl"] == [[0.42, 5.0], [0.41, 10.0]]


def test_dead_us_books_give_their_slot_up():
    seen = {"live": [10, 7], "dead": [10, 0], "new": [2, 0]}
    assert rec_pairs.dead_books(seen, 1000.0) == {"dead": 4600.0}


def test_mkt_rows_are_the_legacy_sampler_format():
    urls = []
    g = {"us": "asc-nba-x", "tok": "9", "kind": "spread", "period": "fg"}
    row = rec_mkts.sample(g, get=_fake_get(urls))
    assert urls[1] == "https://gateway.polymarket.us/v1/markets/asc-nba-x/book"
    assert list(row) == ["slug", "kind", "period", "ti", "ib", "ia", "ibq",
                         "iaq", "ib3", "ia3", "tu", "ub", "ua", "us", "ubq",
                         "uaq", "ub3", "ua3", "ush"]
    assert row["ia3"] == [(0.44, 30.0), (0.46, 70.0)]


def test_mkt_resolution_uses_the_strict_resolver_on_recorded_fixture():
    MT = rec_mkts.market_types()
    assert MT.__file__ == str(ROOT / "src" / "pmus_market_types.py")
    # refusal / fetch failure never produces a pair
    pairs, stats = rec_mkts.resolve_pairs(
        MT, [(0.0, "nba-a-b-2026-11-29")], 16,
        get=lambda u: (_ for _ in ()).throw(OSError("x")))
    assert pairs == [] and stats == {"nba-a-b-2026-11-29": "fetch:OSError"}
    us = {"event": {"markets": [
        {"slug": "aec-nba-a-b-2026-11-29", "active": True,
         "sportsMarketType": "basketball_team_full_game_winner"},
        {"slug": "closed", "active": True, "closed": True}]}}
    pairs, stats = rec_mkts.resolve_pairs(
        MT, [(0.0, "nba-a-b-2026-11-29")], 16,
        get=lambda u: us if "polymarket.us" in u else [])
    assert pairs == []


def test_crypto_rows_and_slugs(monkeypatch):
    import datetime as dt
    S = rec_crypto.slugs(dt.datetime(2026, 11, 29, 13, 7,
                                     tzinfo=dt.timezone.utc))
    assert S["btc"]["h_cur"] == "cpc-btc-updown-1h-2026-11-29-1300z"
    assert S["btc"]["h_prev"] == "cpc-btc-updown-1h-2026-11-29-1200z"
    assert S["xrp"]["d_cur"] == "cpcxrp-xrp-updown-1d-2026-11-28-2200z"
    assert S["eth"]["d_next"] == "cpceth-eth-updown-1d-2026-11-29-2200z"
    seen = []

    def get(path, timeout=20):
        seen.append(path)
        if path.endswith("/book"):
            return dict(US_BOOK, marketData=dict(
                US_BOOK["marketData"], transactTime="T", marketSlug="s",
                other=1))
        if "query=" in path:
            return {"programs": [{"marketSlug": "s", "instrumentState": "I",
                                  "eventStartTime": "E", "timePeriods": [1]}]}
        if "asset-prices" in path:
            return {"series": [{"asset": {"symbol": "BTC"}, "candles": [
                {"timestamp": 5, "close": "1", "tickCount": 2},
                {"timestamp": 50, "close": "2"}]}]}
        raise OSError("boom")
    monkeypatch.setattr(rec_crypto, "get", get)
    b = rec_crypto.book("s")
    assert list(b) == ["t", "t1", "slug", "bids", "offers", "state", "tt",
                       "stats", "extra"]
    assert b["bids"] == [[0.41, 10.0], [0.42, 5.0]] and b["extra"] == {
        "other": 1}
    q = rec_crypto.qinc_row("updown-1h")
    assert q["rows"] == [["s", "I", "E", [1]]] and q["q"] == "updown-1h"
    rows, last = rec_crypto.index_rows(10)
    assert rows[0]["a"] == "BTC" and rows[0]["c"] == [[50, "2", None]]
    assert last == 48
    assert set(rec_crypto.mkt("s")) == {"t", "slug", "err"}
    assert set(rec_crypto.inc("single", ["s"])) == {"t", "kind", "q", "err"}
    assert all(p.startswith("/v1/") for p in seen)


def test_unpack_restores_the_legacy_layouts(tmp_path):
    src, dst = tmp_path / "data", tmp_path / "legacy"
    ck = Clock()
    for rec, prefix in (("sports", "cross_venue"), ("mkts", "mkts"),
                        ("crypto", "books"), ("crypto", "qinc")):
        w = C.RotatingWriter(str(src / rec), prefix, clock=ck)
        w.write({"k": prefix, "n": 1})
        ck.t += 3600
        w.write({"k": prefix, "n": 2})
        w.close()
    counts = rec_fetch.unpack(str(src), str(dst))
    assert counts == {"sports": 2, "mkts": 2, "books": 2, "qinc": 2}
    assert len(list((dst / "rec").glob("cross_venue_*.jsonl"))) == 2
    assert len(list((dst / "rec_mkts").glob("mkts_*.jsonl"))) == 2
    assert [json.loads(x)["n"] for x in open(dst / "crw3" / "books.jsonl")] \
        == [1, 2]
    assert (dst / "crw3" / "index_1s.jsonl").read_text() == ""


# ------------------------------------------------------------ keyless
STDLIB_OK = {
    "ast", "concurrent", "datetime", "fcntl", "gzip", "hmac", "http", "json",
    "math", "os", "re", "signal", "subprocess", "sys", "threading", "time",
    "typing", "unicodedata", "urllib", "zlib", "decimal", "__future__"}
LOCAL = {"rec_common", "rec_pairs", "pmus_market_types"}
SHIPPED = sorted(PKG.glob("*.py")) + [ROOT / "src" / "pmus_market_types.py"]


def _imports(path):
    out = set()
    for n in ast.walk(ast.parse(path.read_text())):
        if isinstance(n, ast.Import):
            out |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            assert n.level == 0, "%s: relative import" % path
            out.add((n.module or "").split(".")[0])
    return out


def test_recorder_is_keyless_and_imports_nothing_that_can_trade():
    assert len(SHIPPED) == 8
    for p in SHIPPED:
        extra = _imports(p) - STDLIB_OK - LOCAL
        assert not extra, "%s imports %s" % (p.name, sorted(extra))
        src = p.read_text()
        low = src.lower()
        for bad in ("private_key", "api_key", "apikey", "secret_key",
                    "x-pm-access", "signature", "ed25519", "cryptography",
                    "place_order", "create_order", "/v1/orders", "method=\"post",
                    "requests.post", "websocket"):
            assert bad not in low, "%s mentions %r" % (p.name, bad)
    # the only env names read are L5_REC_*, PORT and MKT_SRC_ROOT
    import re
    names = set()
    for p in sorted(PKG.glob("*.py")):
        s = p.read_text()
        names |= set(re.findall(r'environ(?:\.get)?[\[(]\s*"([A-Z0-9_]+)"', s))
        names |= set(re.findall(r'env_f\(\s*"([A-Z0-9_]+)"', s))
    assert names and all(
        n.startswith("L5_REC_") or n in ("PORT", "MKT_SRC_ROOT")
        for n in names), names
    # every outbound URL is one of three public read hosts
    hosts = set()
    for p in sorted(PKG.glob("*.py")):
        hosts |= set(re.findall(r'https://([a-z0-9.-]+\.[a-z]+)', p.read_text()))
    assert hosts <= {"gateway.polymarket.us", "gamma-api.polymarket.com",
                     "clob.polymarket.com", "railway.com"}, hosts


def test_image_ships_only_the_recorder_modules():
    df = (PKG / "Dockerfile").read_text()
    copied = set()
    for line in df.replace("\\\n", " ").splitlines():
        if line.startswith("COPY "):
            copied |= set(line.split()[1:-1])
    assert copied == {"deploy/l5_recorder/" + p.name
                      for p in PKG.glob("*.py")} | {"src/pmus_market_types.py"}
    assert "requirements" not in df and "pip install" not in df
    assert "TOKEN" not in df and "_KEY" not in df and "SECRET" not in df
    rj = json.load(open(PKG / "railway.json"))
    assert rj["build"]["dockerfilePath"] == "deploy/l5_recorder/Dockerfile"
    assert rj["build"]["watchPatterns"] == [
        "deploy/l5_recorder/**", "src/pmus_market_types.py"]
    assert rj["deploy"]["restartPolicyType"] == "ALWAYS"
    assert rj["deploy"]["healthcheckPath"] == "/healthz"
