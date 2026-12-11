"""BTC5m successor-campaign transition package (scripts/l5_btc5m_successor.py).

Offline. The predecessor is built in-test with the existing generator plus
the non-generator lane variables an operator carries forward.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "scripts"))

import l5_btc5m_arming_package as A          # noqa: E402
import l5_btc5m_successor as S               # noqa: E402

UTC = dt.timezone.utc
P_T0 = dt.datetime(2026, 12, 11, 21, 10, tzinfo=UTC)
P_ISS = dt.datetime(2026, 12, 11, 20, 50, tzinfo=UTC)
P_EXP = dt.datetime(2026, 12, 11, 23, 10, tzinfo=UTC)
T0 = dt.datetime(2026, 12, 11, 23, 25, tzinfo=UTC)
ISS = dt.datetime(2026, 12, 11, 22, 55, tzinfo=UTC)
CID = "btc5m-integ24-20261211-2325z"

NON_GEN = {
    "L5_ACCOUNT_MAX_EXPOSURE_USD": "2.00", "L5_BTC5M_ACCUMULATION": "ALL",
    "L5_BTC5M_CAMPAIGN": "ON", "L5_BTC5M_DYN_CLIP_USD": "",
    "L5_BTC5M_DYN_OPEN": "ON",
    "L5_BTC5M_DYN_OPEN_PARAMS": "mult=3,max_px=0.20,min_edge=0.03",
    "L5_BTC5M_DYN_SIZE": "ON", "L5_BTC5M_FALLING_SELECT": "SHADOW",
    "L5_BTC5M_MAKER_EXEC": "FACTORIAL", "L5_BTC5M_SEG_SIZING": "ON",
    "L5_BTC5M_SEG_SIZING_PARAMS": "open=3,ext_pre=1,ext_hedge=5",
    "L5_BTC5M_WINWIN_FCV": "ON", "L5_SUBMIT_PAUSE": "",
}


@pytest.fixture(scope="module")
def prev():
    pkg = A.build(P_T0, "btc5m-integ24-20261211-2110z", "dep-x", P_ISS,
                  n=24, accumulation=True, accumulation_all=True,
                  loss_usd="2.00", window_loss_usd="0.50",
                  exposure_usd="2.00", daily_loss_usd="5.00",
                  unmatched_usd="0.40", orders_per_window="40",
                  max_submissions="960", max_replace="960", stop_k="3",
                  stop_usd="0.15", hybrid="C", dynamic_accum=True,
                  adaptive_completion="ON", ac_budget_usd="0.05",
                  recorder_url="http://rec/freshness", hard_expiry=P_EXP)
    return {**NON_GEN, **pkg}


def run(prev, **kw):
    args = dict(t0=T0, prev_expiry=P_EXP, issued=ISS, campaign_id=CID,
                day_realized_usd="-0.50")
    args.update(kw)
    return S.make(prev, **args)


def test_valid_and_expiry_continuity(prev):
    out = run(prev)
    assert out["validation"]["ok"], out["validation"]
    v = out["successor_lane_variables"]
    exp = "2026-12-12T01:25:00Z"
    assert out["hard_expiry_utc"] == exp
    for k in ("L5_BTC5M_NOT_AFTER", "L5_LIVE_AUTH_NOT_AFTER",
              "L5_BTC5M_HARD_EXPIRY_UTC"):
        assert v[k] == exp
    appr = json.loads(v[S.APPR_KEY])
    assert appr["starts_utc"] == "2026-12-11T23:25:00Z"
    assert appr["hard_expiry_utc"] == exp
    assert A._parse_t(appr["starts_utc"]) > P_EXP
    assert len(appr["window_starts"]) == 24


def test_watchdog_expiry_equals_lane_hard_expiry(prev):
    out = run(prev)
    v = out["successor_lane_variables"]
    assert out["watchdog_delta"] == {
        "L5_WATCHDOG_BTC5M_HARD_EXPIRY_UTC": v["L5_BTC5M_HARD_EXPIRY_UTC"]}
    assert v["L5_BTC5M_HARD_EXPIRY_UTC"] == json.loads(
        v[S.APPR_KEY])["hard_expiry_utc"]


def test_nonces_fresh(prev):
    out = run(prev)
    new = S._nonces(out["successor_lane_variables"])
    old = S._nonces(prev)
    assert len(new) == 3 and not (new & old)
    assert all(n.startswith(CID) for n in new)


def test_nonce_reuse_refused(prev, monkeypatch):
    old = json.loads(prev[S.ENV_KEY])["nonce"]
    real = A.build

    def same_nonce(*a, **k):
        pkg = real(*a, **k)
        e = json.loads(pkg[S.ENV_KEY])
        e["nonce"] = old
        pkg[S.ENV_KEY] = json.dumps(e, separators=(",", ":"))
        return pkg
    monkeypatch.setattr(A, "build", same_nonce)
    with pytest.raises(S.Refusal, match="nonce reused"):
        run(prev)


def test_limit_fields_byte_identical(prev):
    v = run(prev)["successor_lane_variables"]
    for k in prev:
        if k not in S.ALLOWED_TOP:
            assert v[k] == prev[k], k
    for key, allowed in S.ALLOWED_DOC_FIELDS.items():
        o, n = json.loads(prev[key]), json.loads(v[key])
        assert set(o) == set(n)
        for f in o:
            if f not in allowed:
                assert json.dumps(o[f]) == json.dumps(n[f]), (key, f)
    assert set(v) == set(prev)


def test_campaign_loss_started_is_issued(prev):
    out = run(prev)
    halt = json.loads(out["successor_lane_variables"][S.HALT_KEY])
    assert halt["started_utc"] == halt["issued_utc"] == "2026-12-11T22:55:00Z"
    assert halt["campaign_id"] == CID and halt["venue_results"] == {}
    assert out["campaign_loss_started_utc"] == "2026-12-11T22:55:00Z"


def test_arming_delta_separate_and_disarmed_set(prev):
    armed = {**prev, **S.ARMING_DELTA, "L5_BTC5M_LIVE": "ARMED_BY_OWNER"}
    out = run(armed)
    v = out["successor_lane_variables"]
    for k in S.ARMING_DELTA:
        assert k not in v
    assert out["arming_delta"]["L5_BTC5M_LIVE"] == "ARMED_BY_OWNER"
    assert out["arming_delta"]["L5_SHADOW_ONLY"] == "0"
    assert out["arming_delta"]["L5_PERSISTENT_LATCH_RESET"] == ""


def test_diff_only_campaign_fields(prev):
    d = run(prev)["diff_vs_predecessor"]
    assert d["disallowed"] == []
    assert set(d["changed_keys"]) <= S.ALLOWED_TOP


@pytest.mark.parametrize("t0", ["2026-12-11T23:10Z", "2026-12-11T23:05Z"])
def test_refuse_t0_not_after_previous_expiry(prev, t0):
    with pytest.raises(S.Refusal, match="not after the previous expiry"):
        run(prev, t0=A._parse_t(t0))


def test_refuse_no_room_for_deploys(prev):
    with pytest.raises(S.Refusal, match="earliest feasible T0 "
                                        "2026-12-11T23:20:00Z"):
        run(prev, t0=A._parse_t("2026-12-11T23:15Z"))


def test_refuse_issued_after_t0(prev):
    with pytest.raises(S.Refusal, match="after T0"):
        run(prev, issued=A._parse_t("2026-12-11T23:26Z"))
    with pytest.raises(S.Refusal, match="precede"):
        run(prev, issued=T0)


@pytest.mark.parametrize("n", [6, 13, 48])
def test_refuse_bad_window_count(prev, n):
    with pytest.raises(S.Refusal, match="windows"):
        run(prev, windows=n)


def test_refuse_previous_expiry_mismatch(prev):
    with pytest.raises(S.Refusal, match="previous-expiry"):
        run(prev, prev_expiry=A._parse_t("2026-12-11T23:05Z"))


def test_refuse_non_campaign_change_unless_allowed(prev):
    with pytest.raises(S.Refusal, match="L5_LIVE_AUTH_MAX_WINDOWS"):
        run(prev, windows=12)
    out = run(prev, windows=12, allow_change=[
        "L5_LIVE_AUTH_MAX_WINDOWS", S.APPR_KEY + ".max_windows"])
    assert out["diff_vs_predecessor"]["allowed_by_flag"]
    assert out["successor_lane_variables"]["L5_LIVE_AUTH_MAX_WINDOWS"] == "12"


def test_refuse_same_campaign_id(prev):
    with pytest.raises(S.Refusal, match="equals"):
        run(prev, campaign_id="btc5m-integ24-20261211-2110z")


def test_day_realized_required_and_headroom(prev):
    assert not run(prev, day_realized_usd=None)["validation"]["ok"]
    assert not run(prev, day_realized_usd="-1.50")["validation"]["ok"]


def test_crash_restart_deterministic(prev, tmp_path, capsys):
    a, b = run(prev), run(prev)
    assert a == b
    f = tmp_path / "prev.json"
    f.write_text(json.dumps(prev))
    argv = ["--predecessor", str(f), "--previous-expiry", "2026-12-11T23:10Z",
            "--t0", "2026-12-11T23:25Z", "--campaign-id", CID,
            "--issued", "2026-12-11T22:55Z", "--day-realized-usd", "-0.5"]
    assert S.main(argv) == 0
    o1 = capsys.readouterr().out
    assert S.main(argv) == 0
    assert capsys.readouterr().out == o1
    # a different issued time is a different (fresh) package
    c = run(prev, issued=A._parse_t("2026-12-11T22:56Z"))
    assert not (S._nonces(c["successor_lane_variables"])
                & S._nonces(a["successor_lane_variables"]))


def test_checklist_backwards_from_t0(prev):
    out = run(prev, lane_build_s=360, watchdog_build_s=180, stage_s=60)
    st = {s["step"]: s for s in out["checklist"]}
    assert st[4]["latest_utc"] == "2026-12-11T23:19:00Z"
    assert st[2]["latest_utc"] == "2026-12-11T23:16:00Z"
    assert st[1]["latest_utc"] == "2026-12-11T23:15:00Z"
    assert st[2]["earliest_utc"] == "2026-12-11T23:11:00Z"
    assert st[5]["latest_utc"] == "2026-12-11T23:25:00Z"
