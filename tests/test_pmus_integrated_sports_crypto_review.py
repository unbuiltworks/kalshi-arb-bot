"""Integrated sports + crypto tree: independent review (29 Nov 2026).

Two questions, answered by tests only (no network, no orders):

1. CRYPTO OFF (every PMUS_CRYPTO_* flag unset, the shipped default): the
   shared code paths of the sports controller behave exactly as the sports
   four-market candidate did -- nothing of the crypto lane is created,
   started, counted or consulted.
2. CRYPTO ON (reward-aware mode, disarmed and armed-in-test): the lane
   cannot spend or bypass the sports per-market / campaign caps, its worst
   case sits inside the shared loss room after the sports stop, every
   account-wide stop (safety latch, submission lock, emergency halt) stops
   BOTH lanes, it can never send a taker / non-post-only order, and it
   cannot arm without its own key and a signed approval that repeats the
   reward_aware block.
"""
import inspect
import types
import json
import time
from decimal import Decimal as D

import pytest

from src import pmus_crypto_rewards as CR
from src import pmus_rn1_replica as RN1
from src import pmus_sports_two_sided as M
from tests.test_pmus_crypto_rewards import approval
from tests.test_pmus_crypto_reward_aware import (  # noqa: F401  (fixtures)
    _leave_no_registry_rows_behind, conc, ra, ra_arm, sel)
from tests.test_pmus_sports_two_sided import FakeVenue

SPORT = "aec-nba-aaa-bbb-2026-11-29"
SPORT2 = "aec-nhl-ccc-ddd-2026-11-29"


def logs(monkeypatch):
    out = []
    real = M.log

    def spy(kind, **kw):
        out.append((kind, kw))
        return real(kind, **kw)
    monkeypatch.setattr(M, "log", spy)
    return out


def reasons(out, kind):
    return [kw.get("reason") or kw.get("why") for k, kw in out if k == kind]


# =====================================================================
# 1. crypto OFF: the sports controller is as it was
# =====================================================================

def test_every_crypto_switch_reads_off_by_default():
    assert CR.ON is False and CR.RA_ON is False
    assert CR.RA_PROBE is False and CR.RA_CONCENTRATE is False
    assert CR.arm_state(time.time()) == {"armed": False, "why": "crypto_off"}
    assert CR.combined_cap() is None and CR.ra_cfg() is None


def test_off_the_clip_is_the_sports_clip_for_every_stage_and_slug(tmp_path):
    e = M.Engine(FakeVenue(), M.Book(tmp_path / "s.json"))
    base = D(str(M.rn1_max_clip()))
    for slug in (SPORT, "cpceth-eth-updown-1d-2026-11-29-2200z",
                 "cpc-btc-updown-1d-2026-11-29-2200z"):
        for stage in ("rn1_open", "rn1_extend", "two_sided_open",
                      "two_sided_complete", "crypto_open", "crypto_complete",
                      None):
            assert e.order_clip(slug, stage) == base
    assert e.crypto_clip() == base


def test_off_a_sports_engine_never_creates_or_reads_the_crypto_lane(
        tmp_path, monkeypatch):
    """No feed object, no feed thread, no crypto state in the book, no
    crypto pass, no combined-ceiling refusal: a sports-only process is not
    changed by carrying the lane's code."""
    v = FakeVenue()
    e = M.Engine(v, M.Book(tmp_path / "s.json"))
    monkeypatch.setattr(e, "_crypto_pass",
                        lambda *a, **k: pytest.fail("crypto pass"))
    monkeypatch.setattr(e, "_crypto_feed",
                        lambda *a, **k: pytest.fail("crypto feed"))
    monkeypatch.setattr(e, "crypto_place_block",
                        lambda *a, **k: pytest.fail("crypto choke point"))
    e.b.m(SPORT)
    e.select_crypto(v.account())
    e.step_market(SPORT)
    e.depth_block(SPORT, "YES")
    e.crypto_meter([], e.b.d["markets"], venue_net={})
    e.crypto_reward_credits({"ok": True, "rows_all": []})
    assert e.crypto_status() == {"on": False}
    assert e.combined_block(D("0.5"), D("2")) is None
    assert e.sports_active() == e.active() == [SPORT]
    assert "_cfeed" not in e.__dict__ and "_ctape" not in e.__dict__
    assert "crypto" not in e.b.d
    assert not hasattr(e, "_crypto_meter")


def test_off_the_sports_slate_is_only_the_sports_slate(monkeypatch):
    """live_sports() returns exactly the sports read; no crypto discovery
    request is made on the sports path, whatever the legacy prefix says."""
    for prefixes in ((), ("cpcsol-sol-updown-1d-",)):
        monkeypatch.setattr(M, "CRYPTO_PREFIXES", prefixes)
        monkeypatch.setattr(M, "LIVE_EVENTS_TTL_S", 0.0)
        v = M.Venue.__new__(M.Venue)
        v.states = {}
        slate = [{"slug": SPORT}, {"slug": SPORT2}]
        v._live_sports = lambda: list(slate)
        v.gget = lambda path: pytest.fail("gateway read: " + path)
        assert v.live_sports() == slate
        assert not hasattr(v, "crypto_targets")


def test_off_sports_figures_equal_the_all_lane_figures(tmp_path):
    """With no crypto market in the book the sports-only figures and the
    account-level ones are the same numbers (so every place that now reads
    one or the other is unchanged for a sports-only book)."""
    e = M.Engine(FakeVenue(), M.Book(tmp_path / "s.json"))
    a, b = e.b.m(SPORT), e.b.m(SPORT2)
    a["pos"], a["cost"] = {"YES": "2", "NO": "0"}, {"YES": "0.9", "NO": "0"}
    b["pos"], b["cost"] = {"YES": "2", "NO": "2"}, {"YES": "0.9", "NO": "1"}
    b["orders"]["o1"] = {"side": "YES", "px": "0.45", "qty": "2",
                         "filled": "0", "open": True, "stage": "rn1_open"}
    assert e.b.total_unmatched() == e.b.total_unmatched_all() == D("0.9")
    assert e.sports_active() == e.active()
    assert e.slots_used() == 1
    ce = e.combined_exposure()
    assert ce["crypto_usd"] == 0 and ce["total_usd"] == ce["sports_usd"] \
        == e.own_exposure_usd() == D("1.8")
    assert e.guard_tracked()[:2] == [SPORT, SPORT2]


def test_account_risk_counts_every_lanes_new_unpaired_fills(tmp_path,
                                                            monkeypatch):
    """Review finding (fixed): the account-risk verdict's "added since the
    ledger snapshot" figure read the SPORTS-only unpaired cost, so a crypto
    fill the ledger had not booked yet was missing from the account's loss
    capacity. It is an account-level figure: every lane counts. A book with
    no crypto market gives the same number as before."""
    monkeypatch.setattr(M, "ACCOUNT_RISK_ON", True)
    monkeypatch.setattr(M, "ACCOUNT_RISK_RESTING_IN_LEDGER", False)
    e = M.Engine(FakeVenue(), M.Book(tmp_path / "s.json"))
    seen = []
    monkeypatch.setattr(e, "_own_added_since",
                        lambda x: seen.append(D(x)) or D(0))
    a = e.b.m(SPORT)
    a["pos"], a["cost"] = {"YES": "2", "NO": "0"}, {"YES": "0.9", "NO": "0"}
    e.account_risk(fresh=True)
    assert seen[-1] == e.b.total_unmatched() == D("0.9")     # sports only
    c = e.b.m("cpceth-eth-updown-1d-2026-11-29-2200z")
    c["lane"] = CR.LANE
    c["pos"], c["cost"] = {"YES": "0", "NO": "4"}, {"YES": "0", "NO": "2.0"}
    e.account_risk(fresh=True)
    assert e.b.total_unmatched() == D("0.9")        # sports caps: unchanged
    assert seen[-1] == D("2.9")                     # the account: both


# =====================================================================
# 2. crypto ON: sports stays safe
# =====================================================================

def test_on_but_disarmed_nothing_is_sent_and_sports_limits_are_untouched(
        ra, monkeypatch):
    e, v = ra
    monkeypatch.delenv(CR.ARM_ENV)
    out = logs(monkeypatch)
    sel(e, v)
    for s in (v.eth, v.sol, v.xrp):
        e.step_market(s)
    assert not v.orders
    e.place(v.eth, "YES", D("0.47"), D("2"), "crypto_open")
    assert not v.orders
    assert reasons(out, "place_refused_crypto") == ["disarmed:not_armed"]
    assert e.order_clip(SPORT, "rn1_open") == D("2")
    assert e.slots_used() == 0 and e.sports_active() == []
    assert e.b.total_unmatched() == 0
    assert e.rn1_campaign_exposure() == {"spend": D(0), "unmatched": D(0)}


@pytest.mark.parametrize("breakage,why", [
    ("no_key", "not_armed"),
    ("no_approval", "no_approval"),
    ("unsigned", "approval_unsigned"),
    ("other_release", "approval_release_mismatch"),
    ("taker_true", "approval_taker_must_be_false"),
    ("no_ra_block", "approval_mismatch:reward_aware"),
    ("ra_block_other_clip", "approval_mismatch:reward_aware"),
    ("ra_block_no_probe", "approval_mismatch:reward_aware"),
    ("no_combined_cap", "approval_mismatch:combined_max_exposure_usd"),
])
def test_the_lane_cannot_arm_without_key_and_signed_reward_aware_approval(
        ra, monkeypatch, breakage, why):
    """Each missing or altered piece leaves the lane disarmed, the loop
    places nothing and the placement choke point refuses a direct order."""
    e, v = ra
    assert CR.arm_state(time.time())["armed"]            # the fixture arms
    good = approval()
    assert good["reward_aware"] == CR.ra_cfg() and good["reward_aware"]
    if breakage == "no_key":
        monkeypatch.delenv(CR.ARM_ENV)
    elif breakage == "no_approval":
        monkeypatch.delenv(CR.APPROVAL_ENV)
    elif breakage == "unsigned":
        ra_arm(monkeypatch, approved_by="")
    elif breakage == "other_release":
        ra_arm(monkeypatch, release_sha="f" * 12)
    elif breakage == "taker_true":
        ra_arm(monkeypatch, taker=True)
    elif breakage == "no_ra_block":
        ra_arm(monkeypatch, reward_aware=None)
    elif breakage == "ra_block_other_clip":
        ra_arm(monkeypatch, reward_aware={**good["reward_aware"],
                                          "clip": "99"})
    elif breakage == "ra_block_no_probe":
        ra_arm(monkeypatch, reward_aware={**good["reward_aware"],
                                          "probe": False})
    elif breakage == "no_combined_cap":
        monkeypatch.delenv(CR.COMBINED_CAP_ENV)
    st = CR.arm_state(time.time())
    assert st == {"armed": False, "why": why}
    out = logs(monkeypatch)
    sel(e, v)
    e.step_market(v.eth)
    e.place(v.eth, "YES", D("0.47"), D("2"), "crypto_open")
    e.place(v.eth, "NO", D("0.49"), D("2"), "crypto_complete")
    assert not v.orders
    assert all(str(r).startswith("disarmed:" + why)
               for r in reasons(out, "place_refused_crypto"))
    assert len(reasons(out, "place_refused_crypto")) == 2


def test_the_reward_aware_block_the_approval_repeats_names_the_settings():
    """The signed block is the running configuration itself (so a change of
    any setting disarms): it exists only with the mode on."""
    assert CR.ra_cfg() is None
    assert "reward_aware" in CR.approval_template()


def test_crypto_never_sends_a_taker_or_non_post_only_order(conc,
                                                           monkeypatch):
    """Whatever the stage and even with the sports taker switch on, an
    order that is not post-only never leaves for a crypto market; and no
    other lane's stage reaches one."""
    e, v = conc
    monkeypatch.setattr(M, "ALLOW_TAKER", True)
    sel(e, v)
    e.step_market(v.eth)
    resting = dict(v.orders)
    assert len(resting) == 2
    sent = []
    real = v.place

    def spy(slug, side, px, qty, stage, post_only=True):
        sent.append((slug, stage, post_only))
        return real(slug, side, px, qty, stage, post_only)
    monkeypatch.setattr(v, "place", spy)
    out = logs(monkeypatch)
    mk = e.b.m(v.eth)
    mk["pos"], mk["cost"] = {"YES": "4", "NO": "0"}, {"YES": "1.88", "NO": "0"}
    for stage in ("crypto_open", "crypto_complete", "two_sided_complete",
                  "two_sided_complete_taker", "two_sided_exit", "rn1_open",
                  "rn1_extend", "rn1_complete"):
        for post_only in (False, True):
            if stage in CR.STAGES and post_only:
                continue                    # the lane's own maker orders
            e.place(v.eth, "NO", D("0.40"), D("2"), stage,
                    post_only=post_only)
    assert sent == [] and v.orders == resting
    got = reasons(out, "place_refused_crypto")
    assert got.count("taker_not_authorized") == 2
    assert got.count("other_lane_stage_on_crypto_market") == 12
    # the gate behind the choke point says the same for a crypto stage
    monkeypatch.setattr(M, "ALLOW_TAKER", False)
    for stage in CR.STAGES:
        assert e.final_gate(v.eth, "NO", D("0.40"), D("2"), stage,
                            post_only=False) == "taker_not_authorized"
    # and the lane's own code never asks for anything but the default
    for fn in (M.Engine._crypto_step, M.Engine._crypto_pass_inner,
               M.Engine.select_crypto):
        assert "post_only=False" not in inspect.getsource(fn)
    assert "post_only=False" not in inspect.getsource(CR)


def test_a_crypto_stage_cannot_be_used_on_a_sports_market(conc,
                                                          monkeypatch):
    """The larger crypto clip belongs to crypto stages ON crypto markets
    only: the stage name alone buys nothing on a sports market."""
    e, v = conc
    assert e.crypto_clip() == D("4") and M.rn1_max_clip() == D("2")
    out = logs(monkeypatch)
    for stage in CR.STAGES:
        assert e.order_clip(SPORT, stage) == D("2")
        e.place(SPORT, "YES", D("0.45"), D("4"), stage)
        assert e.final_gate(SPORT, "YES", D("0.45"), D("4"), stage) == \
            "size_above_maximum:4>2"
    assert not v.orders
    assert reasons(out, "place_refused_crypto") == ["not_a_pilot_market"] * 2
    # ... nor on BTC or any crypto market outside the pilot assets
    assert e.order_clip(v.btc, "crypto_open") == D("2")
    assert e.final_gate(SPORT, "YES", D("0.45"), D("3"), "rn1_open") == \
        "size_above_maximum:3>2"
    assert e.final_gate(SPORT, "YES", D("0.45"), D("2"), "rn1_open") is None


def _sports_resting(e, slug=SPORT, qty="2", px="0.45", stage="rn1_open"):
    mk = e.b.m(slug)
    mk["orders"]["s-" + slug] = {"side": "YES", "px": px, "qty": qty,
                                 "filled": "0", "open": True, "stage": stage,
                                 "placed_at": time.time()}
    return mk


def test_the_latch_holds_each_lane_to_its_own_clip(conc):
    """Crypto resting at its (larger, cap-validated) clip trips nothing; a
    sports order one contract over the sports clip trips the latch; a
    crypto order over the crypto clip trips it too."""
    e, v = conc
    sel(e, v)
    e.step_market(v.eth)
    assert sorted(o["qty"] for o in v.live(v.eth).values()) == [D("4")] * 2
    _sports_resting(e, qty="2")
    e.safety_check(v.account())
    assert e.safety_latch() is None
    oid = next(iter(e.b.m(v.eth)["orders"]))
    e.b.m(v.eth)["orders"][oid]["qty"] = "5"
    e.safety_check(v.account())
    assert e.safety_latch()["why"] == "order_qty_exceeds_clip"
    e.b.d["safety_latch"] = None
    e.b.m(v.eth)["orders"][oid]["qty"] = "4"
    _sports_resting(e, qty="3")
    e.safety_check(v.account())
    lt = e.safety_latch()
    assert lt["why"] == "order_qty_exceeds_clip"


@pytest.mark.parametrize("stop", ["safety_latch", "submission_lock",
                                  "emergency_halt"])
def test_each_account_wide_stop_stops_both_lanes(conc, monkeypatch, stop):
    """Safety latch, submission lock = 1 and the emergency halt: a new
    order of EITHER lane is refused at the one placement choke point, by
    the same line of code."""
    e, v = conc
    monkeypatch.setattr(e, "depth_block", lambda *a, **k: None)
    monkeypatch.setattr(e, "scope_block", lambda *a, **k: None)
    monkeypatch.setattr(e, "account_fresh", lambda: True)
    sel(e, v)
    e.feed_sync()
    # not vacuous: with no stop, both lanes' orders are sent
    e.place(SPORT, "YES", D("0.45"), D("2"), "rn1_open")
    e.place(v.eth, "YES", D("0.47"), D("4"), "crypto_open")
    assert sorted(o["stage"] for o in v.orders.values()) == \
        ["crypto_open", "rn1_open"]
    n = len(v.orders)
    out = logs(monkeypatch)
    if stop == "safety_latch":
        e.latch("review_test")
        kind = "place_refused_safety_latch"
    elif stop == "submission_lock":
        monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "1")
        kind = "place_refused_submission_lock"
    else:
        monkeypatch.setattr(e, "shared_halt", lambda: "HALT")
        kind = "place_refused_shared_halt"
    e.place(SPORT2, "YES", D("0.45"), D("2"), "rn1_open")
    e.place(v.sol, "YES", D("0.47"), D("4"), "crypto_open")
    e.place(v.eth, "NO", D("0.49"), D("4"), "crypto_open")
    assert len(v.orders) == n
    kinds = [k for k, _kw in out if k.startswith("place_refused")]
    assert kinds[0] == kind                       # the sports order
    assert len(kinds) == 3
    if stop == "safety_latch":
        assert kinds == [kind] * 3                # before any lane's gate
    else:
        # the crypto lane refuses even earlier, for the same reason
        assert [kw["reason"] for k, kw in out
                if k == "place_refused_crypto"] == [
            "submission_lock" if stop == "submission_lock"
            else "shared_halt"] * 2
    # and the loop itself places nothing new in the lane
    e.step_market(v.sol)
    assert len(v.orders) == n


def test_crypto_inventory_and_orders_never_enter_the_sports_caps(conc):
    """A crypto market's spend, lone leg and resting bids are in none of
    the sports per-market / campaign figures (so they cannot use them up),
    while the account-level figures count both lanes."""
    e, v = conc
    sel(e, v)
    e.step_market(v.eth)
    yes = next(k for k, o in v.live(v.eth).items() if o["side"] == "YES")
    v.fill(yes)
    e.step_market(v.eth)
    mk = e.b.m(v.eth)
    assert D(mk["pos"]["YES"]) == 4 and D(mk["cost"]["YES"]) > 0
    assert e.b.total_unmatched() == 0
    assert e.b.total_unmatched_all() == D(mk["cost"]["YES"])
    assert e.b.committed_excluding(SPORT) == 0
    assert e.rn1_campaign_exposure() == {"spend": D(0), "unmatched": D(0)}
    assert e.slots_used() == 0 and not e.full()
    assert e.rewarded_active() == 0
    assert all(not CR.is_crypto(s) for s in e.guard_tracked())
    e.safety_check(v.account())
    assert e.safety_latch() is None            # no sports cap "breached"
    # the same sports order is allowed with and without the crypto book
    assert e.final_gate(SPORT, "YES", D("0.45"), D("2"), "rn1_open") is None
    ce = e.combined_exposure()
    assert ce["sports_usd"] == 0 and ce["crypto_usd"] > 0
    assert e.own_exposure_usd() >= ce["crypto_usd"] - D("0.000001")


def test_a_crypto_order_is_itself_held_to_the_existing_order_caps(conc,
                                                                  monkeypatch):
    """Not a bypass either: every crypto order passes the same final gate,
    so one crypto market can never hold more than the account's per-market
    spend / unpaired caps, nor price a pair above the pair cap."""
    e, v = conc
    sel(e, v)
    mk = e.b.m(v.eth)
    mk["pos"], mk["cost"] = {"YES": "12", "NO": "12"}, \
        {"YES": "5.6", "NO": "5.8"}                     # $11.40 spent
    assert str(e.final_gate(v.eth, "YES", D("0.47"), D("4"),
                            "crypto_open")).startswith("per_market_spend:")
    mk["pos"], mk["cost"] = {"YES": "4", "NO": "0"}, {"YES": "1.88", "NO": "0"}
    assert str(e.final_gate(v.eth, "YES", D("0.47"), D("4"),
                            "crypto_open")).startswith("per_market_unpaired:")
    assert str(e.final_gate(v.eth, "NO", D("0.60"), D("4"),
                            "crypto_complete")).startswith(
                                "pair_cost_above_cap:")
    # the campaign ceiling: sports spend already at the cap leaves no room
    monkeypatch.setattr(e, "rn1_campaign_exposure",
                        lambda exclude=None: {"spend": D(str(
                            RN1.TOTAL_SPEND_USD)), "unmatched": D(0)})
    mk["pos"], mk["cost"] = {"YES": "0", "NO": "0"}, {"YES": "0", "NO": "0"}
    assert str(e.final_gate(v.eth, "YES", D("0.47"), D("4"),
                            "crypto_open")).startswith("campaign_spend:")


def test_the_sports_campaign_stop_binds_crypto_openings_not_completions(
        conc, monkeypatch):
    e, v = conc
    sel(e, v)
    monkeypatch.setattr(M, "PILOT_LOSS_USD", 6.5)
    monkeypatch.setattr(e, "pilot_block", lambda: "pilot_loss_stop")
    assert e.final_gate(v.eth, "YES", D("0.47"), D("4"), "crypto_open") == \
        "campaign_loss_stop:pilot_loss_stop"
    assert e.final_gate(SPORT, "YES", D("0.45"), D("2"), "rn1_open") == \
        "campaign_loss_stop:pilot_loss_stop"
    mk = e.b.m(v.eth)
    mk["pos"], mk["cost"] = {"YES": "4", "NO": "0"}, {"YES": "1.88", "NO": "0"}
    assert e.final_gate(v.eth, "NO", D("0.49"), D("4"),
                        "crypto_complete") is None


def test_crypto_resting_bids_can_only_tighten_the_sports_campaign_stop(
        conc, monkeypatch):
    """Review note (behaviour pinned, not changed): the campaign stop
    "counting resting bids" sums the worst case of EVERY resting bid in the
    book, crypto included. So crypto bids resting beside sports take
    headroom from the sports stop -- the safe direction (the stop trips
    earlier, never later), but it means the sports stop is NOT reserved for
    sports alone while crypto rests. Removing the crypto bids never makes a
    sports order less allowed."""
    e, v = conc
    monkeypatch.setattr(M, "PILOT_LOSS_USD", 6.5)
    monkeypatch.setattr(e, "pilot_block", lambda: None)
    assert M.RN1_LOSS_STOP_COUNTS_RESTING
    e.since = None
    # a sports campaign market already $4.60 down in the worst case
    sp = _sports_resting(e, SPORT2, qty="2", px="0.45")
    sp["orders"]["s-" + SPORT2]["open"] = False
    sp["pos"], sp["cost"] = {"YES": "10", "NO": "0"}, {"YES": "4.6", "NO": "0"}
    without = e.own_resting_worst()
    assert without == 0
    assert e.final_gate(SPORT, "YES", D("0.45"), D("2"), "rn1_open") is None
    # crypto rests 4 a side (worst lone leg 4 x 0.49 = $1.96)
    sel(e, v)
    cm = e.b.m(v.eth)
    for i, (sd, px) in enumerate((("YES", "0.47"), ("NO", "0.49"))):
        cm["orders"]["c%d" % i] = {"side": sd, "px": px, "qty": "4",
                                   "filled": "0", "open": True,
                                   "stage": "crypto_open",
                                   "placed_at": time.time()}
    with_crypto = e.own_resting_worst()
    assert with_crypto == D("1.96") >= without
    got = e.final_gate(SPORT, "YES", D("0.45"), D("2"), "rn1_open")
    assert str(got).startswith("campaign_loss_stop_with_resting:")
    # -4.60 held, -1.96 crypto resting, -0.90 this bid = -7.46 <= -6.50
    for o in cm["orders"].values():
        o["open"] = False
    assert e.final_gate(SPORT, "YES", D("0.45"), D("2"), "rn1_open") is None


def _crypto_worst(e):
    """The lane's true worst case from the book: every unpaired contract
    worthless, plus the dearest way each market's resting OPENING bids can
    add to what is unpaired (RN1.committed over every fill combination)."""
    tot = D(0)
    for s_, mk in CR.lane_markets(e.b.d["markets"]).items():
        if mk.get("settle_px") is not None:
            continue
        rest = [(o["side"], o["px"], D(str(o["qty"])) - D(str(
            o.get("filled") or "0")), False)
            for o in mk["orders"].values() if o.get("open")]
        tot += RN1.committed(mk["pos"], mk["cost"], rest)["unmatched"]
    return tot


@pytest.mark.parametrize("room,stop", [("7.24", 6.5), ("9.50", 6.5),
                                       ("10.00", 6.5), ("13.50", 6.5),
                                       ("6.00", 6.5), ("100", 6.5)])
def test_combined_worst_case_stays_inside_the_shared_loss_room(
        conc, monkeypatch, room, stop):
    """sports stop + crypto worst case <= the account's published loss
    room, through selection, quoting, fills, completions and extensions on
    all three markets. The crypto lane is sized from (room - sports stop);
    with nothing left it rests nothing."""
    e, v = conc
    monkeypatch.setattr(M, "PILOT_LOSS_USD", stop)
    monkeypatch.setattr(e, "pilot_block", lambda: None)
    monkeypatch.setattr(M, "RN1_LOSS_STOP_COUNTS_RESTING", False)
    e.account_risk = lambda fresh=False: {"ok": True, "lane_cap_usd": "1000",
                                          "loss_room_usd": room}
    left = max(D(0), D(room) - D(str(stop)))
    assert e.crypto_shared_room() == left
    sel(e, v)
    peak = D(0)

    def check():
        nonlocal peak
        w = _crypto_worst(e)
        peak = max(peak, w)
        assert w <= left + D("0.000001"), (w, left)
        assert D(str(stop)) + w <= D(room) + D("0.000001") or left == 0
        assert w <= CR.LOSS_STOP_USD
    for rnd in range(6):
        for s in (v.eth, v.sol, v.xrp):
            e.step_market(s)
            check()
        opens = [(k, o) for k, o in v.live().items()]
        if opens:
            k, _o = opens[rnd % len(opens)]
            v.fill(k)
        for s in (v.eth, v.sol, v.xrp):
            e.step_market(s)
            check()
    if left < D("0.30"):                       # not one contract at PX_MIN
        assert not v.orders and peak == 0
    if left >= D("2.80"):                      # one full clip fits
        assert v.orders and peak > 0


def test_no_readable_room_means_no_crypto_order(conc, monkeypatch):
    e, v = conc
    monkeypatch.setattr(M, "PILOT_LOSS_USD", 6.5)
    sel(e, v)
    for verdict in ({"ok": False}, {"ok": True, "loss_room_usd": None},
                    {"ok": True, "loss_room_usd": "NaN"},
                    {"ok": True, "loss_room_usd": "junk"}):
        e.account_risk = lambda fresh=False, _v=verdict: dict(
            _v, lane_cap_usd="1000")
        assert e.crypto_shared_room() == 0
        e.step_market(v.eth)
        assert not v.orders
    # with the account-risk gate itself off the lane refuses outright
    monkeypatch.setattr(M, "ACCOUNT_RISK_ON", False)
    assert e.crypto_shared_room() is None
    assert e.crypto_block(v.eth, e.b.m(v.eth), time.time()) == \
        "account_risk_not_enforced"


def test_the_combined_ceiling_binds_both_lanes_when_the_owner_sets_it(
        conc, monkeypatch):
    e, v = conc
    sel(e, v)
    e.step_market(v.eth)
    used = e.combined_exposure()["total_usd"]
    assert used > 0
    monkeypatch.setenv(CR.COMBINED_CAP_ENV, str(used + D("0.50")))
    assert e.combined_block(D("0.45"), D("2")) == "COMBINED_EXPOSURE_CAP"
    assert e.combined_block(D("0.25"), D("2")) is None
    monkeypatch.setenv(CR.COMBINED_CAP_ENV, "not-a-number")
    assert e.combined_block(D("0.01"), D("1")) == "COMBINED_CAP_UNREADABLE"
    monkeypatch.delenv(CR.COMBINED_CAP_ENV)
    assert e.combined_block(D("0.99"), D("1000")) is None   # sports as was
    assert CR.arm_state(time.time())["armed"] is False      # crypto: refuses


def test_registry_and_heartbeat_cover_both_lanes(conc):
    """The watchdog's ownership document lists every live order of both
    lanes; the heartbeat's crypto block is its own key."""
    e, v = conc
    sel(e, v)
    e.step_market(v.eth)
    _sports_resting(e)
    doc = M.registry_doc(e.b)
    rows = {r["venue_order_id"]: r for r in doc["orders"]
            if not r.get("closing")}
    assert set(v.live()) < set(rows) and "s-" + SPORT in rows
    assert {r["market"] for r in rows.values()} == {v.eth, SPORT}
    assert {r["session_id"] for r in rows.values()} == {M.LANE}
    st = e.crypto_status()
    assert st["on"] is True and st["active"] and "attribution" in st
    json.dumps(st, default=str)


# =====================================================================
# 3. portfolio stop (PMUS_PORTFOLIO_LOSS_STOP_USD) and the crypto hard
#    campaign bounds, attacked with random interleavings
# =====================================================================
import random  # noqa: E402

PX = [D(x) / 100 for x in range(20, 85, 5)]
ZERO = D(0)


def _true_worst(e, slug):
    """Independent of the code under test: the worst settlement result one
    market can still reach. Settled: its result. Otherwise, over both
    outcomes, what is held pays $1 on the winning side, everything paid is
    spent and every bid on the LOSING side -- resting in the book or
    reserved (in flight / outcome unknown) -- fills and is worthless."""
    mk = e.b.d["markets"].get(slug)
    bids = {"YES": ZERO, "NO": ZERO}
    for r in e.reserved_orders(slug):
        bids[r["side"]] += D(r["px"]) * D(r["qty"])
    if mk is None:
        return -(bids["YES"] + bids["NO"])
    y, n = D(mk["pos"]["YES"]), D(mk["pos"]["NO"])
    paid = D(mk["cost"]["YES"]) + D(mk["cost"]["NO"])
    if mk.get("settle_px") is not None:
        px = D(str(mk["settle_px"]))
        return y * px + n * (1 - px) - paid
    for o in mk["orders"].values():
        if o.get("open"):
            bids[o["side"]] += (D(o["qty"]) - D(o["filled"])) * D(o["px"])
    return min(y - paid - bids["NO"], n - paid - bids["YES"])


class Sim:
    """Random interleaving of both lanes' openings, in-flight and uncertain
    submissions, partial and full fills, cancels, completions and adverse
    settlements. An order exists only if the REAL gates allowed it: the
    final gate for both lanes, plus the crypto lane's campaign bound at its
    own choke point."""

    def __init__(self, e, rng, room, lanes, n_sports=3, sizes=(1, 2, 5, 10)):
        self.e, self.rng, self.room, self.lanes = e, rng, room, lanes
        self.n = 0
        self.sizes = sizes
        self.sports = [self.new("sports") for _ in range(n_sports)]
        self.crypto = [self.new("crypto") for _ in range(3)]
        self.res = []
        self.sent = {"sports": 0, "crypto": 0}
        self.restart, self.restarts = None, 0
        e.account_risk = lambda fresh=False: {
            "ok": True, "lane_cap_usd": "100000",
            "loss_room_usd": str(self.room_now())}

    def new(self, lane):
        self.n += 1
        if lane == "sports":
            return "aec-nba-t%03d-u%03d-2026-11-29" % (self.n, self.n)
        return "cpc%s-updown-1d-2027-%02d-%02d-2200z" % (
            self.rng.choice(["eth-eth", "sol-sol", "xrp-xrp"]),
            1 + self.n // 28 % 12, 1 + self.n % 28)

    def slugs(self, lane):
        return self.sports if lane == "sports" else self.crypto

    def allowed(self, lane, slug, side, px, qty, stage):
        e = self.e
        if lane == "crypto" and stage == "crypto_open" and \
                e.crypto_campaign_block(slug, side, px, qty):
            return False
        return e.final_gate(slug, side, px, qty, stage) is None

    def book(self, slug, side, px, qty, stage):
        self.n += 1
        mk = self.e.b.m(slug)
        if CR.is_crypto(slug):
            mk["lane"] = CR.LANE
        mk["orders"]["o%d" % self.n] = {
            "side": side, "px": str(px), "qty": str(qty), "filled": "0",
            "open": True, "stage": stage, "placed_at": time.time()}

    def step(self):
        e, rng = self.e, self.rng
        act = rng.choice(["open"] * 6 + ["fill"] * 5 + ["complete"] * 3 +
                         ["resolve"] * 2 + ["cancel", "settle"])
        lane = rng.choice(self.lanes)
        slug = rng.choice(self.slugs(lane))
        if act == "open":
            side, px = rng.choice(["YES", "NO"]), rng.choice(PX)
            qty = D(rng.choice(self.sizes))
            stage = "rn1_open" if lane == "sports" else "crypto_open"
            if not self.allowed(lane, slug, side, px, qty, stage):
                return
            self.sent[lane] += 1
            if rng.random() < 0.3:      # in flight, or outcome unknown
                rid = e.reserve_order(slug, side, px, qty, stage)
                e.b.save()              # write-ahead, as Engine.place does
                if rng.random() < 0.5:
                    e.reservation_uncertain(rid, RuntimeError("timeout"))
                self.res.append((rid, slug, side, px, qty, stage))
                if self.restart is not None and rng.random() < 0.25:
                    # the process dies between "sent" and "answered" and
                    # comes back on the book it wrote
                    e.b.save()
                    self.e = self.restart(e)
                    self.restarts += 1
            else:
                self.book(slug, side, px, qty, stage)
        elif act == "resolve" and self.res:
            rid, slug, side, px, qty, stage = self.res.pop(
                rng.randrange(len(self.res)))
            e.release_reservation(rid)
            if rng.random() < 0.7:      # it was resting all along
                self.book(slug, side, px, qty, stage)
        elif act in ("fill", "cancel"):
            mk = e.b.d["markets"].get(slug)
            live = [o for o in (mk or {}).get("orders", {}).values()
                    if o["open"]]
            if not live:
                return
            o = rng.choice(live)
            if act == "cancel":
                o["open"] = False
                return
            left = D(o["qty"]) - D(o["filled"])
            q = left if rng.random() < 0.6 or left < 2 else left / 2
            mk["pos"][o["side"]] = str(D(mk["pos"][o["side"]]) + q)
            mk["cost"][o["side"]] = str(D(mk["cost"][o["side"]]) +
                                        q * D(o["px"]))
            o["filled"] = str(D(o["filled"]) + q)
            o["open"] = D(o["filled"]) < D(o["qty"])
        elif act == "complete":
            mk = e.b.d["markets"].get(slug)
            if mk is None:
                return
            y, n = D(mk["pos"]["YES"]), D(mk["pos"]["NO"])
            if y == n:
                return
            side = "NO" if y > n else "YES"
            rest = sum((D(o["qty"]) - D(o["filled"])
                        for o in mk["orders"].values()
                        if o["open"] and o["side"] == side), ZERO)
            qty = abs(y - n) - rest
            stage = "two_sided_complete" if lane == "sports" \
                else "crypto_complete"
            px = rng.choice(PX)
            if qty > 0 and self.allowed(lane, slug, side, px, qty, stage):
                self.book(slug, side, px, qty, stage)
        elif act == "settle":
            mk = e.b.d["markets"].get(slug)
            if mk is None or any(o["open"] for o in mk["orders"].values()) \
                    or e.reserved_orders(slug):
                return
            y, n = D(mk["pos"]["YES"]), D(mk["pos"]["NO"])
            worse = "0" if y >= n else "1"       # the heavier side loses
            mk["settle_px"] = worse if rng.random() < 0.8 else \
                ("1" if worse == "0" else "0")
            mk["done"] = True
            lst = self.slugs(lane)
            lst[lst.index(slug)] = self.new(lane)

    def _slugs_seen(self, lane):
        seen = {s for s in self.e.b.d["markets"]} | \
            {r["slug"] for r in self.e.reserved_orders()}
        return [s for s in seen if CR.is_crypto(s) == (lane == "crypto")]

    def true(self, lane):
        return sum((_true_worst(self.e, s)
                    for s in self._slugs_seen(lane)), ZERO)

    def open_worst(self, lane):
        """True worst of what is still unsettled (losses only)."""
        mk = self.e.b.d["markets"]
        return sum((min(ZERO, _true_worst(self.e, s))
                    for s in self._slugs_seen(lane)
                    if (mk.get(s) or {}).get("settle_px") is None), ZERO)

    def room_now(self):
        """The account's lifetime room: what it was, less every loss
        realized since (both lanes; gains do not enlarge it)."""
        mk = self.e.b.d["markets"]
        return D(str(self.room)) + sum(
            (min(ZERO, _true_worst(self.e, s)) for s, m in mk.items()
             if m.get("settle_px") is not None), ZERO)

    def worst(self, lane):
        seen = {s for s in self.e.b.d["markets"]} | \
            {r["slug"] for r in self.e.reserved_orders()}
        return sum((_true_worst(self.e, s) for s in seen
                    if CR.is_crypto(s) == (lane == "crypto")), ZERO)


@pytest.fixture
def stops(tmp_path, monkeypatch):
    """A plain engine under the real final gate with the order caps moved
    out of the way, so that the LOSS STOPS are what binds."""
    made = []

    def make(pstop, pilot, cstop, room, real_caps=False):
        monkeypatch.setattr(RN1, "ON", True)
        if not real_caps:
            for k in ("PER_MARKET_USD", "RESIDUAL_CAP_USD",
                      "TOTAL_SPEND_USD", "TOTAL_UNMATCHED_USD"):
                monkeypatch.setattr(RN1, k, D("100000"))
            monkeypatch.setattr(M, "rn1_max_clip", lambda: D("10"))
        monkeypatch.setattr(M, "PILOT_LOSS_USD", pilot)
        monkeypatch.setattr(M, "ACCOUNT_RISK_ON", True)
        monkeypatch.setattr(CR, "LOSS_STOP_USD", D(str(cstop)))
        assert CR.HARD_LOSS_BUDGET and M.RN1_LOSS_STOP_COUNTS_RESTING
        assert M.FINAL_GATE
        if pstop is None:
            monkeypatch.delenv(M.PORTFOLIO_STOP_ENV, raising=False)
        else:
            monkeypatch.setenv(M.PORTFOLIO_STOP_ENV, str(pstop))
        made.append(1)                       # a fresh book every time
        e = M.Engine(FakeVenue(),
                     M.Book(tmp_path / ("s%d.json" % len(made))))
        e.since = None
        e.pilot_block = lambda: None
        e.daily_stopped = lambda: False
        e.account_risk = lambda fresh=False: {
            "ok": True, "lane_cap_usd": "100000", "loss_room_usd": str(room)}
        return e
    return make


@pytest.mark.parametrize("pstop,pilot,cstop,room", [
    ("13.50", 6.5, 7, 1000),     # the proposal: the two stops side by side
    ("10.00", 6.5, 7, 1000),     # the combined figure binds
    ("5.00", 6.5, 7, 1000),      # ... below either lane's own stop
    ("13.50", 6.5, 7, 9.5),      # the shared lifetime room binds crypto
    ("13.50", 6.5, 7, 6.0),      # no room beside sports: no crypto at all
    ("1000", 6.5, 7, 1000),      # a huge figure loosens neither lane
    (None, 6.5, 7, 1000),        # unset: today's behaviour
])
def test_no_interleaving_of_both_lanes_passes_any_loss_stop(
        stops, pstop, pilot, cstop, room):
    """After EVERY step of 6 x 1,500 random ones -- openings of both
    lanes, reserved and uncertain submissions, partial fills, cancels,
    exempt completions, adverse settlements, replenishment in fresh
    markets, the lifetime room shrinking with every realized loss -- in
    TRUE terms (an independent worst-case settlement of everything held,
    resting and reserved; PMUS_RN1_LOSS_STOP_EXACT, default on):

      * sports never passes the sports campaign stop;
      * crypto never passes its own stop, and no crypto opening is allowed
        unless everything it has open fits what the lifetime room leaves
        beside the sports stop;
      * the two together never pass the portfolio stop."""
    assert M.RN1_LOSS_STOP_EXACT
    pil, tol = D(str(pilot)), D("0.000001")
    sent = {"sports": 0, "crypto": 0}
    low = {"sports": ZERO, "crypto": ZERO, "both": ZERO}
    for seed in range(1, 7):
        e = stops(pstop, pilot, cstop, room)
        sim = Sim(e, random.Random(seed), room, ["sports", "crypto"])
        for _ in range(1500):
            before = dict(sim.sent)
            sim.step()
            ws, wc = sim.worst("sports"), sim.worst("crypto")
            assert ws > -pil, ("sports stop", ws)
            assert wc >= -D(str(cstop)) - tol, ("crypto stop", wc)
            if pstop is not None:
                assert ws + wc > -D(pstop), ("portfolio stop", ws, wc)
            if sim.sent["crypto"] > before["crypto"]:
                # (a room that shrinks LATER pulls quotes in the lane's own
                # loop, which this gate-level simulation does not run)
                left = max(ZERO, sim.room_now() - pil)
                assert sim.open_worst("crypto") >= -left - tol, \
                    ("shared lifetime room", sim.open_worst("crypto"), left)
            low = {"sports": min(low["sports"], ws),
                   "crypto": min(low["crypto"], wc),
                   "both": min(low["both"], ws + wc)}
        for k in sent:
            sent[k] += sim.sent[k]
        if D(str(room)) <= pil:
            assert sim.sent["crypto"] == 0     # no room beside sports
    # not vacuous: orders flowed and the stops were approached
    assert sent["sports"] > 60 and low["sports"] < -D("3")
    if D(str(room)) > pil:
        assert sent["crypto"] > 20 and low["crypto"] < -D("2")
    if pstop is not None and D(pstop) <= 10:
        assert low["both"] < -D(pstop) * D("0.8")


def test_with_the_exact_valuation_off_the_sports_stop_can_be_overshot(
        stops, monkeypatch):
    """The escape flag (PMUS_RN1_LOSS_STOP_EXACT=0) restores the earlier
    arithmetic, and the same simulation then DOES find the sports stop
    passed in true terms: the flag is what closes it."""
    monkeypatch.setattr(M, "RN1_LOSS_STOP_EXACT", False)
    worst = ZERO
    for seed in range(1, 7):
        e = stops(None, 6.5, 7, 1000)
        sim = Sim(e, random.Random(seed), 1000, ["sports"])
        for _ in range(1500):
            sim.step()
            worst = min(worst, sim.worst("sports"))
    assert worst <= -D("6.5")


def test_crypto_alone_at_ten_a_side_cannot_lose_more_than_its_stop(stops):
    """Stage A alone (sports locked): 10 a side, PMUS_CRYPTO_LOSS_STOP_USD
    = 7. Repeated fills, completions that free the budget, replenishment in
    the same and in new markets, in-flight orders and adverse settlement of
    every market: the lane's net result, with everything still open at its
    worst, never passes -$7.00."""
    sent, low, settled = 0, ZERO, 0
    for seed in range(11, 19):
        e = stops(None, 0, 7, 1000)
        sim = Sim(e, random.Random(seed), 1000, ["crypto"])
        for _ in range(3000):
            sim.step()
            w = sim.worst("crypto")
            low = min(low, w)
            assert w >= -D("7.000001"), w
        sent += sim.sent["crypto"]
        settled += sum(1 for mk in e.b.d["markets"].values()
                       if mk.get("settle_px") is not None)
    assert sent > 100 and low < -D("6") and settled > 40


def test_a_reserved_crypto_order_counts_in_the_crypto_and_portfolio_stops(
        stops):
    """Review finding (fixed): a crypto submission still reserved (being
    sent, or sent with an unknown outcome) is not in the book, and with the
    portfolio stop set it was counted in NEITHER lane: the sports figure
    skips crypto markets and the crypto figure read book orders only."""
    e = stops("13.50", 6.5, 7, 1000)
    eth = "cpceth-eth-updown-1d-2027-01-01-2200z"
    mk = e.b.m(eth)
    mk["lane"] = CR.LANE
    assert e.portfolio_worst() == 0
    rid = e.reserve_order(eth, "YES", D("0.70"), D("10"), "crypto_open")
    e.reservation_uncertain(rid, RuntimeError("timeout"))
    assert e.crypto_reserved_usd() == D("7.00")
    assert e.portfolio_worst() == D("-7.00")
    assert str(e.crypto_campaign_block(eth, "NO", D("0.30"), D("1"))
               ).startswith("ra_campaign_loss_with_resting")
    # a reservation on a crypto market with no book entry: counted once
    sol = "cpcsol-sol-updown-1d-2027-01-01-2200z"
    e.release_reservation(rid)
    e.reserve_order(sol, "YES", D("0.50"), D("4"), "crypto_open")
    assert e.portfolio_worst() == D("-2.00")
    assert e.crypto_reserved_usd() == D("2.00")


def test_the_portfolio_stop_never_loosens_the_sports_stop(stops,
                                                          monkeypatch):
    """Set to any figure, a sports order the sports stop alone refuses
    stays refused; and the soccer match adjustment the sports stop applies
    is applied to the portfolio figure too (merge resolution)."""
    e = stops("1000", 6.5, 7, 1000)
    mk = e.b.m(SPORT)
    mk["orders"]["a"] = {"side": "YES", "px": "0.60", "qty": "10",
                         "filled": "10", "open": False, "stage": "rn1_open",
                         "placed_at": time.time()}
    mk["pos"], mk["cost"] = {"YES": "10", "NO": "0"}, {"YES": "6", "NO": "0"}
    got = e.final_gate(SPORT2, "YES", D("0.50"), D("1"), "rn1_open")
    assert str(got).startswith("campaign_loss_stop_with_resting:")
    monkeypatch.delenv(M.PORTFOLIO_STOP_ENV)
    assert e.final_gate(SPORT2, "YES", D("0.50"), D("1"), "rn1_open") == got
    monkeypatch.setattr(M, "RN1_SOCCER", True)
    monkeypatch.setattr(e, "rn1_soccer_book_adjust", lambda: D("-1.25"))
    monkeypatch.setattr(e, "_soccer_resting_adjust", lambda *a, **k: D(0))
    assert e.portfolio_worst() == D("-7.25")


def test_the_sports_stop_counts_a_resting_bid_for_all_it_can_lose(
        stops, monkeypatch):
    """Review finding, fixed on the sports branch (0536ec0fd): the campaign
    stop valued a resting bid by what it adds to the unpaired cost at the
    heavier side's AVERAGE cost, so a bid dearer than the inventory held on
    its side was counted for less than it can lose. By default it is now
    counted for all it can lose -- in the sports stop, in the lane-aware
    figure the portfolio stop uses, and in the portfolio figure itself.
    PMUS_RN1_LOSS_STOP_EXACT=0 restores the earlier arithmetic."""
    from src import pmus_pilot_pnl as PP
    e = stops("13.50", 6.5, 7, 1000)
    mk = e.b.m(SPORT)
    mk["pos"], mk["cost"] = {"YES": "6", "NO": "6"}, \
        {"YES": "2.80", "NO": "1.50"}                # 6 pairs for $4.30
    mk["orders"]["a"] = {"side": "NO", "px": "0.45", "qty": "5",
                         "filled": "0", "open": True, "stage": "rn1_open",
                         "placed_at": time.time()}
    book = PP.book_worst_case(e.b.d["markets"], None)
    assert book == D("1.70")
    assert _true_worst(e, SPORT) == D("-0.55")       # 6 - 4.30 - 2.25
    assert M.RN1_LOSS_STOP_EXACT
    for lane in (None, "sports"):
        assert book - e.own_resting_worst(lane=lane) == D("-0.55")
    assert e.portfolio_worst() == D("-0.55")
    # one more bid, as the gate would count it (extra), in both figures
    extra = (SPORT2, "YES", D("0.50"), D("2"))
    assert book - e.own_resting_worst(extra=extra, lane="sports") == \
        D("-1.55")
    assert e.portfolio_worst(extra) == D("-1.55")
    monkeypatch.setattr(M, "RN1_LOSS_STOP_EXACT", False)
    for lane in (None, "sports"):
        assert (book - e.own_resting_worst(lane=lane)).quantize(
            D("0.01")) == D("0.00")
    assert e.portfolio_worst().quantize(D("0.01")) == D("0.00")


# =====================================================================
# 4. market types (PMUS_RN1_MARKET_TYPES; spreads / totals / team totals)
# =====================================================================
from src import pmus_market_hooks as MH  # noqa: E402
from tests.test_pmus_enabled_mode_safety import en  # noqa: E402,F401
from tests.test_pmus_market_hooks import (  # noqa: E402,F401
    EV, ML, SPREAD, TOTAL, eng as mkt_eng, make as mkt_make)

OPEN = "two_sided_open"


def test_market_types_default_is_moneyline_and_every_hook_is_inert(
        tmp_path, monkeypatch):
    monkeypatch.delenv("PMUS_RN1_MARKET_TYPES", raising=False)
    assert MH.enabled_kinds() == ("moneyline",)
    assert MH.start(FakeVenue()) is None
    monkeypatch.setattr(RN1, "ON", True)
    e = M.Engine(FakeVenue(), M.Book(tmp_path / "s.json"))
    assert e.mkt is None
    assert e.mkt_admit_why(SPREAD) is None and not e.mkt_event_full(SPREAD)
    assert e.mkt_same_event_ok(SPREAD, ML) is False
    out = [{"slug": ML}]
    assert MH.slate(None, out) is out
    monkeypatch.setattr(MH, "_SIBLING", {})
    st = {ML: {"period": "Q1"}}
    assert MH.alias_states(st) is st and st == {ML: {"period": "Q1"}}
    # a misspelt flag is moneyline only, not "something"
    monkeypatch.setenv("PMUS_RN1_MARKET_TYPES", "moneyline,spreads")
    assert MH.start(FakeVenue()) is None


@pytest.mark.parametrize("breakage,why", [
    ("unverified", "market_type:unverified"),
    ("stale", "market_type:unverified:"),
    ("guard_not_required", "market_type:no_required_independent_fair"),
    ("guard_absent", "market_type:no_required_independent_fair"),
    ("guard_other_token", "market_type:guard_token_mismatch"),
    ("no_intl_quote", "market_type:no_fresh_intl_quote"),
    ("stale_intl_quote", "market_type:no_fresh_intl_quote"),
    ("wide_intl_book", "market_type:intl_book_too_wide"),
    ("in_play_no_state", "market_type:in_play_without_event_state"),
    ("start_unknown", "market_type:game_start_unknown"),
])
def test_no_line_market_exposure_without_fresh_verification_and_guard(
        mkt_eng, monkeypatch, breakage, why):
    """Selection AND the final gate: a spread / total gets new exposure
    only with a fresh strict verification, the international guard in
    require mode holding the SAME token, and a fresh tight quote on it."""
    e, v, mt, g = mkt_eng
    acct = v.account()
    for s in (SPREAD, TOTAL, ML):
        e.b.d["markets"].pop(s, None)
    assert e.final_gate(TOTAL, "YES", "0.40", "1", OPEN) is None
    assert e.mkt_admit_why(TOTAL) is None
    e.b.d["markets"].pop(TOTAL, None)
    tok = mt.token(TOTAL)
    if breakage == "unverified":
        mt.res.pop(TOTAL)
    elif breakage == "stale":
        mt.res[TOTAL]["t"] = time.time() - mt.max_age_s - 1
    elif breakage == "guard_not_required":
        g.require = False
    elif breakage == "guard_absent":
        e.guard = None
    elif breakage == "guard_other_token":
        g.resolved[TOTAL] = "some-other-token"
    elif breakage == "no_intl_quote":
        g.intl.q.pop(tok)
    elif breakage == "stale_intl_quote":
        g.intl.q[tok]["t"] = time.time() - g.max_age - 1
    elif breakage == "wide_intl_book":
        g.intl.q[tok] = {"bid": 0.50, "ask": 0.65, "t": time.time()}
    elif breakage == "in_play_no_state":
        mt.res[TOTAL]["game_start"] = time.time() - 60
    elif breakage == "start_unknown":
        mt.res[TOTAL]["game_start"] = None
    if breakage not in ("no_intl_quote", "stale_intl_quote",
                        "wide_intl_book"):
        # those three are per-bid rules; the rest also bar SELECTION
        assert e.mkt_admit_why(TOTAL) is not None
        assert e._try_select(TOTAL, acct, None) is False
        assert TOTAL not in e.active()
    got = e.final_gate(TOTAL, "YES", "0.40", "1", OPEN)
    assert str(got).startswith(why), got
    e.step_market(TOTAL)
    assert not [o for o in v.orders.values() if o["slug"] == TOTAL]


def test_a_line_market_keeps_no_new_exposure_when_the_flag_is_rolled_back(
        mkt_eng):
    """Review finding (fixed): with the flag removed (or misspelt) after a
    restart, Engine.mkt is None and every hook is skipped -- a spread
    already in the book would have kept opening on the older, looser
    resolver. A market admitted under the verification is now remembered
    in the book and gets no new exposure while the verification is not
    running; its completion continues. A moneyline is untouched."""
    e, v, mt, g = mkt_eng
    assert e.final_gate(SPREAD, "YES", "0.40", "1", OPEN) is None
    assert e.b.m(SPREAD)["mkt_kind"] == "spread"
    assert "mkt_kind" not in e.b.m(ML)
    assert e.final_gate(ML, "YES", "0.40", "1", OPEN) is None
    assert "mkt_kind" not in e.b.m(ML)
    e.mkt = None                                    # rolled back
    assert e.final_gate(SPREAD, "YES", "0.40", "1", OPEN) == \
        "market_type:disabled:spread"
    assert e.final_gate(ML, "YES", "0.40", "1", OPEN) is None
    mk = e.b.m(SPREAD)
    mk["pos"], mk["cost"] = {"YES": "2", "NO": "0"}, {"YES": "0.80", "NO": "0"}
    assert e.final_gate(SPREAD, "NO", "0.50", "2",
                        "two_sided_complete") is None
    assert e.final_gate(SPREAD, "YES", "0.40", "1", "rn1_extend") == \
        "market_type:disabled:spread"


def test_a_market_outside_the_line_slug_families_is_never_verified(
        monkeypatch):
    """Every hook recognises a line market by its slug family; a venue row
    typed as a spread under any other slug is refused at verification."""
    mt, g = mkt_make(monkeypatch, kinds="moneyline,spread,total")
    assert mt.verified(SPREAD) is not None
    for m in mt.fx["us"]:
        if m.get("slug") == SPREAD:
            m["slug"] = "aec-" + SPREAD[4:]
            for sd in m.get("marketSides") or []:
                sd["identifier"] = m["slug"]
    mt._read_at.clear()
    mt.refresh_once(sleep=lambda s: None)
    assert mt.verified(SPREAD) is None
    assert mt.verified("aec-" + SPREAD[4:]) is None
    assert all(MH.is_non_moneyline(s) for s in mt.res)
    assert mt.why.get("spread:slug_family_unexpected") == 1


def test_a_games_markets_together_risk_no_more_than_one_market_today(
        mkt_eng, monkeypatch):
    """PMUS_RN1_EVENT_MULTI=1, the game's moneyline, spread and total all
    allowed at once: whatever mix of resting and held, the GAME's committed
    spend and unpaired cost stay inside the existing per-MARKET caps, and
    an env value can lower those caps but never raise them."""
    e, v, mt, g = mkt_eng
    mt.multi = True
    rng = random.Random(7)
    for s in (ML, SPREAD, TOTAL):
        e.b.d["markets"].pop(s, None)
    monkeypatch.setenv("PMUS_RN1_EVENT_SPEND_USD", "1000")
    monkeypatch.setenv("PMUS_RN1_EVENT_UNPAIRED_USD", "1000")
    caps = MH.event_caps(RN1.PER_MARKET_USD, RN1.RESIDUAL_CAP_USD)
    assert caps == {"spend": D(str(RN1.PER_MARKET_USD)),
                    "unmatched": D(str(RN1.RESIDUAL_CAP_USD))}
    n = 0
    for _ in range(600):
        slug = rng.choice([ML, SPREAD, TOTAL])
        mk = e.b.m(slug)
        if rng.random() < 0.6:
            side, px = rng.choice(["YES", "NO"]), rng.choice(PX[:7])
            qty = D(rng.choice([1, 2]))
            if e.final_gate(slug, side, px, qty, OPEN) is None:
                n += 1
                mk["orders"]["x%d" % n] = {
                    "side": side, "px": str(px), "qty": str(qty),
                    "filled": "0", "open": True, "stage": OPEN,
                    "placed_at": time.time()}
        else:
            live_ = [o for o in mk["orders"].values() if o["open"]]
            if live_:
                o = rng.choice(live_)
                if rng.random() < 0.3:
                    o["open"] = False
                else:
                    q = D(o["qty"])
                    mk["pos"][o["side"]] = str(D(mk["pos"][o["side"]]) + q)
                    mk["cost"][o["side"]] = str(
                        D(mk["cost"][o["side"]]) + q * D(o["px"]))
                    o.update(filled=o["qty"], open=False)
        fig = e.mkt_event_figures().get(EV)
        if fig:
            assert D(fig["spend"]) <= caps["spend"] + D("0.000001")
            assert D(fig["unpaired"]) <= caps["unmatched"] + D("0.000001")
    assert n > 10
    assert len([s for s in (ML, SPREAD, TOTAL)
                if any(D(x) > 0 for x in e.b.m(s)["pos"].values())]) >= 2


def test_stops_latch_registry_and_exact_valuation_cover_line_markets(
        mkt_eng, monkeypatch):
    e, v, mt, g = mkt_eng
    from src import pmus_pilot_pnl as PP
    monkeypatch.setattr(M, "PILOT_LOSS_USD", 6.5)
    monkeypatch.setattr(e, "pilot_block", lambda: None)
    e.since = None
    assert M.RN1_LOSS_STOP_EXACT and M.RN1_LOSS_STOP_COUNTS_RESTING
    # the campaign stop counts a spread's resting bid for all it can lose
    mk = e.b.m(SPREAD)
    mk["pos"], mk["cost"] = {"YES": "6", "NO": "6"}, \
        {"YES": "2.80", "NO": "1.50"}
    mk["orders"]["a"] = {"side": "NO", "px": "0.45", "qty": "5",
                         "filled": "0", "open": True, "stage": "rn1_open",
                         "placed_at": time.time()}
    assert PP.book_worst_case(e.b.d["markets"], None) - \
        e.own_resting_worst() == D("-0.55") == _true_worst(e, SPREAD)
    # ... and refuses a line-market opening exactly like a moneyline one
    monkeypatch.setattr(M, "PILOT_LOSS_USD", 1.0)
    for s in (TOTAL, ML):
        assert str(e.final_gate(s, "YES", "0.40", "2", "rn1_open")
                   ).startswith("campaign_loss_stop_with_resting:")
    monkeypatch.setattr(M, "PILOT_LOSS_USD", 6.5)
    # the safety latch: clip and per-market cap on a line market
    doc = M.registry_doc(e.b)
    assert [r["market"] for r in doc["orders"] if not r.get("closing")] == \
        [SPREAD]
    mk["orders"]["a"]["qty"] = "3"
    e.safety_check(None)
    assert e.safety_latch()["why"] == "order_qty_exceeds_clip"
    n = len(v.orders)
    e.place(SPREAD, "YES", D("0.40"), D("1"), OPEN)     # latched: refused
    assert len(v.orders) == n
    # the submission lock and the emergency halt are slug-agnostic too
    e.b.d["safety_latch"] = None
    mk["orders"]["a"]["qty"] = "2"
    monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "1")
    assert M.submission_locked(OPEN, True)


def test_the_late_cutoff_reads_the_games_state_for_a_line_market(
        monkeypatch):
    mt, g = mkt_make(monkeypatch, kinds="moneyline,spread,total")
    st = MH.alias_states({ML: {"type": "basketball", "period": "Q4"}})
    assert M.is_late(st[SPREAD]) == M.is_late(st[ML]) == "Q4"
    assert st[TOTAL] is st[ML]
    # the game leaves the live listing: the alias goes with it, and an
    # in-play line market with no state gets no new exposure
    st = MH.alias_states({})
    assert SPREAD not in st
    mt.res[SPREAD]["game_start"] = mt.clock() - 60
    assert mt.admit_why(SPREAD, guard=g, state=st.get(SPREAD)) == \
        "in_play_without_event_state"


# =====================================================================
# 5. scaling round (scheduler, batch, private stream, 8 / 16 / 32 markets)
# =====================================================================
from src import pmus_batch_orders as BO  # noqa: E402
from src import pmus_private_ws as PWS  # noqa: E402
from src import pmus_request_budget as RB  # noqa: E402
from src import pmus_request_scheduler as RS  # noqa: E402
from src import pmus_sports_scale as SC  # noqa: E402
from tests.test_pmus_batch_orders import (  # noqa: E402,F401
    MK as BMK, _meter, _posts, bat, four)
from tests.test_pmus_sports_continuous_controller import (  # noqa: E402,F401
    eng)


def test_scaling_flags_default_off_and_change_no_limit():
    assert not (BO.ON or BO.CANCEL_ON or PWS.ON or SC.ON or SC.INSIDE
                or SC.PAIR_REOPEN or RS.enabled())
    assert type(RB.from_env()) is RB.RequestBudget
    assert M.MAX_MARKETS == 3 and M.rn1_max_clip() == D("2")
    assert (RN1.PER_MARKET_USD, RN1.RESIDUAL_CAP_USD, RN1.PAIR_CAP) == \
        (D("8"), D("3"), D("0.97"))
    assert M.RN1_LOSS_STOP_EXACT and M.RN1_LOSS_STOP_COUNTS_RESTING
    assert M.portfolio_loss_stop() is None


class _Clk:
    def __init__(self):
        self.t = 0.0

    def clock(self):
        return self.t

    def sleep(self, d):
        self.t += d


def test_scheduler_never_refuses_a_cancel_or_exact_read_in_a_safety_context():
    """Review finding (fixed): inside a safety context (the audit's orphan
    cancel, a completion's read) the scheduler treated a cancel / exact
    order read as a deferrable SAFETY read and could refuse it after the
    safety wait. The plain budget always sends it; so does the scheduler
    now, first in line and within the cancel bound, even in a 429
    cool-down with the bucket deep in deficit."""
    c = _Clk()
    b = RS.PriorityBudget(clock=c.clock, sleep=c.sleep, cancel_wait_s=0.5,
                          safety_wait_s=3.0)
    for _ in range(12):                         # bucket far into deficit
        b.acquire_route("critical", "POST", "/v1/order/x/cancel")
    b.note_429()
    waits = []
    with b.safety(max_wait_s=1.0):
        for path, m in (("/v1/order/x/cancel", "POST"),
                        ("/v1/orders/batched/cancel", "POST"),
                        ("/v1/order/x", "GET"), ("/v1/orders/open", "GET")):
            t0 = c.t
            b.acquire_route("critical", m, path)        # never raises
            waits.append(c.t - t0)
        # a real safety READ in the same state is deferred, not overdrawn
        with pytest.raises(RB.BudgetDeferred):
            b.acquire_route("safety", "GET", "/v1/portfolio/positions")
    assert max(waits) <= 0.5 + 0.11
    # through the transport, as the engine calls it
    sent = []
    inner = type("I", (), {"request": lambda self, m, p, *a, **k:
                           sent.append((m, p)) or {}})()
    t = RB.GovernedTransport(inner, b)
    with b.safety():
        t.request("POST", "/v1/order/abc/cancel", {"marketSlug": "s"})
    assert sent == [("POST", "/v1/order/abc/cancel")]


def test_scheduler_under_exhaustion_orders_and_bounds_every_class():
    """An opening flood with the bucket empty: every cancel goes within its
    bound, completions are served before openings, status reads are never
    refused and wait at most their cap, openings are refused (nothing
    sent) and never take the cancel reserve."""
    c = _Clk()
    b = RS.PriorityBudget(clock=c.clock, sleep=c.sleep)
    worst = {"cancel": 0.0, "status": 0.0, "completion": 0.0}
    refused = {"opening": 0, "completion": 0}
    for i in range(400):
        for _ in range(3):
            try:
                with b.lane("opening", "m%d" % (i % 32)):
                    b.acquire_route("normal", "POST", "/v1/orders")
            except RB.BudgetDeferred:
                refused["opening"] += 1
        if i % 4 == 0:
            t0 = c.t
            with b.lane("cancel", "m1"):
                b.acquire_route("critical", "POST", "/v1/order/x/cancel")
            worst["cancel"] = max(worst["cancel"], c.t - t0)
        if i % 5 == 0:
            t0 = c.t
            b.acquire_route("critical", "GET", "/v1/order/x")
            worst["status"] = max(worst["status"], c.t - t0)
        if i % 7 == 0:
            t0 = c.t
            try:
                with b.lane("completion", "m2"):
                    b.acquire_route("normal", "POST", "/v1/orders")
            except RB.BudgetDeferred:
                refused["completion"] += 1
            worst["completion"] = max(worst["completion"], c.t - t0)
        c.t += 0.05
    assert worst["cancel"] <= b.cancel_wait_s + 0.11
    assert worst["status"] <= b.status_wait_s + 0.11
    assert worst["completion"] <= b.normal_wait_s + 0.11
    assert refused["opening"] > 500
    st = b.stats["by_priority"]
    assert st["cancel"] == 100 and st["status"] == 80
    # completions got through far more often than openings did
    done_c = st["completion"] / 58.0
    done_o = st["opening"] / 1200.0
    assert done_c > 3 * done_o


def test_a_batch_cannot_pass_the_portfolio_stop_as_a_whole(bat, monkeypatch):
    """Children are judged one after another with the earlier ones
    reserved, under the EXACT valuation and the portfolio stop: the batch
    as a whole (true worst case, reserved children included, crypto
    included) stays inside it; a refused child is not in the request;
    every child is post-only; the registry lists the children before the
    request goes out."""
    e, v = bat
    _meter(e, net="0", resid="0")
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("6.50"))
    monkeypatch.setenv(M.PORTFOLIO_STOP_ENV, "5.00")
    eth = "cpceth-eth-updown-1d-2027-01-01-2200z"
    cm = e.b.m(eth)                       # crypto already holds -$1.50
    cm["lane"] = CR.LANE
    cm["pos"], cm["cost"] = {"YES": "3", "NO": "0"}, {"YES": "1.50", "NO": "0"}
    seen = {}
    real = v.t.request

    def spy(method, path, body=None, **kw):
        if path == BO.CREATE_PATH:
            seen["intents"] = BO.pending_intents(e.b)
            seen["registry"] = M.registry_doc(e.b).get("pending_intents")
        return real(method, path, body, **kw)
    monkeypatch.setattr(v.t, "request", spy)
    BO.begin(e)
    for s in BMK:
        e.place(s, "YES", D("0.48"), D("2"), "rn1_open")
        ws = sum((_true_worst(e, x) for x in set(e.b.d["markets"]) | {
            r["slug"] for r in e.reserved_orders()} if not CR.is_crypto(x)),
            ZERO)
        assert ws + _true_worst(e, eth) > -D("5.00")
    n = len(e._batch_q)
    assert n == 3                         # 3 x $0.96 + $1.50 < $5 <= 4 x
    assert BO.flush(e, M.log) == n
    body = _posts(v)[0][2]["orders"]
    assert len(body) == n and all(
        b["participateDontInitiate"] is True for b in body)
    assert len(seen["intents"]) == n == len(seen["registry"])
    assert not e.reserved_orders()        # booked: reservations released
    assert e.portfolio_worst() > -D("5.00")


def test_an_ambiguous_batch_keeps_counting_in_every_stop_and_is_not_resent(
        bat, monkeypatch):
    e, v = bat
    _meter(e, net="0", resid="0")
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("6.50"))
    monkeypatch.setenv(M.PORTFOLIO_STOP_ENV, "5.00")
    v.t.mode = "timeout"
    BO.begin(e)
    for s in BMK[:2]:
        e.place(s, "YES", D("0.48"), D("2"), "rn1_open")
    with pytest.raises(BO.BatchAmbiguous):
        BO.flush(e, M.log)
    assert len(_posts(v)) == 1                       # sent once
    held = e.reserved_orders()
    assert len(held) == 2 and all(r["state"] == "uncertain" for r in held)
    assert e.portfolio_worst() == -D("1.92")         # still counted
    assert e.own_resting_worst() == D("1.92")
    v.t.mode = "ok"
    BO.begin(e)
    for s in BMK[:2]:
        e.place(s, "YES", D("0.48"), D("2"), "rn1_open")   # held: refused
    assert e._batch_q == [] and BO.flush(e, M.log) == 0
    assert len(_posts(v)) == 1                       # nothing re-sent
    # the uncertain children survive a restart of the book
    again = M.Book(e.b.path)
    assert len(again.d.get("acct_reservations") or {}) == 2


def test_private_stream_alone_never_changes_the_book(eng):
    """The stream has no way to record a fill or close an order: the only
    thing the engine asks it is `proves_unchanged`, and an event, silence,
    staleness or an error all lead to the exact read / the polling path."""
    import inspect as _i
    src = _i.getsource(M)
    uses = [ln.strip() for ln in src.splitlines() if "pws." in ln]
    assert all(("proves_unchanged" in u or "on_event" in u or
                "status()" in u or "stale_s" in u or "start()" in u or
                "venue.pws" in u) for u in uses), uses
    c = _Clk()
    c.t = 100.0
    s = PWS.OrderStream(clock=c.clock)
    # nothing known, not connected: proves nothing -> polling as before
    assert s.proves_unchanged("o1", "0", 50.0) is None
    assert s.healthy() is False
    for bad in (None, {}, {"x": 1}, "junk"):
        try:
            s.ingest(bad)
        except Exception:                                # noqa: BLE001
            pytest.fail("the stream must never raise into the engine")
    assert s.proves_unchanged("o1", "0", 50.0) is None


@pytest.mark.parametrize("slots", [8, 16, 32])
def test_true_worst_case_holds_at_8_16_32_markets_with_crypto(
        stops, monkeypatch, slots):
    """N sports markets trading at once beside the crypto lane, the REAL
    order caps and clip, the exact valuation and the portfolio stop: after
    every one of 3 x 2,500 random steps the true worst case of sports, of
    crypto and of both together is inside its stop, and the true cash and
    unpaired cost are inside the per-market and campaign ceilings."""
    monkeypatch.setattr(M, "MAX_MARKETS", slots)
    monkeypatch.setattr(M, "MAX_TRACKED", 2 * slots)
    tol = D("0.000001")
    sent, low = 0, ZERO
    hit = {"spend": ZERO, "unp": ZERO}
    for seed in (1, 2, 3):
        e = stops("10.00", 6.5, 7, 1000, real_caps=True)
        assert M.rn1_max_clip() == D("2")
        sim = Sim(e, random.Random(100 * slots + seed), 1000,
                  ["sports"] * 6 + ["crypto"], n_sports=slots, sizes=(1, 2))
        for _ in range(2500):
            sim.step()
            ws, wc = sim.worst("sports"), sim.worst("crypto")
            assert ws > -D("6.5"), ws
            assert wc >= -D("7") - tol, wc
            assert ws + wc > -D("10.00"), (ws, wc)
            low = min(low, ws + wc)
            cash = unp = ZERO
            for s_, mk in e.b.d["markets"].items():
                if CR.is_crypto(s_) or mk.get("settle_px") is not None:
                    continue
                paid = D(mk["cost"]["YES"]) + D(mk["cost"]["NO"])
                rest = sum(((D(o["qty"]) - D(o["filled"])) * D(o["px"])
                            for o in mk["orders"].values() if o["open"]),
                           ZERO) + sum((D(r["px"]) * D(r["qty"])
                                        for r in e.reserved_orders(s_)), ZERO)
                u = RN1.unmatched_usd(mk["pos"], mk["cost"])
                assert paid + rest <= D(str(RN1.PER_MARKET_USD)) + tol
                assert u <= D(str(RN1.RESIDUAL_CAP_USD)) + tol
                cash += paid + rest
                unp += u
            assert cash <= D(str(RN1.TOTAL_SPEND_USD)) + tol
            assert unp <= D(str(RN1.TOTAL_UNMATCHED_USD)) + tol
            hit = {"spend": max(hit["spend"], cash),
                   "unp": max(hit["unp"], unp)}
        sent += sim.sent["sports"]
    assert sent > 150 and low < -D("8")
    assert hit["unp"] > D("3")


# =====================================================================
# 6. durable (write-ahead) reservations, crypto unpaired cap, touch gate
# =====================================================================
def test_final_round_defaults():
    assert M.RESERVATION_WAL is True
    assert CR.RA_TOUCH_GATE is True and CR.PER_MARKET_UNPAIRED_USD == ""
    assert CR.per_market_unpaired_cap() == (None, None)


def _reboot(e, v):
    """A new process on the book the old one wrote."""
    e2 = M.Engine(v, M.Book(e.b.path))
    _meter(e2, net="0", resid="0")
    return e2


def test_a_batch_killed_between_send_and_answer_is_found_on_restart(
        bat, monkeypatch):
    """Batch children are on disk before the one request leaves. The
    process dies before the answer: on restart both children are restored
    as uncertain, shown to the watchdog, counted at face value in the
    sports and the portfolio stop (exact valuation), block new openings in
    their markets, are not sent again, and other markets carry on."""
    e, v = bat
    _meter(e, net="0", resid="0")
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("6.50"))
    monkeypatch.setenv(M.PORTFOLIO_STOP_ENV, "5.00")
    on_disk = {}

    class Killed(BaseException):
        pass

    def die(method, path, body=None, **kw):
        if path == BO.CREATE_PATH:
            on_disk["res"] = dict(M.Book(e.b.path).d.get(
                "acct_reservations") or {})
            raise Killed()
        raise AssertionError(path)
    monkeypatch.setattr(v.t, "request", die)
    BO.begin(e)
    for s_ in BMK[:2]:
        e.place(s_, "YES", D("0.48"), D("2"), "rn1_open")
    with pytest.raises(Killed):
        BO.flush(e, M.log)
    assert len(on_disk["res"]) == 2          # written BEFORE the request
    e2 = _reboot(e, v)
    held = e2.reserved_orders()
    assert len(held) == 2 and all(
        r["state"] == "uncertain" and r["restored"] and r["batch"]
        for r in held)
    doc = M.registry_doc(e2.b)
    assert len(doc["reservations"]) == 2 == len(doc["pending_intents"])
    assert e2.own_resting_worst() == D("1.92")
    assert e2.own_resting_worst(lane="sports") == D("1.92")
    assert e2.portfolio_worst() == -D("1.92")
    for s_ in BMK[:2]:
        assert e2.final_gate(s_, "NO", D("0.40"), D("2"), "rn1_open") == \
            "reservation_unresolved_after_restart"
        assert BO.hold_why(e2, s_) == "batch_reservation_uncertain"
    # a third market is judged with the two children counted
    monkeypatch.setenv(M.PORTFOLIO_STOP_ENV, "3.00")
    assert str(e2.final_gate(BMK[2], "YES", D("0.60"), D("2"), "rn1_open")
               ).startswith("portfolio_loss_stop_with_resting")   # 3.12
    assert e2.final_gate(BMK[2], "YES", D("0.48"), D("2"), "rn1_open") \
        is None                                                    # 2.88
    # nothing is sent again for the held markets
    sent = []
    monkeypatch.setattr(v.t, "request", lambda *a, **k: sent.append(a) or {
        "createdOrderIds": []})
    BO.begin(e2)
    for s_ in BMK[:2]:
        e2.place(s_, "YES", D("0.48"), D("2"), "rn1_open")
    assert e2._batch_q == [] and BO.flush(e2, M.log) == 0 and sent == []
    # released only by the reconcile: a plain new boot keeps them
    assert len(_reboot(e2, v).reserved_orders()) == 2


def test_a_batch_whose_reservations_cannot_be_written_sends_nothing(
        bat, monkeypatch):
    """Review finding (fixed): the batch path saved its reservations before
    the request but let a failed save escape with the children still
    reserved in memory. Like the single-order path now: not durable, not
    sent, nothing left reserved."""
    e, v = bat
    _meter(e, net="0", resid="0")
    BO.begin(e)
    for s_ in BMK[:2]:
        e.place(s_, "YES", D("0.48"), D("2"), "rn1_open")
    assert len(e.reserved_orders()) == 2

    def boom():
        raise OSError("disk full")
    monkeypatch.setattr(e.b, "save", boom)
    assert BO.flush(e, M.log) == 0
    assert _posts(v) == [] and e.reserved_orders() == []


def test_crypto_touch_gate_off_never_reaches_a_sports_market(conc,
                                                              monkeypatch):
    e, v = conc
    monkeypatch.setattr(M, "MIN_TOUCH_QTY", D("10"))
    monkeypatch.setattr(CR, "RA_TOUCH_GATE", False)
    sel(e, v)
    e.feed_sync()
    thin = {"bid": D("0.48"), "bid_qty": D("3"), "ask": D("0.50"),
            "ask_qty": D("3")}
    # sports: the gate is exactly as it was, whatever the crypto setting
    monkeypatch.setattr(v, "top_depth", lambda slug: dict(thin))
    assert e.depth_block(SPORT, "YES") == "thin_touch:3<10"
    monkeypatch.setattr(v, "top_depth", lambda slug: None)
    assert e.depth_block(SPORT, "YES") == "depth_unknown"
    # crypto: skipped only with FRESH, valid cached depth
    monkeypatch.setattr(e, "_crypto_top_depth", lambda slug: dict(thin))
    assert e.depth_block(v.eth, "YES") is None
    monkeypatch.setattr(e, "_crypto_top_depth", lambda slug: None)
    assert e.depth_block(v.eth, "YES") == "depth_unknown"
    # ... and only in reward-aware mode with the setting off
    monkeypatch.setattr(e, "_crypto_top_depth", lambda slug: dict(thin))
    monkeypatch.setattr(CR, "RA_TOUCH_GATE", True)
    assert e.depth_block(v.eth, "YES") == "thin_touch:3<10"
    monkeypatch.setattr(CR, "RA_TOUCH_GATE", False)
    monkeypatch.setattr(CR, "RA_ON", False)
    assert e.depth_block(v.eth, "YES") == "thin_touch:3<10"


def test_the_crypto_unpaired_cap_never_loosens_a_sports_cap(conc,
                                                            monkeypatch):
    e, v = conc
    monkeypatch.setattr(CR, "LOSS_STOP_USD", D("7"))
    monkeypatch.setattr(CR, "PER_MARKET_UNPAIRED_USD", "7")
    assert CR.per_market_unpaired_cap() == (D("7"), None)
    sports_cap = D(str(RN1.RESIDUAL_CAP_USD))
    assert e.per_market_unpaired_cap(v.eth, "crypto_open") == D("7")
    for slug, stage in ((SPORT, "rn1_open"), (SPORT, "crypto_open"),
                        (v.eth, "rn1_open"), (v.btc, "crypto_open"),
                        (SPORT, "two_sided_open")):
        assert e.per_market_unpaired_cap(slug, stage) == sports_cap
    mk = e.b.m(SPORT)
    mk["pos"], mk["cost"] = {"YES": "6", "NO": "0"}, {"YES": "2.90", "NO": "0"}
    assert str(e.final_gate(SPORT, "YES", D("0.40"), D("1"), "rn1_open")
               ).startswith("per_market_unpaired:")
    # above the crypto stop, zero, negative or junk: no cap, a reason, and
    # the sports cap stays in force for the lane's own orders
    for raw in ("7.01", "0", "-1", "junk", "NaN", "Infinity"):
        monkeypatch.setattr(CR, "PER_MARKET_UNPAIRED_USD", raw)
        cap, why = CR.per_market_unpaired_cap()
        assert cap is None and why, raw
        assert e.per_market_unpaired_cap(v.eth, "crypto_open") == sports_cap
        sel(e, v)
        assert e.crypto_ra_block(v.eth, e.b.m(v.eth), time.time()) == why
    sel(e, v)
    e.step_market(v.eth)
    assert not v.orders                        # invalid value: no quote


def test_crypto_alone_keeps_its_stop_through_restarts_and_reservations(
        stops, monkeypatch):
    """Stage A alone at 10 a side, stop 7, hard budget on, the crypto
    per-market unpaired cap at 7, with write-ahead reservations and the
    process restarting on its own book again and again while orders are in
    flight: the lane's true worst case never passes -$7.00, and a market
    with a restored reservation takes no new opening."""
    monkeypatch.setattr(CR, "PER_MARKET_UNPAIRED_USD", "7")
    assert M.RESERVATION_WAL and CR.HARD_LOSS_BUDGET
    sent, low, restarts, blocked = 0, ZERO, 0, 0
    for seed in range(21, 27):
        e = stops(None, 0, 7, 1000)
        sim = Sim(e, random.Random(seed), 1000, ["crypto"])

        def restart(old, sim=sim):
            n = M.Engine(FakeVenue(), M.Book(old.b.path))
            n.since, n.pilot_block, n.daily_stopped = None, old.pilot_block, \
                old.daily_stopped
            n.account_risk = old.account_risk
            return n
        sim.restart = restart
        for _ in range(2500):
            sim.step()
            w = sim.worst("crypto")
            low = min(low, w)
            assert w >= -D("7.000001"), w
            for r in sim.e.reserved_orders():
                if r.get("restored"):
                    blocked += 1
                    assert sim.e.final_gate(
                        r["slug"], "YES", D("0.20"), D("1"),
                        "crypto_open") is not None
        sent += sim.sent["crypto"]
        restarts += sim.restarts
    assert sent > 80 and restarts > 10 and blocked > 10 and low < -D("6")


# =====================================================================
# 7. scheduler additions (emergency bucket, back-off, route caps, source
#    IP bucket, cross-service state) -- all neutral unless set
# =====================================================================
def _sched(**kw):
    c = _Clk()
    return RS.PriorityBudget(clock=c.clock, sleep=c.sleep, **kw), c


def test_scheduler_additions_are_neutral_unless_set(monkeypatch):
    for k in ("EMERGENCY_RPS", "EMERGENCY_BURST", "BACKOFF_RPS", "BACKOFF_S",
              "ROUTE_CAPS", "IP_RPS", "IP_BURST", "SHARED_URL"):
        monkeypatch.delenv("PMUS_REQ_SCHED_" + k, raising=False)
    b = RS.from_env()
    assert (b.emergency_rps, b.emergency_burst, b._etok) == (0.0, 0.0, 0.0)
    assert b.backoff_rps is None and b.route_caps == {} and b.ip_rps == 0.0
    assert b.shared_required is False and b.slow() is None
    assert b.rate() == b.rps == 1.0
    b.note_429()
    assert b.rate() == 1.0                     # no back-off rate set


@pytest.mark.parametrize("rps", [2.0, 5.0, 10.0])
def test_only_cancels_and_safety_reads_draw_the_emergency_bucket(rps):
    """Review finding (fixed): an order PLACEMENT raised to class 0 -- a
    completion sent in the safety class, a placement inside a cancel lane
    -- drew the reserved bucket. Now nothing but a cancel, a read inside a
    cancel lane and a safety read can; at 2, 5 and 10 requests a second a
    flood of everything else leaves it full."""
    b, c = _sched(rps=rps, emergency_rps=1.0, emergency_burst=4.0)
    for i in range(600):
        for cls, m, p, ln in (
                ("normal", "POST", "/v1/orders", "opening"),
                ("normal", "POST", "/v1/order/preview", "opening"),
                ("normal", "POST", "/v1/orders", "completion"),
                ("normal", "POST", "/v1/orders/batched", "completion"),
                ("critical", "GET", "/v1/order/x", None),
                ("critical", "GET", "/v1/orders/open", None),
                ("research", "GET", "/v1/incentives/earnings", None)):
            try:
                if ln:
                    with b.lane(ln, "m%d" % (i % 8)):
                        b.acquire_route(cls, m, p)
                else:
                    b.acquire_route(cls, m, p)
            except RB.BudgetDeferred:
                pass
        # a completion in the safety class, and a placement in a cancel lane
        for ctx in (b.safety(max_wait_s=0.2), b.lane("cancel", "m1")):
            try:
                with ctx:
                    b.acquire_route("normal", "POST", "/v1/orders")
                    b.acquire_route("normal", "POST", "/v1/order/preview")
            except RB.BudgetDeferred:
                pass
        c.t += 0.02
        assert b.stats["emergency_used"] == 0 and b._etok == 4.0
    # ... and the reserve is there for what it is for, at once
    for _ in range(40):                              # drain the main bucket
        b.acquire_route("critical", "GET", "/v1/order/x")
    t0 = c.t
    b.acquire_route("critical", "POST", "/v1/order/x/cancel")
    with b.lane("cancel", "m1"):
        b.acquire_route("critical", "GET", "/v1/order/x")
    with b.safety():
        b.acquire_route("safety", "GET", "/v1/portfolio/positions")
        b.acquire_route("critical", "POST", "/v1/order/y/cancel")
    assert c.t == t0 and b.stats["emergency_used"] == 4


def test_back_off_on_429_never_blocks_a_cancel():
    b, c = _sched(rps=2.0, backoff_rps=0.5, backoff_s=900.0, cooldown_s=15.0)
    for _ in range(4):
        b.acquire_route("normal", "POST", "/v1/orders")
    b.note_429()
    assert b.cooling() and b.slow() == "http_429"
    waits = []
    for _ in range(30):                      # through cool-down and after
        t0 = c.t
        b.acquire_route("critical", "POST", "/v1/order/x/cancel")
        waits.append(c.t - t0)
        with pytest.raises(RB.BudgetDeferred):
            b.acquire_route("normal", "POST", "/v1/orders")
        c.t += 0.2
    assert max(waits) <= b.cancel_wait_s + 0.11
    c.t += 20.0
    assert not b.cooling() and b.rate() == 0.5      # slow, not stopped
    b.note_429()                                    # every 429 restarts it
    c.t += 900.0
    assert b.rate() == 0.5
    c.t += 20.0
    assert b.rate() == 2.0 and b.slow() is None


def test_route_caps_never_apply_to_a_cancel_or_its_read():
    fam_c = RB.route_family("POST", "/v1/order/x/cancel")
    fam_s = RB.route_family("GET", "/v1/order/x")
    fam_o = RB.route_family("POST", "/v1/orders")
    b, c = _sched(rps=10.0, burst=20.0, route_caps={
        fam_c: 0.01, fam_s: 0.01, fam_o: 0.5})
    waits = []
    for _ in range(25):
        t0 = c.t
        b.acquire_route("critical", "POST", "/v1/order/x/cancel")
        with b.lane("cancel", "m1"):
            b.acquire_route("critical", "GET", "/v1/order/x")
        waits.append(c.t - t0)
        c.t += 0.5
    assert max(waits) <= 2 * (b.cancel_wait_s + 0.11)
    assert fam_c not in b.stats["route_capped"]
    # a capped status read outside a cancel is still never refused
    t0 = c.t
    for _ in range(3):
        b.acquire_route("critical", "GET", "/v1/order/x")
    assert c.t - t0 <= 3 * (b.status_wait_s + 0.11)
    # a capped opening IS held
    n_ok, t0 = 0, c.t
    for _ in range(20):
        try:
            b.acquire_route("normal", "POST", "/v1/orders")
            n_ok += 1
        except RB.BudgetDeferred:
            pass
    assert 0 < n_ok <= 0.5 * (c.t - t0) + 1 and n_ok < 20   # 0.5 a second
    assert b.stats["route_capped"].get(fam_o)


def test_the_source_ip_bucket_holds_only_openings_and_research():
    """Review finding (fixed): a COMPLETION was withheld while the
    source-IP bucket was under its reserve (the module text says only
    openings and research are). Public-read pressure can no longer delay a
    completion, a cancel or a status read."""
    b, c = _sched(rps=5.0, burst=10.0, ip_rps=1.0, ip_burst=4.0)
    b.note_public(100)                               # far under water
    assert b._iptok < 0
    t0 = c.t
    b.acquire_route("critical", "POST", "/v1/order/x/cancel")
    b.acquire_route("critical", "GET", "/v1/order/x")
    with b.lane("completion", "m1"):
        b.acquire_route("normal", "POST", "/v1/orders")
    assert c.t == t0
    with pytest.raises(RB.BudgetDeferred):
        with b.lane("opening", "m1"):
            b.acquire_route("normal", "POST", "/v1/orders")
    with pytest.raises(RB.BudgetDeferred):
        b.acquire_route("research", "GET", "/v1/incentives/earnings")
    assert b.stats["ip_withheld"] >= 1


def test_a_missing_or_stale_cross_service_document_means_the_slow_rate():
    b, c = _sched(rps=2.0, backoff_rps=0.5, shared_required=True,
                  shared_max_age_s=30.0)
    assert b.slow() == "shared_state_stale" and b.rate() == 0.5   # never read
    b.set_shared(RS.shared_state({"cooling_until_utc": None, "rps_cap": {}},
                                 now_utc=1000.0))
    assert b.slow() is None and b.rate() == 2.0
    c.t += 31.0                                                   # stale
    assert b.slow() == "shared_state_stale" and b.rate() == 0.5
    b.set_shared(None)                                            # unreadable
    assert b.rate() == 0.5
    assert RS.shared_state("junk") is None and RS.shared_state(None) is None
    b.set_shared(RS.shared_state({"cooling_until_utc": 2000.0}, now_utc=1000.0))
    assert b.slow() == "shared_429" and b.rate() == 0.5
    b.set_shared(RS.shared_state({"rps_cap": {"sports": 1.25}},
                                 now_utc=1000.0))
    assert b.rate() == 1.25
    # a cancel is sent whatever the document says
    b.set_shared(None)
    t0 = c.t
    b.acquire_route("critical", "POST", "/v1/order/x/cancel")
    assert c.t - t0 <= b.cancel_wait_s + 0.11
    # with a URL but no back-off rate set, "slow" is the old 1 request/s
    b2, _c2 = _sched(rps=2.0, shared_required=True)
    assert b2.rate() == 1.0


# =====================================================================
# 8. market shadow (PMUS_RN1_MKT_SHADOW) and the de-vig band
# =====================================================================
import copy as _copy  # noqa: E402

from src import pmus_market_shadow as MSH  # noqa: E402
from src import pmus_directional_alloc as DA  # noqa: E402
from tests import test_pmus_market_shadow as TSH  # noqa: E402


def test_shadow_and_band_default_off(tmp_path, monkeypatch):
    monkeypatch.delenv("PMUS_RN1_MKT_SHADOW", raising=False)
    assert M.SHARP_DEVIG_BAND is False
    assert M.sharp_band_keys(("0.4", "0.5")) == {}
    assert M.sharp_band_of({"fair_yes": "0.5"}) == (None, None, "")
    e = M.Engine(FakeVenue(), M.Book(tmp_path / "s.json"))
    assert e.mkt_shadow is None
    import threading
    assert not any(t.name == "market-shadow" for t in threading.enumerate())


class _Hostile:
    """A real-shaped venue for the shadow: the public GET works (and is
    counted like the engine's own), EVERYTHING else raises."""

    def __init__(self, pm_get):
        self._pm, self.public, self.states = pm_get, [], {}

    def gget(self, path):
        self.public.append(path)
        return self._pm(path)

    def __getattr__(self, name):
        raise AssertionError("the shadow path touched venue.%s" % name)


def test_the_shadow_inside_a_real_engine_can_reach_nothing_but_public_reads(
        tmp_path, monkeypatch):
    """Review: run inside a real Engine on a venue whose place / cancel /
    status / account / signed transport all raise. Through verification,
    pricing, modelled fills, lost verifications, read errors and an HTTP
    429 the shadow makes public GETs only and changes nothing the trading
    path reads: the book, the slots, the guard's tables, the engine's
    fair-stability history, the live verifier's state aliases."""
    sh0, clock, seen, logs, book = TSH.build(monkeypatch)
    v = _Hostile(sh0._raw_get)
    monkeypatch.setenv("PMUS_RN1_MKT_SHADOW", "spread,total")
    monkeypatch.setattr(MSH.MarketShadow, "start", lambda self: None)
    monkeypatch.setattr(RN1, "ON", True)
    v.__dict__["guard"] = None
    v.__dict__["ws"] = None
    v.__dict__["pws"] = None
    e = M.Engine(v, M.Book(tmp_path / "s.json"))
    sh = e.mkt_shadow
    assert isinstance(sh, MSH.MarketShadow) and e.mkt is None
    # the only way from the shadow to the venue is the public GET itself
    assert sh._raw_get.__self__ is v and sh._raw_get.__func__ is \
        _Hostile.gget
    held = list(vars(sh).values()) + list(vars(sh.verifier).values())
    assert not any(isinstance(x, (M.Engine, M.Book)) or x is v
                   for x in held)
    sh.clock = sh.verifier.clock = clock
    sh.verifier.gamma_get = sh0.verifier.gamma_get
    sh._clob = sh0._clob
    sh.log = lambda kind, **kw: logs.append((kind, kw))
    # engine state the shadow must never touch, with a LIVE alias for the
    # very market the shadow also follows
    mk = e.b.m(SPORT)
    mk["pos"], mk["cost"] = {"YES": "2", "NO": "0"}, {"YES": "0.9", "NO": "0"}
    mk["tf_fair_hist"] = [[1.0, "0.5"]]
    live_alias = {TSH.ML.replace("aec-", "asc-") + "-neg-1pt5": TSH.ML}
    monkeypatch.setattr(MH, "_SIBLING", dict(live_alias))
    before = (_copy.deepcopy(e.b.d), e.active(), e.slots_used(),
              dict(MH._SIBLING))
    n_rows = 0
    for i in range(8):
        if i == 3:
            book["intl"] = (0.40, 0.60)               # wide: no fair
        if i == 4:
            book["us"] = (0.40, 0.42)                 # modelled fill
        if i == 5:                                    # verification lost
            sh.verifier._read_at.clear()
            monkeypatch.setattr(sh.verifier, "gamma_get", lambda p: [])
        n_rows += sh.tick(sleep=lambda s: None)
        clock.t += 20
    assert n_rows > 0 and TSH.rows(logs)
    # an HTTP 429 from the venue: the shadow stops reading, and only it
    err = OSError("too many")
    err.code = 429
    monkeypatch.setattr(v, "_pm", lambda p: (_ for _ in ()).throw(err))
    sh.verifier._read_at.clear()
    sh._slate_at = -1e18
    with pytest.raises(OSError):          # the shadow's own loop logs it
        sh.tick(sleep=lambda s: None)
    assert sh.paused() and sh.stats["http_429"] == 1
    n = len(v.public)
    for _ in range(5):
        clock.t += 20
        assert sh.tick(sleep=lambda s: None) == 0
    assert len(v.public) == n                         # not one more read
    clock.t += sh.pause_s
    assert not sh.paused()
    after = (e.b.d, e.active(), e.slots_used(), dict(MH._SIBLING))
    assert after[0] == before[0] and after[1:] == before[1:]
    assert e.guard is None and e.mkt is None
    assert all(p.startswith(("/v1/events?", "/v1/events/slug/",
                             "/v1/markets/")) for p in v.public)
    json.dumps(sh.status(), default=str)
    assert sh.status()["places_orders"] is False


def test_the_shadow_verifier_never_removes_a_live_state_alias(monkeypatch):
    """Review finding (fixed): the shadow's own verifier registered no
    state alias but still REMOVED the shared one when it lost a
    verification, dropped an event on a read error or expired a market --
    taking the late-cutoff state away from a line market the live path
    holds. An instance that registers nothing now removes nothing."""
    sh, clock, seen, logs, _b = TSH.build(monkeypatch)
    sh.tick(sleep=lambda s: None)
    slugs = list(sh.verifier.res)
    assert slugs
    live = {s: TSH.ML for s in slugs}
    monkeypatch.setattr(MH, "_SIBLING", dict(live))
    sh.verifier._drop_event(TSH.EV, "read_error:X")          # read error
    assert MH._SIBLING == live
    sh.verifier._read_at.clear()
    clock.t += 200
    sh.tick(sleep=lambda s: None)                            # verified again
    monkeypatch.setattr(sh.verifier, "gamma_get", lambda p: [])
    sh.verifier._read_at.clear()
    clock.t += 200
    sh.tick(sleep=lambda s: None)                            # lost
    assert not sh.verifier.res and MH._SIBLING == live
    sh.verifier.res = {s: {"t": -1e9, "event": "gone"} for s in slugs}
    sh.verifier._expire(set())                               # expired
    assert MH._SIBLING == live
    # the LIVE verifier still cleans up after itself
    mt, _g = mkt_make(monkeypatch, kinds="moneyline,spread,total")
    assert MH._SIBLING
    mt._drop_event(EV, "read_error:X")
    assert MH._SIBLING == {}


def test_the_shadow_paces_its_venue_reads_whatever_the_latency(monkeypatch):
    """Review finding (fixed): a tick read every market's book back to
    back, as fast as the venue answered, on the same source IP as the
    trading loop. Every venue read is now at least MIN_GAP_S after the
    last: at most 4 a second at the default, 24 markets or 2,400."""
    sh, clock, seen, logs, _b = TSH.build(monkeypatch)
    assert sh.min_gap_s == 0.25
    slept, t = [], [0.0]
    monkeypatch.setattr(MSH.time, "monotonic", lambda: t[0])

    def sleep(s):
        slept.append(s)
        t[0] += s
    stamps = []
    raw = sh._raw_get

    def stamped(path):
        stamps.append(t[0])
        return raw(path)
    sh._raw_get = stamped
    for _ in range(6):
        sh.tick(sleep=sleep)
        clock.t += 20
        sh.verifier._read_at.clear()
        sh._slate_at = -1e18
    gaps = [b - a for a, b in zip(stamps, stamps[1:])]
    assert len(stamps) >= 18 and min(gaps) >= 0.25 - 1e-9
    assert sh.stats["venue_reads"] == len(stamps)
    # five failures in a row stop it as well
    monkeypatch.setattr(sh, "_raw_get", lambda p: (_ for _ in ()).throw(
        OSError("down")))
    for _ in range(5):
        with pytest.raises(OSError):
            sh._paced_get("/v1/markets/x/book")
    assert sh.paused() and sh.stats["pauses"] == 1
    with pytest.raises(MSH.MarketShadow.Paused):
        sh._paced_get("/v1/markets/x/book")


def test_shadow_reads_are_in_the_engines_gateway_counters():
    v = M.Venue.__new__(M.Venue)
    v.gw = type("G", (), {"http_get_json": staticmethod(lambda p: {})})()
    sh = MSH.MarketShadow(v.gget, lambda p: [], lambda p: {},
                          kinds=("spread",))
    sh._sleep = lambda s: None
    sh._paced_get("/v1/markets/asc-nba-a-b-2026-11-29-neg-1pt5/book")
    sh._paced_get("/v1/events/slug/nba-a-b-2026-11-29")
    assert sum(v._gw_stats["by_route"].values()) == 2


def test_shadow_tick_costs_milliseconds_of_cpu_at_24_markets(monkeypatch):
    """The tick runs on its own daemon thread, off the order path; this
    bounds what it can take from the trading loop through the interpreter
    lock: CPU per tick with instant readers, 24 markets."""
    sh, clock, seen, logs, _b = TSH.build(monkeypatch)
    sh.tick(sleep=lambda s: None)
    one = dict(next(iter(sh.verifier.res.values())))
    tg = dict(next(iter(sh.verifier._targets.values())))
    for i in range(24):
        s = "asc-nba-t%02d-u%02d-2026-11-29-neg-1pt5" % (i, i)
        sh.verifier.res[s] = dict(one, event="nba-t%02d-u%02d-2026-11-29"
                                  % (i, i))
        sh.verifier._targets[s] = dict(tg, slug=s, event=sh.verifier.res[
            s]["event"])
    sh.max_markets = 24
    sh.verifier._want = {}
    sh._slate_at = clock.t
    best = 9e9
    for _ in range(5):
        clock.t += 20
        t0 = time.process_time()
        n = sh.tick(sleep=lambda s: None)
        best = min(best, time.process_time() - t0)
    assert n == 24 and best < 0.05, best


@pytest.mark.parametrize("seed", range(4))
def test_the_devig_band_can_only_tighten_a_sportsbook_fair(monkeypatch,
                                                           seed):
    """PMUS_SHARP_DEVIG_BAND=1: whatever band is stored, the conservative
    fair is never above the point fair for YES nor above (1 - point) for
    NO -- a band that does not contain the point fair, or is missing, is
    refused outright. With the flag off the consumer is the point fair."""
    rng = random.Random(seed)
    for _ in range(500):
        p = D(rng.randrange(5, 96)) / 100
        lo = p + D(rng.randrange(-8, 9)) / 100
        hi = p + D(rng.randrange(-8, 9)) / 100
        st = {"fair_yes": str(p), "fair_yes_lo": str(lo),
              "fair_yes_hi": str(hi)}
        monkeypatch.setattr(M, "SHARP_DEVIG_BAND", False)
        bd = M.sharp_band_of(st)
        old = DA.probability(st["fair_yes"], bd[0], bd[1])
        assert DA.fair_for(old, "YES") == p and \
            DA.fair_for(old, "NO") == 1 - p
        monkeypatch.setattr(M, "SHARP_DEVIG_BAND", True)
        bd = M.sharp_band_of(st)
        new = DA.probability(st["fair_yes"], bd[0], bd[1])
        if new is None:
            assert not (0 < lo <= p <= hi < 1)       # refused: no bid
            continue
        assert DA.fair_for(new, "YES") <= DA.fair_for(old, "YES")
        assert DA.fair_for(new, "NO") <= DA.fair_for(old, "NO")
    assert M.sharp_band_of({"fair_yes": "0.5"}) is None      # no band


# =====================================================================
# 9. atomic placement, adaptive rate, private-stream wire correction
# =====================================================================
@pytest.mark.parametrize("rps", [1.0, 2.0])
def test_an_atomic_placement_never_takes_the_cancel_reserve(rps):
    """sequence(n): all n tokens or nothing, always above the cancel
    reserve, never from the emergency bucket; a cancel right after it goes
    at once; a refused sequence sent nothing and wasted no preview."""
    b, c = _sched(rps=rps, emergency_rps=0.5, emergency_burst=4.0)
    rng = random.Random(int(rps))
    sent = {"preview": 0, "order": 0, "deferred": 0}
    for i in range(500):
        kind = "completion" if i % 6 == 0 else "opening"
        try:
            with b.sequence(2, kind, "m%d" % (i % 8)):
                assert b._tokens >= b.cancel_reserve - 1e-9
                b.acquire_route("normal", "POST", "/v1/order/preview")
                sent["preview"] += 1
                b.acquire_route("normal", "POST", "/v1/orders")
                sent["order"] += 1
        except RB.BudgetDeferred:
            sent["deferred"] += 1
        assert b._etok == 4.0 and b.stats["emergency_used"] == 0
        t0 = c.t
        used = b.stats["emergency_used"]
        b.acquire_route("critical", "POST", "/v1/order/x/cancel")
        assert c.t == t0                              # never delayed
        b._etok = 4.0
        b.stats["emergency_used"] = used
        c.t += rng.choice([0.0, 0.2, 0.7])
    assert sent["preview"] == sent["order"] > 50      # no wasted preview
    assert sent["order"] + sent["deferred"] == 500
    st = b.stats["by_priority"]
    assert st["completion"] > 0 and st["opening"] > 0
    # a preview the venue refuses returns the order's token
    c.t += 30
    with b._lock:
        b._refill()
    tok = b._tokens
    with b.sequence(2, "opening", "m1"):
        b.acquire_route("normal", "POST", "/v1/order/preview")
    assert b._tokens == tok - 1 and b.stats["sequence_returned"] == 1


def test_placement_context_is_a_plain_lane_unless_the_flag_is_set(
        monkeypatch):
    b, _c = _sched()
    t = types.SimpleNamespace(budget=b)
    monkeypatch.delenv("PMUS_REQ_SCHED_ATOMIC_PLACE", raising=False)
    assert type(RS.placement(t, "opening", "m")).__name__ == "_Lane"
    monkeypatch.setenv("PMUS_REQ_SCHED_ATOMIC_PLACE", "1")
    assert type(RS.placement(t, "opening", "m")).__name__ == "_Sequence"
    plain = types.SimpleNamespace(budget=RB.RequestBudget())
    assert type(RS.placement(plain, "opening", "m")).__name__ == "_Null"
    assert M.SKIP_PREVIEW is False


def test_the_adaptive_ceiling_only_ever_lowers_the_rate():
    b, c = _sched(rps=2.0, adaptive=True, cooldown_s=15.0)
    rng = random.Random(3)
    cuts = 0
    for _ in range(3000):
        if rng.random() < 0.02:
            b.note_429()
            cuts += 1
        c.t += rng.choice([1.0, 5.0, 60.0])
        assert 0.25 - 1e-9 <= b.rate() <= 2.0
        t0 = c.t
        b.acquire_route("critical", "POST", "/v1/order/x/cancel")
        assert c.t - t0 <= b.cancel_wait_s + 0.11
    assert cuts > 20 and b.stats["adaptive_cuts"] > 5
    c.t += 3600 * 2
    assert b.rate() == 2.0 and b.ceiling() is None
    off, _c2 = _sched(rps=2.0)
    off.note_429()
    assert off.ceiling() is None and off.rate() == 2.0


def test_the_private_stream_proves_nothing_without_a_fresh_full_snapshot():
    """Rejected connection, no snapshot, a partial snapshot, a stale one:
    `proves_unchanged` is None (polling as before). The only outbound
    frame is `subscribe`."""
    assert PWS.OUTBOUND_FRAME_KEYS == frozenset({"subscribe"})
    with pytest.raises(Exception):
        PWS.guard_outbound({"heartbeat": {}})
    for bad in ({"order": {}}, {"cancel": {}}, {"unsubscribe": {}}):
        with pytest.raises(Exception):
            PWS.guard_outbound(bad)
    c = _Clk()
    c.t = 100.0
    s = PWS.OrderStream(clock=c.clock)
    s.connected = True
    s.note_alive()
    assert s.healthy() is False                       # no snapshot at all
    assert s.proves_unchanged("o1", "0", 99.0) is None
    for _ in range(PWS.REJECT_AFTER):
        s.ingest({"error": "invalid_message"})
    assert s.rejected and s.healthy() is False
    assert s.proves_unchanged("o1", "0", 99.0) is None
    # a snapshot aged past its limit proves nothing even with pongs
    s2 = PWS.OrderStream(clock=c.clock)
    s2.connected = True
    s2.snapshot_t = s2.last_snapshot_t = c.t
    s2._rows["o1"] = {"state": "ORDER_STATE_NEW", "cumQuantity": "0"}
    s2.note_alive()
    c.t += PWS.SNAPSHOT_MAX_AGE_S + 1
    s2.note_alive()
    assert s2.healthy() is False
    assert s2.proves_unchanged("o1", "0", c.t - 1) is None


# =====================================================================
# 10. crypto lane window (PMUS_CRYPTO_LANE_WINDOW): crypto alone while
#     sports is locked
# =====================================================================
from tests.test_pmus_durable_reservations import capped, win  # noqa: E402,F401

LINE = "asc-nba-lal-mem-2026-11-29-neg-1pt5"


def _lane(e, v, monkeypatch, a=-60, b=3600):
    monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "1")
    monkeypatch.setattr(CR, "LANE_WINDOW", win(a, b))
    ra_arm(monkeypatch)
    sel(e, v)
    e.feed_sync()


def test_lane_window_default_unset_and_timezone_less_is_closed():
    now = time.time()
    assert CR.LANE_WINDOW == "" and not CR.lane_window(now)["set"]
    from datetime import datetime, timedelta, timezone
    n = datetime.now(timezone.utc)
    naive = "window:%s/%s" % (
        (n - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S"),
        (n + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S"))
    for bad in (naive, naive.replace("/", "Z/", 1), "window:/", "window:",
                "WINDOW", "window:2026-11-30T08:00:00Z",
                win(-60, 3600).replace("window:", "win:"),
                win(-60, 86400 + 61), win(10, 10)):
        w = CR.lane_window(now, bad)
        assert w["set"] and not w["open"], bad
        assert w["why"] == "lane_window_invalid", bad
    assert CR.lane_window(now, win(-60, 3600))["open"]


def test_no_sports_order_of_any_kind_passes_the_lock_through_the_lane(
        capped, monkeypatch):
    """With the lane window in force: every sports stage, a sports stage on
    a crypto market, a crypto stage on a sports / line / BTC market, a
    taker, and a batch child are all still refused by the account lock or
    the lane's own choke point. Only the lane's own maker order goes."""
    e, v = capped
    _lane(e, v, monkeypatch)
    monkeypatch.setattr(e, "depth_block", lambda *a, **k: None)
    monkeypatch.setattr(e, "scope_block", lambda *a, **k: None)
    monkeypatch.setattr(e, "account_fresh", lambda: True)
    monkeypatch.setattr(M, "ALLOW_TAKER", True)
    assert e.crypto_lane_active(time.time())
    out = logs(monkeypatch)
    cases = []
    for stage in ("rn1_open", "rn1_extend", "two_sided_open",
                  "two_sided_open_rewarded", "two_sided_extend",
                  "two_sided_complete", "two_sided_complete_taker",
                  "two_sided_exit", "crypto_open", "crypto_complete"):
        for slug in (SPORT, LINE, v.btc):
            cases.append((slug, stage, True))
    for stage in ("rn1_open", "two_sided_complete", "two_sided_exit"):
        cases.append((v.eth, stage, True))
    for stage in CR.STAGES:
        cases.append((v.eth, stage, False))               # taker
    for slug, stage, po in cases:
        e.place(slug, "YES", D("0.44"), D("2"), stage, post_only=po)
    assert not v.orders, [o for o in v.orders.values()]
    kinds = {k for k, _kw in out if k.startswith("place_refused")}
    assert kinds <= {"place_refused_submission_lock", "place_refused_crypto",
                     "place_refused_stale_completion"}
    # a batch child is judged at the same lock line
    monkeypatch.setattr(BO, "ON", True)
    BO.begin(e)
    e.place(SPORT, "YES", D("0.44"), D("2"), "rn1_open")
    assert e._batch_q == []
    e._batch_q = None
    # ... while the lane's own maker order is sent
    e.place(v.eth, "YES", D("0.47"), D("10"), "crypto_open")
    assert [o["stage"] for o in v.orders.values()] == ["crypto_open"]


@pytest.mark.parametrize("what,flat", [
    ("nothing", True),
    ("paired_awaiting_settlement", True),
    ("settled_unpaired", True),
    ("open_order", False), ("open_completion", False),
    ("unpaired", False), ("unpaired_closed_unsettled", False),
    ("reservation", False), ("restored_reservation", False),
    ("line_market_unpaired", False), ("unreadable", False)])
def test_sports_flat_is_judged_at_the_gate_for_every_crypto_order(
        capped, monkeypatch, what, flat):
    e, v = capped
    _lane(e, v, monkeypatch)
    mk = e.b.m(SPORT)
    if what == "paired_awaiting_settlement":
        mk.update(pos={"YES": "4", "NO": "4"},
                  cost={"YES": "1.9", "NO": "1.9"}, done=True)
    elif what == "settled_unpaired":
        mk.update(pos={"YES": "4", "NO": "0"},
                  cost={"YES": "1.9", "NO": "0"}, done=True, settle_px="0")
    elif what in ("open_order", "open_completion"):
        mk["orders"]["s"] = {"side": "YES", "px": "0.4", "qty": "2",
                             "filled": "0", "open": True,
                             "stage": "rn1_open" if what == "open_order"
                             else "two_sided_complete"}
    elif what == "unpaired":
        mk.update(pos={"YES": "2", "NO": "0"}, cost={"YES": "0.9", "NO": "0"})
    elif what == "unpaired_closed_unsettled":
        mk.update(pos={"YES": "2", "NO": "0"},
                  cost={"YES": "0.9", "NO": "0"}, done=True)
    elif what == "reservation":
        e.reserve_order(SPORT, "YES", D("0.4"), D("2"), "rn1_open")
    elif what == "restored_reservation":
        e.reserve_order(SPORT2, "YES", D("0.4"), D("2"), "rn1_open")
        e.b.save()
        e2 = M.Engine(v, M.Book(e.b.path))
        assert e2.reserved_orders()[0]["restored"]
        assert e2.sports_flat() == "sports_reservation:" + SPORT2
        assert not e2.crypto_lane_active(time.time())
    elif what == "line_market_unpaired":
        e.b.m(LINE).update(pos={"YES": "0", "NO": "2"},
                           cost={"YES": "0", "NO": "0.9"})
    elif what == "unreadable":
        mk["pos"] = {"YES": "junk", "NO": "0"}
    assert (e.sports_flat() is None) is flat
    assert e.crypto_lane_active(time.time()) is flat
    n = len(v.orders)
    e.place(v.eth, "YES", D("0.47"), D("10"), "crypto_open")
    assert (len(v.orders) == n + 1) is flat
    if not flat:
        assert e.crypto_lane_permit(time.time()) is not None


def test_the_lane_needs_the_lock_at_exactly_one_and_its_own_arming(
        capped, monkeypatch):
    e, v = capped
    _lane(e, v, monkeypatch)
    now = time.time()
    assert e.crypto_lane_active(now)
    from tests.test_pmus_durable_reservations import win as _w
    for raw in ("", "0", "runtime", _w(-60, 3600), _w(-7200, -3600), "2",
                "yes"):
        monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, raw)
        assert not e.crypto_lane_active(now), raw
        assert e.crypto_lane_permit(now) is not None, raw
    monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "1")
    assert e.crypto_lane_active(now)
    # halt, latch, arm key, approval and mode still gate the order itself
    monkeypatch.setattr(e, "depth_block", lambda *a, **k: None)
    for breaker in ("halt", "latch", "arm", "approval_window", "mode"):
        n = len(v.orders)
        with monkeypatch.context() as m:
            if breaker == "halt":
                m.setattr(e, "shared_halt", lambda: "HALT")
            elif breaker == "latch":
                e.b.d["safety_latch"] = {"why": "x", "id": "1"}
            elif breaker == "arm":
                m.delenv(CR.ARM_ENV)
            elif breaker == "approval_window":
                m.setenv(CR.APPROVAL_ENV, json.dumps(approval(
                    not_after=(datetime_now_iso(-10)))))
            elif breaker == "mode":
                m.setattr(CR, "RA_ON", False)
            e.place(v.eth, "YES", D("0.47"), D("10"), "crypto_open")
            assert len(v.orders) == n, breaker
        e.b.d["safety_latch"] = None
    # the approval must repeat the window: another window disarms
    monkeypatch.setattr(CR, "LANE_WINDOW", win(-30, 1800))
    assert CR.arm_state(time.time())["why"] == "approval_mismatch:reward_aware"


def datetime_now_iso(delta_s):
    from datetime import datetime, timedelta, timezone
    return (datetime.now(timezone.utc) + timedelta(seconds=delta_s)
            ).isoformat()


def test_the_window_end_and_a_lock_change_cancel_the_lanes_orders(
        capped, monkeypatch):
    e, v = capped
    _lane(e, v, monkeypatch)
    e.enforce_lock()
    e.step_market(v.eth)
    assert len(v.live(v.eth)) == 2
    doc = M.registry_doc(e.b)
    assert doc["submission_disabled"] is False
    assert doc["sports_submission_disabled"] is True
    assert doc["crypto_lane_window"] is True
    assert doc["submission_enabled_for"] == ["crypto_open", "crypto_complete"]
    assert {r["venue_order_id"] for r in doc["orders"]} == set(v.live())
    monkeypatch.setattr(CR, "LANE_WINDOW", win(-3600, -1))       # ended
    e.enforce_lock()
    assert not v.live()
    doc = M.registry_doc(e.b)
    assert doc["submission_disabled"] is True
    assert "sports_submission_disabled" not in doc
    assert "crypto_lane_window" not in doc


def test_registry_is_unchanged_without_a_lane_window(capped, monkeypatch):
    e, v = capped
    monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "1")
    e.enforce_lock()
    doc = M.registry_doc(e.b)
    assert doc["submission_disabled"] is True
    assert not ({"sports_submission_disabled", "crypto_lane_window",
                 "submission_enabled_for"} & set(doc))
    # a safety latch is "disabled" whatever the lane window says
    _lane(e, v, monkeypatch)
    e.enforce_lock()
    e.b.d["safety_latch"] = {"why": "x", "id": "1"}
    doc = M.registry_doc(e.b)
    assert doc["submission_disabled"] is True
    assert "crypto_lane_window" not in doc


def test_sports_gets_no_new_exposure_while_the_crypto_lane_is_not_flat(
        capped, monkeypatch):
    """Review finding (fixed): inside its window the crypto lane is sized
    against the FULL loss room, no sports stop reserved. Nothing stopped a
    sports window from then opening on top of crypto inventory that could
    still lose its whole stop. With a lane window configured, a sports
    opening is refused while the crypto lane holds an open order, unpaired
    inventory or a reservation; sports completions are not."""
    e, v = capped
    _lane(e, v, monkeypatch)
    assert e.crypto_shared_room() == D("1000")           # full room
    e.step_market(v.eth)
    yes = next(k for k, o in v.live(v.eth).items() if o["side"] == "YES")
    v.fill(yes)
    e.step_market(v.eth)
    # the owner now opens a sports window
    monkeypatch.delenv(M.SUBMISSION_LOCK_ENV)
    assert not e.crypto_lane_active(time.time())
    assert e.crypto_shared_room() == max(D(0), D("1000") - D(str(
        M.PILOT_LOSS_USD)))
    got = e.final_gate(SPORT, "YES", D("0.44"), D("2"), "rn1_open")
    assert str(got).startswith("crypto_lane_not_flat:crypto_"), got
    mk = e.b.m(SPORT2)
    mk["pos"], mk["cost"] = {"YES": "2", "NO": "0"}, {"YES": "0.9", "NO": "0"}
    assert e.final_gate(SPORT2, "NO", D("0.45"), D("2"),
                        "two_sided_complete") is None
    # crypto flat again (settled): sports opens as usual
    for s_, m_ in e.b.d["markets"].items():
        if CR.is_crypto(s_):
            for o in m_["orders"].values():
                o["open"] = False
            m_["settle_px"], m_["done"] = "1", True
    assert e.crypto_flat() is None
    assert e.final_gate(SPORT, "YES", D("0.44"), D("2"), "rn1_open") is None
    # without a lane window configured nothing of this applies
    monkeypatch.setattr(CR, "LANE_WINDOW", "")
    e.b.m(v.sol)["pos"] = {"YES": "3", "NO": "0"}
    assert e.final_gate(SPORT, "YES", D("0.44"), D("2"), "rn1_open") is None


@pytest.mark.parametrize("room", ["1000", "7.24", "5.00", "0.10"])
def test_sequential_stage_a_stays_inside_its_stop_and_the_room(
        stops, monkeypatch, room):
    """Sports locked and flat, the lane window in force, no sports stop
    reserved: through in-flight orders, restarts and adverse settlements
    the lane's true worst case stays inside min($7 stop, lifetime room);
    with less room than one contract it rests nothing."""
    monkeypatch.setattr(CR, "ON", True)
    monkeypatch.setattr(CR, "RA_ON", True)
    monkeypatch.setattr(CR, "PER_MARKET_UNPAIRED_USD", "7")
    monkeypatch.setattr(CR, "LANE_WINDOW", win(-60, 3600))
    monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "1")
    sent, low, restarts = 0, ZERO, 0
    for seed in (31, 32, 33):
        e = stops(None, 6.5, 7, room)
        assert e.crypto_lane_active(time.time())
        sim = Sim(e, random.Random(seed), room, ["crypto"])
        assert e.crypto_shared_room() == D(room)        # nothing reserved

        def restart(old, sim=sim):
            n = M.Engine(FakeVenue(), M.Book(old.b.path))
            n.since, n.pilot_block, n.daily_stopped = None, old.pilot_block, \
                old.daily_stopped
            n.account_risk = old.account_risk
            return n
        sim.restart = restart
        for _ in range(2000):
            before = sim.sent["crypto"]
            sim.step()
            w = sim.worst("crypto")
            low = min(low, w)
            assert w >= -D("7.000001")
            if sim.sent["crypto"] > before:
                assert sim.open_worst("crypto") >= \
                    -max(ZERO, sim.room_now()) - D("0.000001")
            assert sim.e.sports_flat() is None
        sent += sim.sent["crypto"]
        restarts += sim.restarts
    if D(room) < D("0.20"):                 # under one contract at 0.20
        assert sent == 0 and low == 0
    else:
        assert sent > 10 and low < 0
        assert low >= -min(D("7"), D(room)) - D("0.000001") or D(room) > 7


# =====================================================================
# 11. batch id read-back, public read-rate pause
# =====================================================================
def test_public_rate_pause_keeps_a_held_markets_game_clock_fresh(
        tmp_path, monkeypatch):
    """Review finding (fixed): PMUS_TWO_SIDED_PUBLIC_RPS_MAX pauses
    selection -- and selection is what reads the live list while the slots
    are not full, so a HELD market's game state (late cutoff, ended) went
    stale for as long as the pause lasted. The paused pass now still makes
    that one read; with nothing held it makes none; nothing is selected."""
    assert M.PUBLIC_RPS_MAX == 0
    monkeypatch.setattr(M, "PUBLIC_RPS_MAX", 5.0)
    monkeypatch.setattr(M, "LATE_CUTOFF", True)
    monkeypatch.setenv(M.ENABLED_ENV, "YES")
    v = FakeVenue()
    reads = []
    v.public_recent_rps = lambda: 9.0
    v.live_sports = lambda: reads.append(1) or []
    e = M.Engine(v, M.Book(tmp_path / "s.json"))
    monkeypatch.setattr(e, "slate_targets",
                        lambda: pytest.fail("selection ran while paused"))
    e.select(v.account())
    assert reads == []                         # nothing held: no read
    e.b.m(SPORT)
    e.select(v.account())
    assert reads == [1] and e.active() == [SPORT]
    v.public_recent_rps = lambda: 4.0          # under the limit: selects
    monkeypatch.setattr(e, "slate_targets", lambda: [])
    e.select(v.account())


def test_a_batch_whose_ids_do_not_match_books_nothing_and_latches(
        bat, monkeypatch):
    """The venue returns the ids in another order: every returned id is
    cancelled by id, nothing is booked from the answer, the children stay
    reserved (and counted), the safety latch is set, nothing is re-sent.
    In request order with matching records the batch books as before."""
    e, v = bat
    _meter(e, net="0", resid="0")
    recs = {}
    real = v.t.request

    def swap(method, path, body=None, **kw):
        out = real(method, path, body, **kw)
        if path == BO.CREATE_PATH:
            for b_, oid in zip(body["orders"], out["createdOrderIds"]):
                recs[oid] = dict(b_)
            out = {"createdOrderIds": list(reversed(out["createdOrderIds"]))}
        return out
    monkeypatch.setattr(v.t, "request", swap)
    v.q1._order_status = lambda t, oid: recs[oid]
    BO.begin(e)
    e.place(BMK[0], "YES", D("0.48"), D("2"), "rn1_open")
    e.place(BMK[1], "YES", D("0.47"), D("2"), "rn1_open")
    with pytest.raises(BO.BatchAmbiguous):
        BO.flush(e, M.log)
    assert e.safety_latch()["why"] == "BATCH_ID_ORDER_UNVERIFIED"
    assert not any(o.get("open") for m_ in e.b.d["markets"].values()
                   for o in m_["orders"].values())
    assert all(not o["open"] for o in v.orders.values())     # cancelled
    assert len(e.reserved_orders()) == 2
    assert e.own_resting_worst() == D("1.90")
    n = len(_posts(v))
    e.place(BMK[2], "YES", D("0.48"), D("2"), "rn1_open")    # latched
    assert len(_posts(v)) == n and len(v.orders) == 2
    # a record that lacks a field is not taken on trust either
    body = dict(next(iter(recs.values())))
    assert BO.record_matches(body, body) is None
    for k in ("marketSlug", "price", "quantity"):
        short = {x: y for x, y in body.items() if x != k}
        assert BO.record_matches(short, body) is not None
    assert BO.record_matches(None, body) == "unreadable"


# =====================================================================
# 12. market-types probe bound and book fair mode
# =====================================================================
def test_max_active_bounds_live_line_markets_at_selection_and_at_the_gate(
        mkt_eng, monkeypatch):
    e, v, mt, g = mkt_eng
    assert MH.MarketTypes.__init__ and mt.max_active == 0     # default
    acct = v.account()
    mt.max_active = 1
    for s in (SPREAD, TOTAL, ML):
        e.b.d["markets"].pop(s, None)
    others = [s for s in e.active() if MH.is_non_moneyline(s)]
    for s in others:
        e.b.d["markets"][s]["done"] = True
    assert e.final_gate(SPREAD, "YES", "0.40", "1", OPEN) is None
    assert SPREAD in e.active()
    # a second line market: refused at selection ...
    assert e.mkt_event_full(TOTAL) is True
    assert e._try_select(TOTAL, acct, None) is False
    # ... and, were it in the book anyway, at the gate (both of them)
    e.b.m(TOTAL)
    assert e.final_gate(TOTAL, "YES", "0.40", "1", OPEN) == \
        "market_type:max_active:1"
    assert e.final_gate(SPREAD, "YES", "0.40", "1", OPEN) == \
        "market_type:max_active:1"
    # a moneyline is not counted and not bounded by it
    assert e.final_gate(ML, "YES", "0.40", "1", OPEN) is None
    # completions are never refused
    mk = e.b.m(TOTAL)
    mk["pos"], mk["cost"] = {"YES": "2", "NO": "0"}, {"YES": "0.8", "NO": "0"}
    assert e.final_gate(TOTAL, "NO", "0.50", "2",
                        "two_sided_complete") is None
    monkeypatch.setenv("PMUS_RN1_MKT_MAX_ACTIVE", "junk")
    mt2, _g = mkt_make(monkeypatch, kinds="moneyline,spread,total")
    assert mt2.max_active == 1                      # unreadable = tightest


@pytest.mark.parametrize("seed", range(3))
def test_book_fair_mode_only_widens_the_band(monkeypatch, seed):
    """`book` mode never judges a bid against a better fair than `mid`
    mode: the band can only widen (so the same bid is refused or lower).
    It does admit a wider international book (up to BOOK_MAX_WIDTH) that
    `mid` mode refuses outright -- priced against the book's own bid."""
    monkeypatch.setenv("PMUS_RN1_MKT_FAIR_MODE", "book")
    mt, g = mkt_make(monkeypatch, kinds="moneyline,spread,total")
    assert mt.fair_mode == "book" and mt.max_intl_spread == 0.08
    rng = random.Random(seed)
    tok = mt.token(SPREAD)
    for _ in range(300):
        b = D(rng.randrange(20, 70)) / 100
        a = b + D(rng.randrange(1, 9)) / 100
        g.intl.q[tok] = {"bid": b, "ask": a, "t": mt.clock()}
        lo = D(rng.randrange(15, 80)) / 100
        hi = lo + D(rng.randrange(0, 6)) / 100
        lo2, hi2, src = mt.widen_band(SPREAD, g, lo, hi, "intl")
        assert lo2 <= lo and hi2 >= hi and lo2 <= b and hi2 >= a
        assert mt.widen_band(ML, g, lo, hi, "intl") == (lo, hi, "intl")
    g.intl.q.pop(tok)
    assert mt.widen_band(SPREAD, g, D("0.4"), D("0.5"), "intl") == \
        (D("0.4"), D("0.5"), "intl")
    monkeypatch.setenv("PMUS_RN1_MKT_FAIR_MODE", "nonsense")
    mt3, _g3 = mkt_make(monkeypatch, kinds="moneyline,spread,total")
    assert mt3.fair_mode == "mid" and mt3.max_intl_spread == 0.03


# =====================================================================
# 13. scale allocator fails closed
# =====================================================================
from tests import test_pmus_sports_scale as TSC  # noqa: E402


def test_an_allocator_error_withholds_openings_never_completions(
        eng, monkeypatch, capsys):
    """Any allocator failure: no market opens or extends (resting opening
    bids are pulled), a completion is still placed, and it recovers on the
    next good calculation. No error path leaves openings unrationed."""
    e, v = eng
    mk = TSC._cfg(e, v, monkeypatch, 8)[:4]
    for s in mk:
        e.b.m(s)
    e.step_market(mk[0])
    assert TSC._resting(e, mk) == [mk[0]]
    # a market holding a lone leg: its completion must keep working
    m1 = e.b.m(mk[1])
    m1["pos"], m1["cost"] = {"YES": "2", "NO": "0"}, {"YES": "0.90", "NO": "0"}
    m1["orders"]["f"] = {"side": "YES", "px": "0.45", "qty": "2",
                         "filled": "2", "open": False, "stage": "rn1_open",
                         "placed_at": time.time()}
    for breaker in ("worst", "room_nan", "intent", "markets"):
        with monkeypatch.context() as m:
            if breaker == "worst":
                m.setattr(SC, "_book_worst", lambda *a: 1 / 0)
            elif breaker == "room_nan":
                m.setattr(SC, "rest_room", lambda *a, **k: D("NaN"))
            elif breaker == "intent":
                m.setattr(SC, "_note_intent", lambda *a, **k: 1 / 0)
            elif breaker == "markets":
                m.setattr(SC, "_filled_unmatched", lambda *a: None)
            e._scale["alloc_t"] = -1e18
            TSC._past_cooldown(e, mk)
            for s in mk:
                e.step_market(s)
            assert e._scale["alloc"].get("error") or e._scale.get("intent_err")
            assert TSC._resting(e, mk) == [], breaker       # all pulled
            comp = [o for o in e.b.m(mk[1])["orders"].values()
                    if o.get("open")]
            assert comp and all(o["stage"] == "two_sided_complete"
                                for o in comp), breaker
            assert SC.may_rest(e, M, mk[2], time.time()) is False
            assert SC.report(e)["fail_closed"] or e._scale["intent_err"]
        # recovery: the next good calculation rations as normal
        e._scale["alloc_t"] = -1e18
        TSC._past_cooldown(e, mk)
        for s in mk:
            e.step_market(s)
        assert e._scale["alloc"].get("error") is None
        assert TSC._resting(e, mk), breaker
    out = capsys.readouterr().out
    assert "scale_error" in out and "scale_recovered" in out
