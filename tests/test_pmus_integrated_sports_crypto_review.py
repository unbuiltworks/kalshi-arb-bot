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
