"""Persisted BTC5m readiness ledger: restart honesty."""
import json

from src import l5_btc5m_lifecycle as LC

W = LC.WINDOW_S
T0 = 1_800_000_000 - (1_800_000_000 % W)
SER = "btc5m-"


def slug(ws):
    return "%s%d" % (SER, ws)


def run(led, ws_from, n, good=True):
    """Fully observe n windows from ws_from, closing each."""
    for i in range(n):
        ws = ws_from + i * W
        for t in range(ws, ws + W, 10):
            led.observe(slug(ws), ws, t, {"ok": good, "integrity_ok": True})
        led.close_due(ws + W)
    return ws_from + n * W


def fresh(path, now):
    led = LC.ReadinessLedger()
    info = led.attach(str(path), SER, now, slug)
    return led, info


def seeded(tmp_path, n=6):
    p = tmp_path / LC.LEDGER_FILE_NAME
    led, _ = fresh(p, T0)                  # boot exactly at an open
    end = run(led, T0, n)
    assert led.contiguous_passing() == n
    return p, end


def test_quick_restart_between_windows_keeps_passes(tmp_path):
    p, end = seeded(tmp_path)
    led, info = fresh(p, end)              # up and subscribed before open
    assert info["loaded"] == 6 and led.contiguous_passing() == 6
    run(led, end, 1)
    assert led.contiguous_passing() == 7 and led.consecutive_passing() == 7


def test_no_grace_exception_any_late_boot_is_partial(tmp_path):
    for late in (1, 3, 14):
        p, end = seeded(tmp_path / str(late) if
                        (tmp_path / str(late)).mkdir() is None else None)
        led, _ = fresh(p, end + late)
        run(led, end, 1)
        assert led.closed[-1]["fail_reason"] == "RESTARTED_MID_WINDOW"
        assert led.contiguous_passing() == 0


def test_rule_version_mismatch_is_empty_release_is_stamped(tmp_path):
    p, end = seeded(tmp_path)
    doc = json.loads(p.read_text())
    assert doc["rule_version"] == LC.READINESS_RULE_VERSION
    assert "release" in doc
    doc["rule_version"] = "0000000000000000"
    p.write_text(json.dumps(doc))
    assert fresh(p, end)[0].closed == []
    doc.pop("rule_version")
    p.write_text(json.dumps(doc))
    assert fresh(p, end)[0].closed == []


def test_other_release_same_rule_keeps_rows(tmp_path):
    p, end = seeded(tmp_path)
    doc = json.loads(p.read_text())
    doc["release"] = "some-other-sha"
    p.write_text(json.dumps(doc))
    assert fresh(p, end)[0].contiguous_passing() == 6


def test_reloaded_passes_never_authorize_without_a_fresh_current_book(
        tmp_path):
    import datetime as dt
    UTC = dt.timezone.utc
    start = dt.datetime.fromtimestamp(T0 + 6 * W, UTC)
    parsed = LC.parse_doc(json.dumps({
        "campaign_id": "c1", "start_utc": LC._iso(start),
        "end_utc": LC._iso(start + dt.timedelta(minutes=60)),
        "required_passing_windows": 6, "allow_late_start": False}))
    checks = {k: {"ok": True} for k in
              ("watchdog", "registry", "risk", "loss_halt", "exception")}
    ws = start.timestamp()

    def dec(led, t):
        return LC.decide(parsed=parsed, market=slug(ws), window_start=start,
                         now=dt.datetime.fromtimestamp(t, UTC),
                         listed=[slug(ws)], ledger=led, marker={},
                         checks=checks)
    p, end = seeded(tmp_path)
    assert end == ws
    led, _ = fresh(p, ws)
    assert led.contiguous_passing() == 6
    v = dec(led, ws + 2)                    # absent current book
    assert not v["run"] and "NO_CURRENT_SAMPLE" in json.dumps(v)
    led.observe(slug(ws), ws, ws + 1, {"ok": True, "integrity_ok": True})
    v = dec(led, ws + 1 + LC.CURRENT_SAMPLE_MAX_AGE_S + 1)   # stale
    assert not v["run"]
    led2, _ = fresh(p, ws)
    led2.observe(slug(ws), ws, ws + 1,
                 {"ok": False, "integrity_ok": False, "reason": "STALE"})
    assert not dec(led2, ws + 2)["run"]     # current integrity failure
    led3, _ = fresh(p, ws)
    led3.observe(slug(ws), ws, ws + 1, {"ok": True, "integrity_ok": True})
    bad = dict(checks, risk={"ok": False})
    v = LC.decide(parsed=parsed, market=slug(ws), window_start=start,
                  now=dt.datetime.fromtimestamp(ws + 2, UTC),
                  listed=[slug(ws)], ledger=led3, marker={}, checks=bad)
    assert not v["run"]                     # authorization gates still rule
    assert dec(led3, ws + 2)["run"]         # control: fresh book + gates


def test_restart_mid_window_fails_that_window(tmp_path):
    p, end = seeded(tmp_path)
    led, _ = fresh(p, end + 120)
    assert led.contiguous_passing() == 6   # closed history still intact
    for t in range(end + 120, end + W, 10):
        led.observe(slug(end), end, t, {"ok": True, "integrity_ok": True})
    rows = led.close_due(end + W)
    assert rows[0]["fail_reason"] == "RESTARTED_MID_WINDOW"
    assert led.contiguous_passing() == 0 and led.consecutive_passing() == 0
    # a second restart cannot erase the failed row
    led2, _ = fresh(p, end + W + 1)
    assert led2.closed[-1]["fail_reason"] == "RESTARTED_MID_WINDOW"
    assert led2.contiguous_passing() == 0


def test_downtime_gap_breaks_run(tmp_path):
    p, end = seeded(tmp_path)
    led, _ = fresh(p, end + 2 * W + 1)     # two windows missed
    assert [r["fail_reason"] for r in led.closed[-2:]] == \
        ["UNOBSERVED_DOWNTIME"] * 2
    assert led.contiguous_passing() == 0 and led.consecutive_passing() == 0
    run(led, end + 2 * W, 1)               # booted late: partial window
    assert led.contiguous_passing() == 0
    run(led, end + 3 * W, 1)               # first fully observed window
    assert led.contiguous_passing() == 1


def test_gap_in_file_breaks_contiguity(tmp_path):
    p, end = seeded(tmp_path)
    doc = json.loads(p.read_text())
    del doc["rows"][3]
    p.write_text(json.dumps(doc))
    led, _ = fresh(p, end)
    assert led.contiguous_passing() == 2


def test_corrupt_file_is_empty(tmp_path):
    p, end = seeded(tmp_path)
    p.write_text("{not json")
    led, info = fresh(p, end)
    assert info["loaded"] == 0 and led.closed == []
    assert led.contiguous_passing() == 0


def test_malformed_rows(tmp_path):
    p, end = seeded(tmp_path)
    doc = json.loads(p.read_text())
    doc["rows"][2]["checks"] = "lots"      # bad value: row dropped
    p.write_text(json.dumps(doc))
    assert fresh(p, end)[0].contiguous_passing() == 3
    p, end = seeded(tmp_path / "z" if (tmp_path / "z").mkdir() else
                    tmp_path / "z")
    doc = json.loads(p.read_text())
    del doc["rows"][0]["tradable"]         # structurally broken: all out
    p.write_text(json.dumps(doc))
    assert fresh(p, end)[0].closed == []


def test_stored_passed_flag_not_trusted(tmp_path):
    p, end = seeded(tmp_path)
    doc = json.loads(p.read_text())
    for r in doc["rows"]:
        r.update(tradable=0, one_sided=0, integrity_failures=r["checks"])
    p.write_text(json.dumps(doc))
    assert fresh(p, end)[0].contiguous_passing() == 0


def test_future_and_stale_rows_ignored(tmp_path):
    p, end = seeded(tmp_path)
    # boot "earlier" than the newest rows: those are in the future
    led, _ = fresh(p, T0 + 3 * W + 1)
    assert [r["window_start"] for r in led.closed] == \
        [T0, T0 + W, T0 + 2 * W]
    # rows older than LEDGER_KEEP windows are dropped (gap rows fill in)
    p2, end2 = seeded(tmp_path / "x" if (tmp_path / "x").mkdir() else
                      tmp_path / "x")
    led, info = fresh(p2, end2 + LC.LEDGER_KEEP * W + 1)
    assert info["loaded"] == 0 and led.contiguous_passing() == 0


def test_series_or_schema_mismatch_is_empty(tmp_path):
    p, end = seeded(tmp_path)
    led = LC.ReadinessLedger()
    led.attach(str(p), "ethx-", end, slug)
    assert led.closed == []
    p2, end = seeded(tmp_path / "y" if (tmp_path / "y").mkdir() else
                     tmp_path / "y")
    doc = json.loads(p2.read_text())
    doc["schema"] = 99
    p2.write_text(json.dumps(doc))
    assert fresh(p2, end + 1)[0].closed == []


def test_unwritable_path_does_not_raise(tmp_path):
    led, _ = fresh(tmp_path / "missing" / "f.json", T0)
    run(led, T0, 1)
    assert led.persist_error and led.contiguous_passing() == 1
