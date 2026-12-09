"""PMUS_RN1_ADAPTIVE_SIZE (default OFF): 2-5 contract sizing of openings,
extensions and ladder levels by conservative trading EV at the FINAL
quantity; reward share only breaks ties / picks a larger EV-positive size;
stale reward inputs fall back to 2; every cap is tested at the final size."""
from decimal import Decimal as D

from src import pmus_directional_alloc as DA
from src import pmus_rn1_adaptive_size as AS
from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from tests.test_pmus_enabled_mode_safety import en, quotes  # noqa: F401
from tests.test_pmus_sports_continuous_controller import SLUG

BAND = DA.probability(D("0.50"), D("0.49"), D("0.51"), source="intl")
PER = {"df": 0.5, "targetSize": 6.0, "maxSpread": None,
       "pool_rate_usd_s": 0.001}
BOOK = {"bids": [{"px": {"value": "0.40"}, "qty": "4"}],
        "offers": [{"px": {"value": "0.60"}, "qty": "50"}]}


def _mk(y="0", n="0", cy="0", cn="0"):
    return {"pos": {"YES": D(y), "NO": D(n)},
            "cost": {"YES": D(cy), "NO": D(cn)}, "orders": {}}


def _prep(e, monkeypatch, per=PER, book=BOOK, other=("0", "0")):
    monkeypatch.setattr(e, "rn1_reward", lambda s: per)
    monkeypatch.setattr(e, "_rn1_book", lambda s: book)
    monkeypatch.setattr(e, "_rn1_mature_own",
                        lambda mk, now: {"YES": {}, "NO": {}})
    monkeypatch.setattr(e, "rn1_campaign_exposure",
                        lambda exclude=None: {"spend": D(other[0]),
                                              "unmatched": D(other[1])})
    monkeypatch.setattr(M, "rn1_reward_cal", lambda s, p=None: 1.0)
    monkeypatch.setattr(M, "RN1_LIVE_QTY", D("5"))   # the clip allows 5
    for k, v in (("PER_MARKET_USD", "12"), ("RESIDUAL_CAP_USD", "10"),
                 ("TOTAL_SPEND_USD", "60"), ("TOTAL_UNMATCHED_USD", "10")):
        monkeypatch.setattr(R, k, D(v))


# ------------------------------------------------------------ pure chooser
def test_reward_never_rescues_negative_ev():
    ev = {2: D("0.02"), 3: D("0.01"), 4: D("-0.01"), 5: D("-0.05")}
    got = AS.choose([2, 3, 4, 5], 2, ev.get, lambda q: True,
                    lambda q: 100.0 * q)
    assert got["qty"] == D(2)            # 3 has negative marginal EV
    assert not [r for r in got["rows"] if r["qty"] >= 4 and r["eligible"]]


def test_reward_breaks_ties_to_larger_size():
    ev = {2: D("0.04"), 3: D("0.04"), 4: D("0.04"), 5: D("0.03")}
    rw = {2: 0.1, 3: 0.1, 4: 0.5, 5: 9.0}
    got = AS.choose([2, 3, 4, 5], 2, ev.get, lambda q: True, rw.get)
    assert got["qty"] == D(4)            # 5 lowers trading EV: not reward's
    rw2 = {2: 0.1, 3: 0.1, 4: 0.1, 5: 9.0}
    assert AS.choose([2, 3, 4, 5], 2, ev.get, lambda q: True,
                     rw2.get)["qty"] == D(4)


def test_stale_reward_falls_back_to_two():
    ev = {q: D("0.01") * q for q in (2, 3, 4, 5)}
    got = AS.choose([2, 3, 4, 5], 2, ev.get, lambda q: True,
                    lambda q: None)
    assert got["qty"] == D(2) and got["why"] == "reward_inputs_stale"


def test_no_positive_size_keeps_base():
    got = AS.choose([2, 3], 2, lambda q: D("-0.01"), lambda q: True,
                    lambda q: 1.0)
    assert got["qty"] == D(2) and got["why"] == "no_ev_positive_size"


# ------------------------------------------------------------ engine sizing
def test_flat_band_takes_largest_fitting_size(en, monkeypatch):
    e, _v, _ = en
    _prep(e, monkeypatch)
    monkeypatch.setattr(M, "RN1_ADAPTIVE_EDGE", False)
    got = e.rn1_adaptive_size(SLUG, _mk(), "YES", D("0.40"), D("0.01"),
                              BAND, 0, [], D(2))
    assert got["qty"] == D(5)            # (0.49-0.40-0.02) x q, all fits
    assert "_tf_last" not in _mk()


def test_inventory_marginal_ev_shrinks_size(en, monkeypatch):
    e, _v, _ = en
    _prep(e, monkeypatch)
    monkeypatch.setattr(M, "RN1_ADAPTIVE_EDGE", True)
    monkeypatch.setattr(M, "RN1_AE_INV_USD", D("0.004"))
    flat = e.rn1_adaptive_size(SLUG, _mk(), "YES", D("0.44"), D("0.01"),
                               BAND, 0, [], D(2))["qty"]
    # after (partial) fills left 6 unpaired YES the inventory term
    # grows: the next same-side extension is smaller
    HEAVY = e.rn1_adaptive_size(SLUG, _mk("6", "0", "2.64"), "YES",
                                D("0.44"), D("0.01"), BAND, 0, [],
                                D(2))
    heavy = HEAVY["qty"]
    assert flat == D(4) and heavy == D(2)    # 5 / 3 lower EV


def test_cap_enforced_at_final_qty(en, monkeypatch):
    e, _v, _ = en
    _prep(e, monkeypatch)
    monkeypatch.setattr(M, "RN1_ADAPTIVE_EDGE", False)
    z = {"YES": D(0), "NO": D(0)}
    s3 = R.committed(z, z, [("YES", D("0.40"), D(3), False)])["spend"]
    monkeypatch.setattr(R, "PER_MARKET_USD", s3)     # 3 fits, 4 does not
    got = e.rn1_adaptive_size(SLUG, _mk(), "YES", D("0.40"), D("0.01"),
                              BAND, 0, [], D(2))
    assert got["qty"] == D(3)
    c = R.committed(_mk()["pos"], _mk()["cost"],
                    [("YES", D("0.40"), got["qty"], False)])
    assert c["spend"] <= s3


def test_simultaneous_reservations_count_other_side_and_campaign(
        en, monkeypatch):
    e, _v, _ = en
    z = {"YES": D(0), "NO": D(0)}
    planned = [("NO", D("0.30"), D(2), False)]
    u3 = R.committed(z, z, planned + [("YES", D("0.40"), D(3),
                                       False)])["unmatched"]
    u4 = R.committed(z, z, planned + [("YES", D("0.40"), D(4),
                                       False)])["unmatched"]
    assert u4 > u3
    # another market already reserves all but u3 of the campaign unpaired
    _prep(e, monkeypatch, other=("0", str(D("10") - u3)))
    monkeypatch.setattr(M, "RN1_ADAPTIVE_EDGE", False)
    got = e.rn1_adaptive_size(SLUG, _mk(), "YES", D("0.40"), D("0.01"),
                              BAND, 0, planned, D(2))
    assert got["qty"] == D(3)


def test_stale_reward_inputs_engine_fallback(en, monkeypatch):
    e, _v, _ = en
    _prep(e, monkeypatch, per=None)
    monkeypatch.setattr(M, "RN1_ADAPTIVE_EDGE", False)
    got = e.rn1_adaptive_size(SLUG, _mk(), "YES", D("0.40"), D("0.01"),
                              BAND, 0, [], D(2))
    assert got["qty"] == D(2) and got["why"] == "reward_inputs_stale"
    _prep(e, monkeypatch, book={})
    assert e.rn1_adaptive_size(SLUG, _mk(), "YES", D("0.40"), D("0.01"),
                               BAND, 0, [], D(2))["qty"] == D(2)


def test_no_fair_keeps_base(en, monkeypatch):
    e, _v, _ = en
    _prep(e, monkeypatch)
    got = e.rn1_adaptive_size(SLUG, _mk(), "YES", D("0.40"), D("0.01"),
                              None, 0, [], D(2))
    assert got["qty"] == D(2)


def test_ladder_flag_off_parity_and_on_sizes(en, monkeypatch):
    e, _v, _ = en
    _prep(e, monkeypatch)
    monkeypatch.setattr(M, "RN1_ADAPTIVE_EDGE", False)
    monkeypatch.setattr(M, "RN1_LADDER_LEVELS", 3)
    mk = _mk()
    want = {"YES": {"px": D("0.44"), "qty": D(2), "role": "open"},
            "NO": None}
    off = e.rn1_ladder(SLUG, mk, want, D("0.01"), clip=D(2))
    off2 = e.rn1_ladder(SLUG, mk, want, D("0.01"), clip=D(2), as_prob=None)
    assert off == off2 and all(l_["qty"] == D(2) for l_ in off)
    on = e.rn1_ladder(SLUG, mk, want, D("0.01"), clip=D(2), as_prob=BAND)
    assert [l_["px"] for l_ in on] == [l_["px"] for l_ in off]
    assert all(D(2) <= l_["qty"] <= D(5) for l_ in on)
    assert any(l_["qty"] > D(2) for l_ in on)


def test_size_never_above_final_gate_clip(en, monkeypatch):
    """29 Nov stress: with the clip at 2 every 3-5 lot was refused by the
    final gate (size_above_maximum) and the opening was lost."""
    e, _v, _ = en
    _prep(e, monkeypatch)
    monkeypatch.setattr(M, "RN1_ADAPTIVE_EDGE", False)
    monkeypatch.setattr(M, "RN1_LIVE_QTY", D("3"))
    got = e.rn1_adaptive_size(SLUG, _mk(), "YES", D("0.40"), D("0.01"),
                              BAND, 0, [], D(2))
    assert got["qty"] == D(3)
    assert e.final_gate(SLUG, "YES", D("0.40"), got["qty"], "rn1_open") \
        is None or "size_above" not in str(e.final_gate(
            SLUG, "YES", D("0.40"), got["qty"], "rn1_open"))
    assert [r["fits"] for r in got["rows"]] == [True, True, False, False]


def test_flag_default_off():
    assert M.RN1_ADAPTIVE_SIZE is False
