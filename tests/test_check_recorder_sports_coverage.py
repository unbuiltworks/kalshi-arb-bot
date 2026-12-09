"""Synthetic-log tests for tools/check_recorder_sports_coverage.py."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "chk_sports", ROOT / "tools" / "check_recorder_sports_coverage.py")
C = importlib.util.module_from_spec(spec)
spec.loader.exec_module(C)

BTC5 = "cpc-btc-updown-5m-2026-12-09-0300z"
BTC15 = "cpc-btc-updown-15m-2026-12-09-0300z"
NBA = "aec-nba-lac-dal-2026-12-09"
NHL = "aec-nhl-tor-mtl-2026-12-09"


def _doc(tag, markets, cap=80):
    kind = {"PMUS_BOOK_ROWS": "authenticated_book_rows",
            "PMUS_LADDER_ROWS": "authenticated_ladder_rows",
            "PMUS_TRADE_ROWS": "authenticated_trade_rows"}[tag]
    return tag + " " + json.dumps({"t": "x", "kind": kind,
                                   "cap_per_market": cap,
                                   "markets": markets},
                                  separators=(",", ":"))


def _dump(tmp, name, slugs, t0=1000.0, secs=600, step=1.0, skip=None,
          extra=()):
    ent = []
    t = t0
    while t < t0 + secs:
        rows = {s: [{"t": t + k * step / 5} for k in range(5)]
                for s in slugs if not (skip and skip[0] == s
                                       and skip[1] <= t < skip[2])}
        for tag in ("PMUS_BOOK_ROWS", "PMUS_LADDER_ROWS"):
            ent.append({"timestamp": str(t), "message": _doc(tag, rows)})
        t += 5 * step
    for m in extra:
        ent.append({"timestamp": "z", "message": m})
    p = tmp / name
    p.write_text(json.dumps({"deploy": ent}))
    return str(p)


def test_pass_with_btc_and_sports(tmp_path, capsys):
    b = _dump(tmp_path, "b.json", [BTC5, BTC15])
    a = _dump(tmp_path, "a.json", [BTC5, BTC15, NBA, NHL])
    rc = C.main(["--before", b, "--after", a, "--expect-ladder"])
    rep = json.loads(capsys.readouterr().out)
    assert rc == 0, rep["fails"]
    assert rep["after"]["tapes"]["book"]["sports_markets"] == 2
    assert rep["btc_ladder_rows_per_min"]["ratio"] == 1.0


def test_fail_when_btc_disappears(tmp_path, capsys):
    a = _dump(tmp_path, "a.json", [BTC15, NBA])
    assert C.main([a]) == 2
    assert any("btc_missing" in f for f in
               json.loads(capsys.readouterr().out)["fails"])


def test_fail_on_unexplained_sports_gap(tmp_path, capsys):
    a = _dump(tmp_path, "a.json", [BTC5, BTC15, NBA],
              skip=(NBA, 1100.0, 1300.0))
    assert C.main([a]) == 2
    assert any("sports_gap" in f for f in
               json.loads(capsys.readouterr().out)["fails"])


def test_gap_overlapping_ws_gap_record_is_reported_not_failed(tmp_path,
                                                              capsys):
    from datetime import datetime, timezone
    iso = lambda x: datetime.fromtimestamp(x, timezone.utc).isoformat()  # noqa
    g = "PMUS_WS_GAP " + json.dumps({"kind": "gap", "start": iso(1100.0),
                                     "end": iso(1300.0), "seconds": 200.0,
                                     "markets": [NBA]})
    a = _dump(tmp_path, "a.json", [BTC5, BTC15, NBA],
              skip=(NBA, 1100.0, 1300.0), extra=[g])
    rc = C.main([a])
    rep = json.loads(capsys.readouterr().out)
    assert rc == 0, rep["fails"]
    assert rep["after"]["ws_gaps"]["sports_markets_in_gaps"] == [NBA]


def test_fail_on_truncated_line_and_over_max(tmp_path, capsys):
    a = _dump(tmp_path, "a.json", [BTC5, BTC15, NBA, NHL],
              extra=['PMUS_BOOK_ROWS {"t":"x","markets":{"aec-nba-'])
    assert C.main([a, "--max-sports", "1"]) == 2
    fails = json.loads(capsys.readouterr().out)["fails"]
    assert any("unparseable" in f for f in fails)
    assert any("sports_over_max" in f for f in fails)


def test_no_data(tmp_path, capsys):
    p = tmp_path / "e.json"
    p.write_text(json.dumps({"deploy": []}))
    assert C.main([str(p)]) == 3
