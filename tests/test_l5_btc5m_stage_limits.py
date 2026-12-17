"""SIZE-AWARE STAGE LIMITS (src/l5_btc5m_stage_limits): configurable code ceilings that move ONLY when the
environment AND the owner document state the same stage table; default unset = every ceiling byte-identical.
Size-aware recovery allowance at 0.5 / 1 / 5 / 10 / 20 with the dollar cap binding. Arming-package stages
1 / 5 / 10 / 20 with the hard stage assertion and the readiness refusals. Offline; no venue, no account."""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
import os
from decimal import Decimal as D

import pytest

from src import l5_behaviour_probe as PROBE
from src import l5_btc5m_campaign_preflight as PRE
from src import l5_btc5m_execution as X
from src import l5_btc5m_stage_limits as S
from src import l5_btc5m_taker_open as TO
from src import l5_btc5m_winwin_seed as WW
from src import l5_campaign_approval as CA
from src import l5_persistent_mode as PMODE
from src import l5_shared_reservation as RESV

_spec = importlib.util.spec_from_file_location(
    "l5_btc5m_arming_package",
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                 "scripts", "l5_btc5m_arming_package.py"))
AP = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(AP)

UTC = dt.timezone.utc
T0 = dt.datetime(2026, 12, 20, 0, 0, tzinfo=UTC)
ISSUED = T0 - dt.timedelta(hours=1)
SZ = ["0.5", "1", "5", "10", "20"]
ENVS = (S.ENV, S.CAMPAIGN_DOC_ENV, "L5_BTC5M_OPEN_QTY", WW.SIZE_ALL_LIMITS_ENV, WW.SIZE_ENV,
        X.STRADDLE_MAX_SIDE_USD_ENV, X.STRADDLE_MAX_UNMATCHED_USD_ENV, X.STRADDLE_MAX_WINDOW_LOSS_USD_ENV,
        TO.PER_CONTRACT_LOSS_ENV, X.WW_OPEN_TAKER_ENV, X.WW_OPEN_TAKER_CAP_ENV, X.WW_OPEN_TAKER_LOSS_ENV)


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    for k in ENVS:
        monkeypatch.delenv(k, raising=False)
    WW.set_size_arm(None)
    AP.set_stage(None)
    yield
    AP.set_stage(None)
    WW.set_size_arm(None)


def table(q, windows=6):
    return S.stage_table(q, windows)


def stage_env(q, windows=6, doc_field=True):
    st = table(q, windows)
    env = {S.ENV: json.dumps(st)}
    if doc_field:
        env[S.CAMPAIGN_DOC_ENV] = json.dumps({S.DOC_FIELD: st})
    return st, env


# ------------------------------------------------------------------------------------- the table + parser
def test_stage_table_matches_limits_by_size_section_9():
    assert S.STAGES["1"] == {"stage": "1x6", "contracts": "1", "windows": "6", "unmatched_usd": "0.80",
                             "window_loss_usd": "0.80", "side_usd": "1.20", "exposure_usd": "2",
                             "campaign_loss_usd": "2", "daily_loss_usd": "4",
                             "taker_allowance_usd": "0.08", "taker_allowance_per_contract_usd": "0.08"}
    assert S.STAGES["5"]["unmatched_usd"] == "2.50" and S.STAGES["5"]["exposure_usd"] == "4.80"
    assert S.STAGES["5"]["campaign_loss_usd"] == "2.50" and S.STAGES["5"]["daily_loss_usd"] == "7.30"
    assert S.STAGES["10"]["side_usd"] == "8" and S.STAGES["10"]["exposure_usd"] == "9.60"
    assert S.STAGES["10"]["campaign_loss_usd"] == "48" and S.STAGES["10"]["taker_allowance_usd"] == "0.80"
    assert S.STAGES["20"] == {"stage": "20x2", "contracts": "20", "windows": "2", "unmatched_usd": "16",
                              "window_loss_usd": "16", "side_usd": "16", "exposure_usd": "19.20",
                              "campaign_loss_usd": "32", "daily_loss_usd": "51.20",
                              "taker_allowance_usd": "1.60", "taker_allowance_per_contract_usd": "0.08"}
    for st in S.STAGES.values():
        assert S.parse(json.dumps(st)) is not None


@pytest.mark.parametrize("bad", [
    "", "null", "[]", "{", json.dumps({"stage": "x"}),
    json.dumps(dict(S.STAGES["5"], extra="1")),                        # unknown key
    json.dumps(dict(S.STAGES["5"], unmatched_usd=4.0)),               # number, not a string
    json.dumps(dict(S.STAGES["5"], unmatched_usd="-4")),
    json.dumps(dict(S.STAGES["5"], unmatched_usd="4.123456")),
    json.dumps(dict(S.STAGES["5"], contracts="25")),
    json.dumps(dict(S.STAGES["5"], contracts="5.005")),
    json.dumps(dict(S.STAGES["5"], windows="0")),
    json.dumps(dict(S.STAGES["5"], window_loss_usd="2.49")),          # window loss < unmatched
    json.dumps(dict(S.STAGES["5"], exposure_usd="2.49")),             # exposure < side
    json.dumps(dict(S.STAGES["5"], daily_loss_usd="7.29")),          # daily < campaign + exposure
    json.dumps({k: v for k, v in S.STAGES["5"].items() if k != "taker_allowance_per_contract_usd"}),
    json.dumps(dict(S.STAGES["5"], taker_allowance_usd="0.41")),      # above per-contract x contracts
    json.dumps(dict(S.STAGES["5"], taker_allowance_usd="0.401")),
])
def test_parse_fails_closed(bad):
    assert S.parse(bad) is None
    assert S.configured({S.ENV: bad}) is None


def test_stated_in_requires_both_halves():
    st, env = stage_env("5")
    assert S.stated_in({S.DOC_FIELD: st}, env)
    assert not S.stated_in({S.DOC_FIELD: st}, {})                      # env unset
    assert not S.stated_in({}, env)                                    # document silent
    assert not S.stated_in({S.DOC_FIELD: table("1")}, env)             # different stage
    assert not S.stated_in({S.DOC_FIELD: dict(st, unmatched_usd="4.01")}, env)
    assert not S.stated_in({S.DOC_FIELD: "garbage"}, env)


# ------------------------------------------------------------------------------- ceilings: default unset
def test_every_ceiling_is_byte_identical_when_unset(monkeypatch):
    assert WW.bound_limits() == WW.TWO_SIDED_LIMITS == {
        "unmatched_usd": D("0.40"), "window_loss_usd": D("0.50"), "side_usd": D("1.20"),
        "exposure_usd": D("2.00")}
    assert WW.size_s1_limits({WW.SIZE_S1_LIMITS_ENV: json.dumps({"unmatched_usd": "9", "window_loss_usd": "9"})}) \
        == {"unmatched_usd": D("0.80"), "window_loss_usd": D("0.80")}
    monkeypatch.setenv(X.STRADDLE_MAX_SIDE_USD_ENV, "99")
    monkeypatch.setenv(X.STRADDLE_MAX_UNMATCHED_USD_ENV, "99")
    monkeypatch.setenv(X.STRADDLE_MAX_WINDOW_LOSS_USD_ENV, "99")
    assert X.straddle_max_side_usd() == X.STRADDLE_MAX_SIDE_USD_CEILING == D("4.50")
    assert X.straddle_max_unmatched_usd() == X.STRADDLE_MAX_UNMATCHED_USD_CEILING == D("2.25")
    assert X.straddle_max_window_loss_usd() == X.STRADDLE_MAX_WINDOW_LOSS_USD_CEILING == D("2.25")
    assert RESV.aggregate_ceiling() == RESV.MAX_AGGREGATE_USD == D("10.00")
    assert S.ceiling("campaign_loss_usd", X.CAMPAIGN_LOSS_MAX_USD, doc={"max_loss_usd": "9"}) == D("5.00")
    assert S.ceiling("taker_allowance_usd", X.WW_OPEN_TAKER_LOSS_MAX) == D("0.10")
    assert TO.per_contract_loss({}) is None
    # a document that states a stage the environment does not configure moves nothing
    assert S.ceiling("exposure_usd", D("2"), doc={S.DOC_FIELD: table("5")}) == D("2")
    # an environment stage no document states moves nothing
    monkeypatch.setenv(S.ENV, json.dumps(table("5")))
    assert WW.bound_limits() == WW.TWO_SIDED_LIMITS
    assert X.straddle_max_side_usd() == D("4.50")
    assert RESV.aggregate_ceiling() == D("10.00")
    assert S.ceiling("exposure_usd", D("2"), doc={}) == D("2")


def test_malformed_stage_env_falls_back_to_todays_ceilings(monkeypatch):
    monkeypatch.setenv(S.ENV, json.dumps(dict(table("5"), exposure_usd="x")))
    monkeypatch.setenv(S.CAMPAIGN_DOC_ENV, json.dumps({S.DOC_FIELD: table("5")}))
    monkeypatch.setenv(X.STRADDLE_MAX_SIDE_USD_ENV, "4.00")
    assert WW.bound_limits() == WW.TWO_SIDED_LIMITS
    assert X.straddle_max_side_usd() == D("4.00")
    assert RESV.aggregate_ceiling() == D("10.00")


# ------------------------------------------------------------------------- ceilings: stated on both sides
@pytest.mark.parametrize("q", ["5", "10", "20"])
def test_module_and_lane_ceilings_follow_a_stated_stage(monkeypatch, q):
    st, env = stage_env(q, 2 if q == "20" else 6)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    lim = WW.bound_limits()
    assert lim == {k: D(st[k]) for k in ("unmatched_usd", "window_loss_usd", "side_usd", "exposure_usd")}
    # the executor's configured values still only TIGHTEN
    assert WW.bound_limits({"side_usd": "1.00", "exposure_usd": "99"})["side_usd"] == D("1.00")
    assert WW.bound_limits({"exposure_usd": "99"})["exposure_usd"] == D(st["exposure_usd"])
    # SIZE_ALL_LIMITS clamp follows the stage; the JSON must still be set explicitly
    monkeypatch.setenv(WW.SIZE_ALL_LIMITS_ENV, json.dumps({"unmatched_usd": "99", "window_loss_usd": "99"}))
    assert WW.size_limit_override("unmatched_usd") == D(st["unmatched_usd"])
    monkeypatch.delenv(WW.SIZE_ALL_LIMITS_ENV)
    assert WW.size_limit_override("unmatched_usd") is None
    monkeypatch.setenv(X.STRADDLE_MAX_SIDE_USD_ENV, "99")
    monkeypatch.setenv(X.STRADDLE_MAX_UNMATCHED_USD_ENV, "99")
    monkeypatch.setenv(X.STRADDLE_MAX_WINDOW_LOSS_USD_ENV, "99")
    assert X.straddle_max_side_usd() == D(st["side_usd"])
    assert X.straddle_max_unmatched_usd() == D(st["unmatched_usd"])
    assert X.straddle_max_window_loss_usd() == D(st["window_loss_usd"])
    assert RESV.aggregate_ceiling() == D(st["exposure_usd"])
    #: the stage's exposure is an admissible reservation cap; one cent more is not
    assert RESV.reserve(lane="L", key="k", usd="1", now=T0, cap_usd=st["exposure_usd"],
                        file_path=None)["reason"] != "RESERVATION_CAP_ABOVE_CEILING"
    assert RESV.reserve(lane="L", key="k", usd="1", now=T0, cap_usd=str(D(st["exposure_usd"]) + 1),
                        file_path=None)["reason"] == "RESERVATION_CAP_ABOVE_CEILING"


def test_opening_size_alone_never_moves_a_ceiling(monkeypatch):
    monkeypatch.setenv(WW.OPEN_QTY_ENV, "20")
    monkeypatch.setenv(WW.OPEN_QTY_STRICT_ENV, "ON")
    assert WW.bound_limits() == WW.TWO_SIDED_LIMITS
    assert X.straddle_max_side_usd() == D("0")
    monkeypatch.setenv(X.STRADDLE_MAX_SIDE_USD_ENV, "99")
    assert X.straddle_max_side_usd() == D("4.50")


def _probe_doc(st, wl, cl, n=6):
    starts = [T0 + i * dt.timedelta(minutes=5) for i in range(n)]
    return {"class": PROBE.CAMPAIGN_CLASS, "acknowledgement": PROBE.CAMPAIGN_ACKNOWLEDGEMENT,
            "entry_ev": "UNPROVEN", "markets": [AP.slug(t) for t in starts],
            "issued_utc": AP._z(ISSUED), "expires_utc": AP._z(starts[-1] + dt.timedelta(minutes=5)),
            "max_window_loss_usd": wl, PROBE.ALL_WINDOW_LOSS_FIELD: wl, "max_campaign_loss_usd": cl,
            "nonce": "n0nce-abcdef0123", **({S.DOC_FIELD: st} if st is not None else {})}


def test_probe_campaign_document_ceilings(monkeypatch):
    st = table("5")
    halt = json.dumps({"max_loss_usd": "24"})
    at = T0 + dt.timedelta(seconds=1)
    m = AP.slug(T0)
    # today: 4.00 per window / 24 campaign refused
    env = {PROBE.CAMPAIGN_DOC_ENV: json.dumps(_probe_doc(None, "4", "24")), PROBE.LOSS_HALT_ENV: halt}
    assert PROBE.read_campaign_document(m, at, env=env)["reason"] == "PROBE_LOSS_CEILING_ABOVE_CODE_MAXIMUM"
    # the document states the stage but the env does not: still refused
    env[PROBE.CAMPAIGN_DOC_ENV] = json.dumps(_probe_doc(st, "4", "24"))
    assert PROBE.read_campaign_document(m, at, env=env)["reason"] == "PROBE_LOSS_CEILING_ABOVE_CODE_MAXIMUM"
    # env states the stage but the document does not: refused
    env2 = {PROBE.CAMPAIGN_DOC_ENV: json.dumps(_probe_doc(None, "4", "24")), PROBE.LOSS_HALT_ENV: halt,
            S.ENV: json.dumps(st)}
    assert PROBE.read_campaign_document(m, at, env=env2)["reason"] == "PROBE_LOSS_CEILING_ABOVE_CODE_MAXIMUM"
    # both: admitted, and the grant carries the stage so the all-window ceiling is read against it
    env[S.ENV] = json.dumps(st)
    g = PROBE.read_campaign_document(m, at, env=env)
    assert g["ok"] and g["max_window_loss_usd"] == D("4") and g[S.DOC_FIELD] == st
    # one cent above the stated stage: refused
    env[PROBE.CAMPAIGN_DOC_ENV] = json.dumps(_probe_doc(st, "4.01", "24"))
    assert PROBE.read_campaign_document(m, at, env=env)["reason"] == "PROBE_LOSS_CEILING_ABOVE_CODE_MAXIMUM"
    env[PROBE.CAMPAIGN_DOC_ENV] = json.dumps(_probe_doc(st, "4", "24.01"))
    assert PROBE.read_campaign_document(m, at, env=env)["reason"] == "PROBE_CAMPAIGN_LOSS_CEILING_ABOVE_CODE_MAXIMUM"
    # a different stage in the document: refused (and an unreadable one is its own refusal)
    env[PROBE.CAMPAIGN_DOC_ENV] = json.dumps(_probe_doc(table("1"), "4", "24"))
    assert PROBE.read_campaign_document(m, at, env=env)["reason"] == "PROBE_LOSS_CEILING_ABOVE_CODE_MAXIMUM"
    env[PROBE.CAMPAIGN_DOC_ENV] = json.dumps(_probe_doc("junk", "0.5", "2"))
    assert PROBE.read_campaign_document(m, at, env=env)["reason"] == "PROBE_STAGE_LIMITS_UNREADABLE"


def test_loss_halt_envelope_and_approval_ceilings(monkeypatch):
    st = table("5")
    at = ISSUED + dt.timedelta(minutes=1)
    halt = {"campaign_id": "c", "started_utc": AP._z(ISSUED), "issued_utc": AP._z(ISSUED),
            "expires_utc": AP._z(T0 + dt.timedelta(hours=1)), "max_loss_usd": "24", "venue_results": {}}
    assert X.campaign_loss_verdict(halt, {}, at)["reason"] == "CAMPAIGN_LOSS_HALT_LIMIT_OUT_OF_RANGE"
    halt[S.DOC_FIELD] = st
    assert X.campaign_loss_verdict(halt, {}, at)["reason"] == "CAMPAIGN_LOSS_HALT_LIMIT_OUT_OF_RANGE"
    monkeypatch.setenv(S.ENV, json.dumps(st))
    assert X.campaign_loss_verdict(halt, {}, at)["ok"]
    assert X.campaign_loss_verdict(dict(halt, max_loss_usd="24.01"), {}, at)["reason"] \
        == "CAMPAIGN_LOSS_HALT_LIMIT_OUT_OF_RANGE"
    monkeypatch.delenv(S.ENV)
    env_doc = {"approved": True, "mode": "PERSISTENT", "deployment": "dep", "strategies": ["STRADDLE"],
               "series": [AP.SERIES], "taker_allowed": False, "max_aggregate_usd": "4.80",
               "max_per_market_usd": "4.80", "max_daily_loss_usd": "28.80",
               "expires_utc": AP._z(T0 + dt.timedelta(hours=1)), "nonce": "n0nce-abcdef0123"}
    assert PMODE.parse_envelope(json.dumps(env_doc), deployment="dep", now=at)["reason"] \
        == "ENVELOPE_EXCEEDS_CODE_CEILING"
    env_doc[S.DOC_FIELD] = st
    assert PMODE.parse_envelope(json.dumps(env_doc), deployment="dep", now=at)["reason"] \
        == "ENVELOPE_EXCEEDS_CODE_CEILING"
    monkeypatch.setenv(S.ENV, json.dumps(st))
    e = PMODE.parse_envelope(json.dumps(env_doc), deployment="dep", now=at)
    assert e["ok"] and e["scope"]["max_aggregate_usd"] == D("4.80")
    assert PMODE.parse_envelope(json.dumps(dict(env_doc, max_daily_loss_usd="28.81")), deployment="dep",
                                now=at)["reason"] == "ENVELOPE_EXCEEDS_CODE_CEILING"
    appr = {"approved": True, "nonce": "n0nce-abcdef0123", "series": AP.SERIES, "issued_utc": AP._z(ISSUED),
            "expires_utc": AP._z(T0 + dt.timedelta(minutes=35)), "hard_expiry_utc": AP._z(T0 + dt.timedelta(minutes=35)),
            "starts_utc": AP._z(T0), "last_open_utc": AP._z(T0 + dt.timedelta(minutes=25)),
            "window_starts": [AP._z(T0 + i * dt.timedelta(minutes=5)) for i in range(6)], "max_windows": 6,
            "max_total_exposure_usd": "4.80", "max_daily_loss_usd": "28.80"}

    class _St:
        def __init__(self, raw):
            self.raw = raw

        def get(self, key):
            return self.raw.encode() if key == CA.APPROVAL_KEY else None

    def state(doc):
        return CA.ApprovalGate(_St(json.dumps(doc)), max_age_s=CA.MAX_CAMPAIGN_S, now_fn=lambda: at).state()

    s0 = state(appr)
    assert s0["approved"] and any(s0["scope"]["clamped"].values())          # clamped to 5 / 11 today
    s1 = state(dict(appr, **{S.DOC_FIELD: st}))
    assert not any(s1["scope"]["clamped"].values()) \
        and D(s1["scope"]["max_total_exposure_usd"]) == D("4.80") and D(s1["scope"]["max_daily_loss_usd"]) == D("28.80")
    monkeypatch.delenv(S.ENV)
    assert any(state(dict(appr, **{S.DOC_FIELD: st}))["scope"]["clamped"].values())


# ------------------------------------------------------------------------ size-aware recovery allowance
def fee(q, px):
    return TO.recovery_fee(D(q), D(px))


@pytest.mark.parametrize("q", SZ)
def test_per_size_fee_rounding_and_allowance_needed(q):
    q = D(q)
    f = fee(q, "0.40")
    exact = D("0.11") * q * D("0.40") * D("0.60")
    assert f >= exact and f - exact < D("0.01") and f == f.quantize(D("0.01"))
    # rounded ONCE on the whole quantity: never the per-contract fee summed q times
    if q >= 1:
        assert f <= fee(D("1"), "0.40") * q
    # pair 1.00 at the reference: the allowance needed is exactly the fee
    assert TO.allowance_needed(q, S.REF_P_HI, D("0.20")) == fee(q, "0.20")
    assert TO.allowance_needed(q, S.REF_P_HI, D("0.22")) == q * D("0.02") + fee(q, "0.22")


@pytest.mark.parametrize("q", SZ)
def test_dollar_cap_binds_at_every_size_and_per_contract_only_lowers(q):
    q = D(q)
    cfg = {"max_open_loss_usd": D("0.08")}
    a = TO.allowance_for(cfg, q, per_contract=None)
    assert a == {"dollar_cap_usd": "0.08", "effective_usd": "0.08", "binding": "DOLLAR", "per_contract_usd": None}
    b = TO.allowance_for(cfg, q, per_contract=D("0.08"))
    assert D(b["effective_usd"]) <= D("0.08")
    assert b["binding"] == ("PER_CONTRACT" if q < 1 else "DOLLAR")
    # a per-contract allowance never raises the dollar cap, however large the opening
    c = TO.allowance_for(cfg, q, per_contract=D("0.20"))
    assert D(c["effective_usd"]) == D("0.08") and c["binding"] == "DOLLAR"
    # with the stage's dollar cap stated (0.08 x q) the per-contract bound equals it exactly
    d = TO.allowance_for({"max_open_loss_usd": D("0.08") * q}, q, per_contract=D("0.08"))
    assert D(d["effective_usd"]) == D("0.08") * q and d["binding"] == "DOLLAR"
    assert TO.allowance_for(cfg, D("0"), per_contract=D("0.08"))["binding"] == "DOLLAR"
    assert TO.allowance_for(cfg, q, per_contract=TO.INVALID)["binding"] == "DOLLAR"


@pytest.mark.parametrize("q", SZ)
def test_taker_refusal_when_the_dollar_cap_binds(q, monkeypatch):
    """The $0.08 allowance with today's ceiling: a whole-leg recovery at pair 1.02 is admitted at 0.5 / 1
    and REFUSED at 5 / 10 / 20 (at 10 and 20 the fee alone exceeds it). Under the stated stage allowance
    (0.08 x q) the same recovery is admitted at every size and a dearer one still refuses."""
    q = D(q)
    need = TO.allowance_needed(q, S.REF_P_HI, D("0.22"))              # pair 1.02
    today = D("0.08")
    assert (need <= today) is (q <= 1)
    if q >= 10:
        assert fee(q, "0.22") > today
    staged = D("0.08") * q
    assert need <= staged
    assert TO.allowance_needed(q, S.REF_P_HI, D("0.28")) > staged    # pair 1.08: refused at every size
    # the lane's cfg parser: today's allowance ceiling 0.10 refuses the staged allowance above 0.10 ...
    env = {X.WW_OPEN_TAKER_ENV: "ON", X.WW_OPEN_TAKER_CAP_ENV: "1.02", X.WW_OPEN_TAKER_LOSS_ENV: str(staged)}
    cfg = X.ww_open_taker_cfg(env)
    assert (cfg not in (None, "INVALID")) is (staged <= D("0.10"))
    # ... and admits it ONLY when the stage env and the campaign document both state it
    if q >= 1:
        st = table(str(q), 6)
        env2 = dict(env, **{S.ENV: json.dumps(st)})
        assert X.ww_open_taker_cfg(env2) == cfg
        env2[S.CAMPAIGN_DOC_ENV] = json.dumps({S.DOC_FIELD: st})
        c2 = X.ww_open_taker_cfg(env2)
        assert c2["open_recovery_max_loss_usd"] == staged == c2["fallback_max_loss_usd"]
        assert X.ww_open_taker_cfg(dict(env2, **{X.WW_OPEN_TAKER_LOSS_ENV: str(staged + D("0.005"))})) \
            == "INVALID"
        # the stage's per-contract figure becomes the per-contract bound only when stated on both sides
        assert TO.per_contract_loss(env2) == D("0.08")
        assert TO.per_contract_loss(env) is None
        # an explicit env value still wins and is still bounded
        assert TO.per_contract_loss(dict(env2, **{TO.PER_CONTRACT_LOSS_ENV: "0.05"})) == D("0.05")
        assert TO.per_contract_loss(dict(env2, **{TO.PER_CONTRACT_LOSS_ENV: "0.25"})) == TO.INVALID


def test_plan_light_refuses_above_the_dollar_cap_at_size(monkeypatch):
    """plan_light at 5 contracts: heavy leg filled 5 x 0.80 (maker), light at 0.22 crossing. Allowance 0.08
    -> LOSS_ABOVE_MAX; the stage's 0.40 -> admitted; per-contract 0.03 under the 0.40 cap -> refused."""
    book = {"bid": "0.78", "bid_shares": "50", "ask": "0.80", "ask_shares": "50"}   # DOWN offered at 0.22
    q = D("5")

    def plan(maxloss, pc):
        return TO.plan_light(book=book,
                             cfg={"pair_cap": D("1.04"), "max_open_loss_usd": D(maxloss)}, light="DOWN",
                             gap=q, heavy_avg=D("0.80"), held_cost_usd=q * D("0.80"), matched_after=q,
                             room_usd=D("99"), coef=D("0.11"), slip_ticks=0, haircut=D("1"),
                             risk_ok=lambda orders: (True, None), per_contract=pc)

    a = plan("0.08", None)
    assert a["ok"] is False and a["why"] == "LOSS_ABOVE_MAX"
    b = plan("0.40", None)
    assert b["ok"] and D(b["projected_loss_usd"]) == TO.allowance_needed(q, D("0.80"), D("0.22"))
    c = plan("0.40", D("0.03"))
    assert c["ok"] is False and c["why"] == "LOSS_ABOVE_PER_CONTRACT" and c["binding_allowance"] == "PER_CONTRACT"


# ------------------------------------------------------------------------------------- arming packages
def build_stage(stage, **over):
    st = S.STAGES[stage]
    AP.set_stage(stage)
    kw = dict(n=int(st["windows"]), loss_usd=st["campaign_loss_usd"], window_loss_usd=st["window_loss_usd"],
              window_loss_usd_all=st["window_loss_usd"], unmatched_usd=st["unmatched_usd"],
              exposure_usd=st["exposure_usd"], daily_loss_usd=st["daily_loss_usd"], maker_only=True,
              open_qty=st["contracts"], release_sha="0" * 40)
    kw.update(over)
    pkg = AP.build(T0, "btc5m-size-stage%s-synthetic" % stage, "<L5_DEPLOYMENT_ID>", ISSUED, **kw)
    pkg.update(AP.winwin_phased_vars(True, mode=2, two_sided_open=True))
    return st, pkg


def validate_stage(stage, pkg, **over):
    st = S.STAGES[stage]
    kw = dict(n=int(st["windows"]), loss_usd=st["campaign_loss_usd"], window_loss_usd=st["window_loss_usd"],
              exposure_usd=st["exposure_usd"], daily_loss_usd=st["daily_loss_usd"], maker_only=True)
    kw.update(over)
    return AP.validate(pkg, t0=T0, deployment="<L5_DEPLOYMENT_ID>", issued=ISSUED, **kw)


@pytest.mark.parametrize("stage", list(S.STAGES))
def test_each_stage_package_validates_and_equals_its_table(stage):
    st, pkg = build_stage(stage)
    assert validate_stage(stage, pkg) == []
    assert AP.stage_failures(pkg) == []
    for name in S.AUTHORIZING_DOCS:
        assert json.loads(pkg[name])[S.DOC_FIELD] == st
    assert json.loads(pkg[S.ENV]) == st and pkg["L5_BTC5M_OPEN_QTY_STRICT"] == "ON"
    assert pkg["L5_BTC5M_OPEN_QTY"] == st["contracts"]
    arm = AP.arm_set(pkg, {})
    assert arm["L5_BTC5M_STRADDLE_MAX_SIDE_USD"] == st["side_usd"]
    assert json.loads(pkg["L5_PERSISTENT_ENVELOPE"])["taker_allowed"] is False
    assert json.loads(pkg["L5_BTC5M_WINWIN_SEED_PARAMS"])["max_imbalance_shares"] == st["contracts"]
    rows = PRE.self_closing_rows(arm)
    assert [r for r in rows if r["check"].startswith("stage_limits")] == [
        {"check": "stage_limits_consistent", "ok": True, "stage": st["stage"]}]
    lines = AP.approval_summary(pkg)
    assert lines[0].startswith("SIZE-AWARE STAGE %s" % st["stage"])
    assert any(st["exposure_usd"] in ln and "gross exposure" in ln for ln in lines)
    assert any("Taker recovery allowance: %s USD" % st["taker_allowance_usd"] in ln for ln in lines)
    assert any("NOT EVIDENCED: book depth" in ln for ln in lines)
    # the committed package equals a fresh build (limits only; nonces differ)
    here = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "analysis", "l5",
                        "btc5m", "size_aware", "packages", st["stage"], "package.json")
    disk = json.load(open(here))
    assert disk["stage"] == st and disk["validation"] == {"ok": True, "failures": []}
    for k in ("L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD", "L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD", "L5_BTC5M_OPEN_QTY",
              "L5_BTC5M_SIZE_ALL_LIMITS", S.ENV, "L5_BTC5M_OPEN_QTY_STRICT"):
        assert disk["variables"][k] == pkg[k]
    assert "PMUS_Q1_SESSION_ID" not in json.dumps(disk["variables"])
    assert disk["variables"]["L5_PERSISTENT_ENVELOPE"].count("<L5_DEPLOYMENT_ID>") == 1


def test_stage_flags_must_equal_the_table():
    st = S.STAGES["5"]
    with pytest.raises(SystemExit):
        build_stage("5", open_qty="1")                       # quantity differs from the stage
    with pytest.raises(SystemExit):
        build_stage("5", unmatched_usd="3.99")
    with pytest.raises(SystemExit):
        build_stage("5", loss_usd="23")
    with pytest.raises(SystemExit):
        build_stage("5", window_loss_usd_all="3.99", window_loss_usd="2.49")
    with pytest.raises(SystemExit):
        build_stage("5", n=12)
    with pytest.raises(SystemExit):
        build_stage("5", open_qty=None)
    AP.set_stage(None)
    with pytest.raises(SystemExit):                          # today's ceilings refuse the stage-5 figures
        AP.build(T0, "c", "<L5_DEPLOYMENT_ID>", ISSUED, n=6, loss_usd=st["campaign_loss_usd"],
                 window_loss_usd=st["window_loss_usd"], exposure_usd=st["exposure_usd"], maker_only=True)


def test_readiness_refuses_a_five_contract_set_with_one_contract_documents():
    st1, pkg1 = build_stage("1")
    arm1 = AP.arm_set(pkg1, {})
    assert S.readiness_failures(arm1) == []
    # (a) the operator raises only the quantity: refused
    five = dict(arm1, L5_BTC5M_OPEN_QTY="5")
    assert ("stage_limits", "L5_BTC5M_OPEN_QTY", "OPEN_QTY_5_DIFFERS_FROM_STAGE_CONTRACTS_1") \
        in S.readiness_failures(five)
    assert not PRE.self_closing(five)["ok"]
    # (b) quantity AND stage env raised, documents still the 1-contract table: every document refuses
    st5 = S.STAGES["5"]
    five[S.ENV] = json.dumps(st5)
    bad = S.readiness_failures(five)
    assert {k for _, k, _ in bad} == set(S.AUTHORIZING_DOCS)
    assert all(why == "DOCUMENT_STAGE_LIMITS_DIFFER" for _, _, why in bad)
    # (c) a 5-contract quantity without any stage: refused
    plain = {k: v for k, v in arm1.items() if k != S.ENV}
    for name in S.AUTHORIZING_DOCS:
        d = json.loads(plain[name])
        d.pop(S.DOC_FIELD)
        plain[name] = json.dumps(d)
    plain["L5_BTC5M_OPEN_QTY"] = "5"
    assert S.readiness_failures(plain) == [
        ("stage_limits", "L5_BTC5M_OPEN_QTY", "OPEN_QTY_ABOVE_ONE_WITHOUT_STAGE_LIMITS")]
    # (d) one contract without a stage: today's set, no rows at all
    plain["L5_BTC5M_OPEN_QTY"] = "1"
    assert S.readiness_failures(plain) == [] and PRE.stage_rows(plain) == []
    del plain["L5_BTC5M_OPEN_QTY"]
    assert PRE.stage_rows(plain) == [] and S.readiness_failures(plain) == []
    # (e) a document stating a stage the env does not configure: refused
    carried = dict(plain, L5_BTC5M_CAMPAIGN_LOSS_HALT=json.dumps(
        dict(json.loads(plain["L5_BTC5M_CAMPAIGN_LOSS_HALT"]), **{S.DOC_FIELD: st5})))
    assert S.readiness_failures(carried) == [
        ("stage_limits", "L5_BTC5M_CAMPAIGN_LOSS_HALT", "DOCUMENT_STATES_STAGE_NOT_CONFIGURED")]
    # (f) the stage assertion itself catches a 5-contract package whose probe document is the 1-contract one
    st5, pkg5 = build_stage("5")
    mixed = dict(pkg5, L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN=pkg1["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"])
    assert any(k == "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN" and why == "DOCUMENT_LACKS_OR_DIFFERS"
               for _, k, why in AP.stage_failures(mixed))
    assert any(f[0] == "probe_campaign" for f in validate_stage("5", mixed))


def test_package_without_a_stage_is_unchanged():
    AP.set_stage(None)
    pkg = AP.build(T0, "c", "<L5_DEPLOYMENT_ID>", ISSUED, n=12, loss_usd="0.50", maker_only=True)
    assert S.ENV not in pkg and "L5_BTC5M_OPEN_QTY_STRICT" not in pkg
    for name in S.AUTHORIZING_DOCS:
        assert S.DOC_FIELD not in json.loads(pkg[name])
    assert AP.stage_failures(pkg) == [] and AP.approval_summary(pkg) == []
    assert AP.arm_set(pkg, {})["L5_BTC5M_STRADDLE_MAX_SIDE_USD"] == "1.20"
    assert AP.validate(pkg, t0=T0, deployment="<L5_DEPLOYMENT_ID>", issued=ISSUED, n=12, loss_usd="0.50",
                       maker_only=True) == []
    assert (AP.CAMPAIGN_LOSS_CEILING_USD, AP.CAMPAIGN_EXPOSURE_CEILING_USD, AP.MAX_WINDOW_LOSS_CEILING_USD,
            AP.MAX_UNMATCHED_CEILING_USD, AP.SIDE_CAP_USD, AP.DAILY_LOSS_CEILING_USD) \
        == ("2.00", "2.00", "0.50", "0.40", "1.20", "5.00")


def test_stage_1_accumulation_package_six_windows_validates_and_arms_every_window():
    """Patient one-contract package: accumulation over exactly the stage's 6 windows; the accumulation
    document hash covers the stage table, so the lane's arm is ACCUMULATION in every window."""
    st, pkg = build_stage("1", accumulation=True, accumulation_all=True, dynamic_accum=True)
    assert validate_stage("1", pkg, accumulation=True) == []
    assert AP.stage_failures(pkg) == []
    doc = json.loads(pkg["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"])
    assert len(doc["markets"]) == 6 and doc[S.DOC_FIELD] == st
    from src import l5_behaviour_probe as P
    env = {P.ACCUMULATION_ENV: P.ACCUMULATION_MODE_ALL, P.CAMPAIGN_DOC_ENV: pkg[P.CAMPAIGN_DOC_ENV],
           P.ACCUMULATION_DOC_SHA256_ENV: pkg[P.ACCUMULATION_DOC_SHA256_ENV]}
    assert [P.accumulation_arm(m, {"ok": True, "market": m}, env=env)["arm"] for m in doc["markets"]] \
        == ["ACCUMULATION"] * 6
