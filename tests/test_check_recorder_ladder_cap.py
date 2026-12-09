"""Synthetic-log tests for tools/check_recorder_ladder_cap.py."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "check_recorder_ladder_cap", ROOT / "tools" / "check_recorder_ladder_cap.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

SLUG = "cpc-btc-updown-5m-2026-12-09-1200z"


def dump(tmp_path, name, cap, per_emit, n_emit=200, rate=9.0, other=None):
    """Book states arrive at `rate`/s; emissions every 5 s keep the newest
    min(cap, states) rows, as the recorder does (fresh[-cap:])."""
    ev, t0 = [], 1_765_000_000.0
    for i in range(n_emit):
        lo, hi = t0 + 5 * i, t0 + 5 * (i + 1)
        n = per_emit(i)
        states = [lo + (hi - lo) * k / n for k in range(n)]
        rows = [{"t": x, "bid": 0.5, "ask": 0.51} for x in states][-cap:]
        markets = {SLUG: rows}
        if other:
            markets[other] = rows
        doc = {"kind": "authenticated_ladder_rows", "markets": markets,
               "rows": len(rows), "cap_per_market": cap}
        ev.append({"timestamp": f"2026-12-09T12:00:{i % 60:02d}Z",
                   "message": "PMUS_LADDER_ROWS " + json.dumps(doc)})
    ev.append({"timestamp": "x", "message": "PMUS_WS_STATUS {}"})
    p = tmp_path / name
    p.write_text(json.dumps({"deploy": ev}))
    return str(p)


def test_before_matches_old_measurement_shape(tmp_path):
    # 45 states per emission, cap 40: every emission at cap. True loss is
    # 5/45 = 11.1%; the estimator counts the gap endpoint to endpoint and so
    # reads about one row high per capped emission (6/46 = 13.0%), the same
    # bias as the 2026-12-08 baseline it is compared with.
    p = dump(tmp_path, "b.json", 40, lambda i: 45)
    r = mod.measure([p])
    assert r["pairs"] == 199 and r["pairs_at_cap"] == 199
    assert r["at_cap_fraction"] == 1.0
    assert 0.11 < r["rows_lost_fraction_est"] < 0.135
    assert r["cap_per_market_seen"] == {40: 200}


def test_after_passes_under_one_percent(tmp_path, capsys):
    b = dump(tmp_path, "b.json", 40, lambda i: 45)
    a = dump(tmp_path, "a.json", 80, lambda i: 160 if i == 7 else 45)
    code = mod.main([a, "--before", b])
    out = json.loads(capsys.readouterr().out)
    assert code == 0 and out["verdict"] == "PASS"
    assert out["after"]["pairs_at_cap"] == 1
    assert out["after"]["at_cap_fraction"] < 0.01
    assert out["before"]["at_cap_fraction"] == 1.0


def test_fail_when_still_at_cap(tmp_path, capsys):
    a = dump(tmp_path, "a.json", 80, lambda i: 100 if i % 10 == 0 else 45)
    assert mod.main([a]) == 2
    assert json.loads(capsys.readouterr().out)["verdict"] == "FAIL"


def test_only_btc5m_counted_and_duplicates_ignored(tmp_path):
    p = dump(tmp_path, "a.json", 80, lambda i: 45,
             other="aec-nba-lal-bos-2026-12-09")
    r = mod.measure([p, p])          # same dump twice: deduplicated
    assert r["markets"] == 1 and r["pairs"] == 199


def test_unparseable_line_fails_and_no_data(tmp_path, capsys):
    p = tmp_path / "bad.json"
    p.write_text(json.dumps({"deploy": [
        {"timestamp": "t", "message": "PMUS_LADDER_ROWS {\"markets\": {tru"}]}))
    assert mod.main([str(p)]) == 3
    assert json.loads(capsys.readouterr().out)["after"]["unparseable_lines"] == 1
