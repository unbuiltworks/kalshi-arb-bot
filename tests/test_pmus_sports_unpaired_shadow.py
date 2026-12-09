"""PMUS_SPORTS_UNPAIRED_CAPS_SHADOW: logging only, orders byte-identical."""
import json
from decimal import Decimal as D

import pytest

from src import pmus_sports_two_sided as M
from src import pmus_sports_unpaired_shadow as S
from tests.test_pmus_sports_two_sided import FakeVenue


class RecVenue(FakeVenue):
    def place(self, slug, side, px, qty, stage, post_only=True):
        self.calls = getattr(self, "calls", []) + [
            repr((slug, side, px, qty, stage, post_only))]
        return super().place(slug, side, px, qty, stage, post_only)


def _strip_clock(x):
    """Wall-clock stamps differ between any two runs; everything else must
    match byte for byte."""
    if isinstance(x, dict):
        return {k: _strip_clock(v) for k, v in x.items()
                if not (k.endswith("_at") or k.endswith("_since")
                        or k in ("t", "ts"))}
    if isinstance(x, list):
        return [_strip_clock(v) for v in x]
    return x


def _run(tmp_path, monkeypatch, on, name, slug="aec-x"):
    if on:
        monkeypatch.setenv(S.FLAG, "1")
    else:
        monkeypatch.delenv(S.FLAG, raising=False)
    v = RecVenue()
    v.acct["positions"] = {"aec-owner": D("5")}
    e = M.Engine(v, M.Book(tmp_path / name))
    e.select(v.account())
    e.b.m("aec-x")["pos"] = {"YES": "4", "NO": "0"}
    e.b.m("aec-x")["cost"] = {"YES": "1.8", "NO": "0"}
    e.step_market("aec-x")
    e.place("aec-x", "YES", D("0.45"), D("1"), "two_sided_extend")
    e.place("aec-x", "NO", D("0.50"), D("1"), "two_sided_complete")
    orders = json.dumps(v.orders, default=str, sort_keys=True)
    book = json.dumps(_strip_clock(e.b.d.get("markets")), default=str, sort_keys=True)
    return getattr(v, "calls", []), orders, book


def test_orders_byte_identical_on_vs_off(tmp_path, monkeypatch, capsys):
    off = _run(tmp_path, monkeypatch, False, "a.json")
    out_off = capsys.readouterr().out
    on = _run(tmp_path, monkeypatch, True, "b.json")
    out_on = capsys.readouterr().out
    assert off == on and off[0]                    # same venue calls + book
    assert "unpaired_caps_shadow" not in out_off
    lines = [json.loads(l.split(" ", 1)[1]) for l in out_on.splitlines()
             if '"kind":"unpaired_caps_shadow"' in l]
    assert lines and all(x["label"].startswith("SHADOW") for x in lines)
    assert {x["verdict"] for x in lines} <= {"ALLOW", "SHRINK", "BLOCK"}


def test_hook_failure_never_blocks_order(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(S, "record", boom)
    calls_on = _run(tmp_path, monkeypatch, True, "c.json")
    calls_off = _run(tmp_path, monkeypatch, False, "d.json")
    assert calls_on == calls_off


def test_record_verdicts_and_no_mutation():
    mk = {"pos": {"YES": "5", "NO": "0"}, "cost": {"YES": "2.5", "NO": "0"}}
    snap = json.dumps(mk)
    r = S.record("aec-cfb-a-b-2026-11-21", "YES", D("0.5"), D("2"), "x", mk, {})
    assert r["verdict"] == "BLOCK" and r["category"] == "us_major"
    r = S.record("aec-cfb-a-b-2026-11-21", "NO", D("0.4"), D("2"), "x", mk, {})
    assert r["verdict"] == "ALLOW" and r["why"] == "unpaired:completion"
    r = S.record("aec-atp-a-b-2026-11-21", "YES", D("0.5"), D("3"), "x",
                 {"pos": {"YES": "3"}, "cost": {"YES": "1.5"}}, {})
    assert r["verdict"] == "SHRINK" and D(r["would_allow_qty"]) == 2
    assert json.dumps(mk) == snap
    assert S.record("aec-nba-a", "YES", "0.5", "1", "x", None, {})["verdict"] == "ALLOW"


def test_default_off():
    assert not S.enabled({})
    seen = []
    S.maybe_log(lambda *a, **k: seen.append(a), "aec-x", "YES", "0.5", "1", "s", {}, env={})
    assert seen == []


def test_offline_join(tmp_path):
    import importlib.util, pathlib
    spec = importlib.util.spec_from_file_location("j", pathlib.Path(
        __file__).parents[1] / "analysis/l5/sports_economics/unpaired_shadow_join.py")
    J = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(J)
    mk = {"pos": {"YES": "5"}, "cost": {"YES": "2.5"}}
    recs = [S.record("aec-cfb-a-b", "YES", D("0.5"), D("2"), "x", mk, {}),
            S.record("aec-cfb-a-b", "NO", D("0.4"), D("2"), "x", mk, {}),
            S.record("aec-nba-z", "YES", D("0.5"), D("1"), "x", None, {})]
    log = tmp_path / "l.txt"
    log.write_text("noise\n" + "".join(
        "PMUS_TWO_SIDED " + json.dumps({"kind": "unpaired_caps_shadow", **r}) + "\n"
        for r in recs))
    res = J.join(J.shadow_lines(log), {"aec-cfb-a-b": D(0)})
    assert res["BLOCK"]["suppressed_payoff"] == "-1.0"   # avoided 2 * -0.5
    assert res["ALLOW"]["lines"] == 2 and res["ALLOW"]["unsettled"] == 1
    res = J.join(J.shadow_lines(log), {"aec-cfb-a-b": D(0)}, fills=[])
    assert res["BLOCK"]["not_filled"] == 1
