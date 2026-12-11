"""L5_BTC5M_ACCUMULATION=ALL / document `accumulation: ALL_WINDOWS`
(owner #251: 24 consecutive windows with dynamic accumulation ON)."""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
from decimal import Decimal as D

import pytest

from src import l5_behaviour_probe as PROBE
from src import l5_btc5m_controller as C
from src import l5_btc5m_dynamic_accum as DA
from tests import fixtures_btc5m_accum_golden_gen as G
from tests.test_l5_btc5m_execution import armed  # noqa: F401  (fixture)

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import l5_btc5m_arming_package as PKG  # noqa: E402

UTC = dt.timezone.utc
SLUGS = ["cpc-btc-updown-5m-2030-01-02-19%02dz" % (5 * i) for i in range(6)]
OK = lambda s: {"ok": True, "market": s}  # noqa: E731


def _env(mode, schedule, slugs=SLUGS, sha=None):
    doc = json.dumps({"accumulation": schedule, "markets": list(slugs)})
    return {PROBE.ACCUMULATION_ENV: mode, PROBE.CAMPAIGN_DOC_ENV: doc,
            PROBE.ACCUMULATION_DOC_SHA256_ENV:
                sha if sha is not None else PROBE.campaign_document_sha256(doc)}


def test_all_mode_arms_every_listed_market():
    env = _env("ALL", PROBE.ACCUMULATION_SCHEDULE_ALL)
    arms = [PROBE.accumulation_arm(s, OK(s), env=env) for s in SLUGS]
    assert [a["arm"] for a in arms] == ["ACCUMULATION"] * len(SLUGS)
    assert all(a["on"] is True and a["mode"] == "ALL" for a in arms)
    assert [a["index"] for a in arms] == list(range(len(SLUGS)))


@pytest.mark.parametrize("mode,schedule", [
    ("ALL", PROBE.ACCUMULATION_SCHEDULE),          # ALL + ALTERNATE doc
    ("ALTERNATE", PROBE.ACCUMULATION_SCHEDULE_ALL),  # ALTERNATE + ALL doc
    ("ALL", None), ("ALL", "ALL")])
def test_mode_document_mismatch_fails_closed(mode, schedule):
    env = _env(mode, schedule)
    for s in SLUGS:
        a = PROBE.accumulation_arm(s, OK(s), env=env)
        assert a["arm"] == "BASELINE" and a["on"] is False
        assert a["why"] == "DOCUMENT_HAS_NO_ACCUMULATION_SCHEDULE"


def test_all_mode_other_fail_closed_paths():
    s = SLUGS[0]
    env = _env("ALL", PROBE.ACCUMULATION_SCHEDULE_ALL, sha="0" * 64)
    assert PROBE.accumulation_arm(s, OK(s), env=env)["why"] \
        == "DOCUMENT_HASH_MISMATCH"
    env = _env("ALL", PROBE.ACCUMULATION_SCHEDULE_ALL)
    assert PROBE.accumulation_arm(s, None, env=env)["on"] is False
    assert PROBE.accumulation_arm(s, {"ok": False, "market": s},
                                  env=env)["on"] is False
    other = "cpc-btc-updown-5m-2031-01-01-0000z"
    assert PROBE.accumulation_arm(other, OK(other), env=env)["why"] \
        == "MARKET_NOT_IN_CAMPAIGN"
    for m in ("all", " ALL_WINDOWS", "ON", "YES"):
        e = dict(env, **{PROBE.ACCUMULATION_ENV: m})
        assert PROBE.accumulation_arm(s, OK(s), env=e)["mode"] == "OFF"


def test_alternate_parity_unchanged():
    env = _env("ALTERNATE", PROBE.ACCUMULATION_SCHEDULE)
    arms = [PROBE.accumulation_arm(s, OK(s), env=env) for s in SLUGS]
    assert [a["arm"] for a in arms] == ["BASELINE", "ACCUMULATION"] * 3
    assert arms[1] == {"mode": "ALTERNATE", "arm": "ACCUMULATION",
                       "on": True, "index": 1, "windows": 6,
                       "document_sha256": arms[1]["document_sha256"],
                       "why": None}
    assert arms[0]["why"] is None and arms[0]["on"] is False


# ------------------------------------------------------------- package

T0 = dt.datetime(2030, 1, 2, 19, 0, tzinfo=UTC)
ISS = T0 - dt.timedelta(minutes=10)
URL = "http://pmus-ws-evidence-recorder.railway.internal:8080/freshness"
ARGS = ["--t0", "2030-01-02T19:00Z", "--issued", "2030-01-02T18:50Z",
        "--campaign-id", "btc5m-campaign-test", "--windows", "24",
        "--live-max-windows", "24", "--accumulation-all", "--dynamic-accum",
        "--dynamic-valuation", "MODEL", "--maker-only",
        "--campaign-loss-usd", "0.2878", "--window-loss-usd", "0.20",
        "--hybrid", "C", "--recorder-url", URL]


def test_approved_package_validates(capsys):
    #: --day-realized-usd is required since b5f75e4ec (fixture: no loss)
    assert PKG.main(ARGS + ["--day-realized-usd", "0"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["validation"] == {"ok": True, "failures": []}
    v = out["variables"]
    assert out["also"]["L5_BTC5M_ACCUMULATION"] == "ALL"
    assert v["L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD"] == "0.20"
    assert json.loads(v["L5_BTC5M_CAMPAIGN_LOSS_HALT"])["max_loss_usd"] \
        == "0.2878"
    probe = json.loads(v["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"])
    assert probe["accumulation"] == "ALL_WINDOWS"
    assert probe["max_window_loss_usd"] == "0.20"
    assert len(probe["markets"]) == 24
    env = json.loads(v["L5_PERSISTENT_ENVELOPE"])
    assert env["taker_allowed"] is False
    assert env["max_aggregate_usd"] == env["max_per_market_usd"] == "0.60"
    assert v["L5_BTC5M_TAKER_COMPLETION"] == "NO"
    assert v["L5_BTC5M_DYNAMIC_ACCUM"] == "ON"
    assert v["L5_BTC5M_DYNAMIC_ACCUM_VALUATION"] == "MODEL"
    assert v["L5_BTC5M_DYNAMIC_SIZING"] == "OFF"  # owner 12-10: core sizing off under dynamic accum
    assert v["L5_LIVE_AUTH_MAX_WINDOWS"] == "24"
    assert v["L5_BTC5M_HYBRID_EXEC"] == "C"
    assert v["L5_BTC5M_RECORDER_GATE"] == "ON"
    # every window arms under ALL with the printed hash
    e = {PROBE.ACCUMULATION_ENV: "ALL",
         PROBE.CAMPAIGN_DOC_ENV: v["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"],
         PROBE.ACCUMULATION_DOC_SHA256_ENV:
             v["L5_BTC5M_ACCUMULATION_DOC_SHA256"]}
    assert all(PROBE.accumulation_arm(s, OK(s), env=e)["on"]
               for s in probe["markets"])


@pytest.mark.parametrize("extra", [["--accumulation"], ["--selective-taker"],
                                   ["--accum-selection"]])
def test_accumulation_all_refuses_incompatible_flags(extra):
    with pytest.raises(SystemExit):
        PKG.main(ARGS + extra)


def test_dynamic_flags_need_accumulation_and_known_valuation():
    with pytest.raises(SystemExit):
        PKG.build(T0, "c", "d", ISS, loss_usd="0.2878", dynamic_accum=True)
    with pytest.raises(SystemExit):
        PKG.build(T0, "c", "d", ISS, n=24, loss_usd="0.2878",
                  accumulation=True, dynamic_valuation="MODEL")
    with pytest.raises(SystemExit):
        PKG.build(T0, "c", "d", ISS, n=24, loss_usd="0.2878",
                  accumulation=True, dynamic_accum=True,
                  dynamic_valuation="FIXTURE")


def test_window_loss_above_derived_min_refused():
    with pytest.raises(SystemExit):
        PKG.loss_limits("2.00", "0.51")          # hard window ceiling 0.50
    assert PKG.loss_limits("0.2878", "0.21") == ("0.2878", "0.21")
    assert PKG.loss_limits("0.2878", "0.20") == ("0.2878", "0.20")
    with pytest.raises(SystemExit):
        PKG.loss_limits("0.15", "0.20")          # min(campaign, 0.20)


def test_validate_catches_mode_drift_in_all_package():
    p = PKG.build(T0, "c", "d", ISS, n=24, loss_usd="0.2878",
                  window_loss_usd="0.20", accumulation=True,
                  accumulation_all=True, maker_only=True,
                  dynamic_accum=True, dynamic_valuation="MODEL")
    assert PKG.validate(p, t0=T0, deployment="d", issued=ISS, n=24,
                         accumulation=True, loss_usd="0.2878",
                         maker_only=True, window_loss_usd="0.20") == []
    p2 = dict(p, L5_BTC5M_ACCUMULATION_DOC_SHA256="0" * 64)
    bad = PKG.validate(p2, t0=T0, deployment="d", issued=ISS, n=24,
                       accumulation=True, loss_usd="0.2878",
                       maker_only=True, window_loss_usd="0.20")
    assert ("accumulation_schedule", None, "NOT_ALL_WINDOWS") in bad
    p3 = dict(p, L5_BTC5M_DYNAMIC_ACCUM_VALUATION="FIXTURE")
    bad = PKG.validate(p3, t0=T0, deployment="d", issued=ISS, n=24,
                       accumulation=True, loss_usd="0.2878",
                       maker_only=True, window_loss_usd="0.20")
    assert ("dynamic_accum_valuation", None, "INVALID") in bad


# ---------------------------------------- full window through the executor

def test_full_window_all_mode_dynamic_model(tmp_path, armed, monkeypatch):
    from src import l5_btc5m_recorder_gate as RG
    from tests.test_l5_btc5m_accumulation import _probe_ok
    from tests.test_l5_btc5m_execution import MARKET, Rig
    for k in (DA.GROSS_ENV, DA.CLIP_ENV, C.WINWIN_ENV):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    monkeypatch.setenv(DA.ENV, "ON")
    monkeypatch.setenv(DA.VALUATION_ENV, "MODEL")
    doc = json.dumps({"accumulation": PROBE.ACCUMULATION_SCHEDULE_ALL,
                      "markets": [MARKET]})          # index 0: ALL arms it
    monkeypatch.setenv(PROBE.ACCUMULATION_ENV, "ALL")
    monkeypatch.setenv(PROBE.CAMPAIGN_DOC_ENV, doc)
    monkeypatch.setenv(PROBE.ACCUMULATION_DOC_SHA256_ENV,
                       PROBE.campaign_document_sha256(doc))
    assert isinstance(DA.valuation_from_env(), DA.ModelValuation)
    monkeypatch.setattr(RG, "check", lambda m, **k: {"ok": True,
                                                     "gate": "ON",
                                                     "age_s": 2.0})
    r = Rig(tmp_path, ev_waiver_fn=_probe_ok,
            accum_arm_fn=PROBE.accumulation_arm,
            params=C.Params(**dict(G.STRADDLE,
                                   straddle_max_side_usd=D("0.60"),
                                   straddle_max_unmatched_usd=D("0.40"),
                                   straddle_max_window_loss_usd=D("0.40"))))
    reps, t = [], 30.0
    while t <= 255.0:
        reps.append(r.ex.step(market=MARKET,
                              book={"bid": "0.60", "ask": "0.62",
                                    "age_s": 0.1},
                              t_in_window_s=t, p_up="0.75", p_source="TEST",
                              p_age_s=1.0, loss_room_usd="2.00"))
        for oid in list(r.venue.by_oid):
            if oid not in r.venue.full and oid not in r.venue.retired:
                r.venue.fill(oid)
        r.tick(15)
        t += 15.0
    arms = [x.get("accumulation_arm") for x in reps]
    assert arms and all(a["mode"] == "ALL" and a["arm"] == "ACCUMULATION"
                        and a["on"] is True for a in arms)
    evs = [x.get("accumulation_eval") or {} for x in reps]
    assert any(evs) and all(e.get("dynamic") is True for e in evs if e)
    assert all(e.get("valuation") == "MODEL" for e in evs
               if e and "valuation" in e)
    for s in r.venue.sent:                       # maker-only everywhere
        assert s.get("post_only", True) is not False
    acc = [s for s in r.venue.sent if s.get("reason") == C.ACCUM_REASON]
    assert all(s["post_only"] for s in acc)


# ------------- EXACT LIVE CONFIGURATION through the actual executor (owner
# 01:37Z). No tuning: package env as printed + current lane limits. The
# results are MODELED/fixture fills, never profit.

LANE = {"clip_usd": D("0.05"), "straddle_max_side_usd": D("0.30"),
        "straddle_max_unmatched_usd": D("0.10"),
        "straddle_max_window_loss_usd": D("0.20"),
        "max_exposure_usd": D("0.60")}
RISK_WHY = {"DACC_CLIP", "DACC_GROSS_CEILING", "DACC_SIDE_CAP",
            "DACC_UNMATCHED_CAP", "DACC_WINDOW_WORST_CASE",
            "DACC_EXPOSURE_CAP", "DACC_CAMPAIGN_LOSS_STOP",
            "DACC_SIZE_BELOW_MIN", "DACC_SIZE_ZERO"}
EV_WHY = {"DACC_EV_NOT_POSITIVE", "DACC_VALUATION_UNAVAILABLE"}


def _why(e):
    """NO_CANDIDATE split by its per-side reasons: every side EV-refused ->
    EV; otherwise the state reason (resting / one order at a time)."""
    w = e.get("why")
    if w == "DACC_NO_CANDIDATE":
        ws = {c.get("why") for c in e.get("candidates") or []}
        return ("DACC_EV_NOT_POSITIVE" if ws and ws <= EV_WHY
                else "STATE:" + "+".join(sorted(ws)))
    return w


def _exact_window(tmp_path, monkeypatch, p_up, bid="0.60", ask="0.62",
                  room="0.2878"):
    from src import l5_btc5m_recorder_gate as RG
    from tests.test_l5_btc5m_accumulation import _probe_ok
    from tests.test_l5_btc5m_execution import MARKET, W_1200, Rig
    pkg = PKG.build(W_1200, "c", "d", W_1200 - dt.timedelta(minutes=10),
                    n=24, loss_usd="0.2878", window_loss_usd="0.20",
                    accumulation=True, accumulation_all=True,
                    maker_only=True, dynamic_accum=True,
                    dynamic_valuation="MODEL", hybrid="C", recorder_url=URL)
    doc = json.loads(pkg["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"])
    assert len(doc["markets"]) == 24 and doc["markets"][0] == MARKET
    for k in (DA.GROSS_ENV, DA.CLIP_ENV, C.WINWIN_ENV):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    for k in ("L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN",
              "L5_BTC5M_ACCUMULATION_DOC_SHA256",
              "L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD",
              "L5_BTC5M_TAKER_COMPLETION", "L5_BTC5M_DYNAMIC_ACCUM",
              "L5_BTC5M_DYNAMIC_ACCUM_VALUATION"):
        monkeypatch.setenv(k if k != "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"
                           else PROBE.CAMPAIGN_DOC_ENV, pkg[k])
    monkeypatch.setenv(PROBE.ACCUMULATION_ENV, "ALL")
    monkeypatch.setattr(RG, "check", lambda m, **k: {"ok": True,
                                                     "gate": "ON",
                                                     "age_s": 2.0})
    r = Rig(tmp_path, ev_waiver_fn=_probe_ok,
            accum_arm_fn=PROBE.accumulation_arm,
            params=C.Params(**dict(G.STRADDLE, **LANE)))
    reps, t = [], 30.0
    while t <= 255.0:
        reps.append(r.ex.step(market=MARKET,
                              book={"bid": bid, "ask": ask, "age_s": 0.1},
                              t_in_window_s=t, p_up=p_up, p_source="TEST",
                              p_age_s=1.0, loss_room_usd=room))
        for oid in list(r.venue.by_oid):
            if oid not in r.venue.full and oid not in r.venue.retired:
                r.venue.fill(oid)
        r.tick(15)
        t += 15.0
    evs = [x.get("accumulation_eval") or {} for x in reps]
    acc = [s for s in r.venue.sent if s.get("reason") == C.ACCUM_REASON]
    return r, reps, evs, acc


def _summary(label, reps, evs, acc):
    placed = [e for e in evs if e.get("action") == "PLACE"]
    refused = [_why(e) for e in evs if e and e.get("action") != "PLACE"]
    spend = sum((D(str(s["price"])) * D(str(s["qty"])) for s in acc), D(0))
    qty = sum((D(str(s["qty"])) for s in acc), D(0))
    binds = [e.get("binding") for e in placed if e.get("binding")] + [
        w for w in refused if w in RISK_WHY]
    row = {"case": label, "adds": len(placed),
           "sides": sorted({e["side"] for e in placed}),
           "sizes": sorted({e["qty"] for e in placed}),
           "spend_usd": str(spend), "qty": str(qty),
           "first_binding": binds[0] if binds else None,
           "risk_refusals": sum(w in RISK_WHY for w in refused),
           "ev_refusals": sum(w in EV_WHY for w in refused),
           "refusal_sequence": refused,
           "other": sorted({w for w in refused
                            if w not in RISK_WHY | EV_WHY})}
    print("EXACT_CONFIG_RESULT", json.dumps(row))
    return row


def test_exact_live_config_favorable(tmp_path, armed, monkeypatch):
    r, reps, evs, acc = _exact_window(tmp_path, monkeypatch, "0.75")
    row = _summary("favorable p_up=0.75", reps, evs, acc)
    assert row["adds"] >= 2 and row["sides"] == ["UP"]   # repeated adds
    assert row["risk_refusals"] > 0                       # a ceiling binds
    assert all(x["accumulation_arm"]["arm"] == "ACCUMULATION"
               and x["accumulation_arm"]["mode"] == "ALL" for x in reps)
    assert all(e.get("dynamic") is True for e in evs if e)
    for s in r.venue.sent:                         # taker off everywhere
        assert s.get("post_only", True) is not False
    for s in acc:                                  # clip never bypassed
        assert D(str(s["price"])) * D(str(s["qty"])) <= LANE["clip_usd"]
    # side / exposure / window loss: hard ceilings never exceeded
    spend = D(row["spend_usd"])
    assert spend <= LANE["straddle_max_side_usd"] + D("0.0001") or \
        len(row["sides"]) > 1
    assert spend <= LANE["max_exposure_usd"]
    for e in evs:
        if e.get("action") == "PLACE":
            assert D(e["spend_after_usd"]) <= D("10")
            assert D(e["loss_cap"]) <= D("0.20")


def test_exact_live_config_unfavorable_refused(tmp_path, armed,
                                               monkeypatch):
    #: book 0.60/0.62: p_up at or near the market -> MODEL value (after its
    #: haircut) below the maker price on BOTH sides
    for p in ("0.60", "0.62"):
        r, reps, evs, acc = _exact_window(tmp_path / p, monkeypatch, p)
        row = _summary("unfavorable p_up=%s" % p, reps, evs, acc)
        assert row["adds"] == 0 and not acc
        assert row["ev_refusals"] > 0 and row["risk_refusals"] == 0


def test_exact_live_config_favorable_other_side(tmp_path, armed,
                                                monkeypatch):
    r, reps, evs, acc = _exact_window(tmp_path, monkeypatch, "0.30")
    row = _summary("favorable DOWN p_up=0.30", reps, evs, acc)
    assert row["sides"] == ["DOWN"] and row["adds"] >= 2
    for s in acc:
        assert D(str(s["price"])) * D(str(s["qty"])) <= LANE["clip_usd"]


def test_exact_live_config_campaign_room_binds(tmp_path, armed,
                                               monkeypatch):
    r, reps, evs, acc = _exact_window(tmp_path, monkeypatch, "0.75",
                                      room="0")
    row = _summary("favorable, campaign room 0", reps, evs, acc)
    assert row["adds"] == 0 and not acc
    assert any(e.get("why") == "DACC_CAMPAIGN_LOSS_STOP" for e in evs)
