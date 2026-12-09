"""Overnight review of the favorite simple profile (2 Dec): defects found
against the agreed requirements, each pinned by a test that failed before
its fix, plus one end-to-end trace of a realistic sequence under the
prepared single-game configuration. No network, no orders, no money."""
from decimal import Decimal as D

from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from tests.test_pmus_best_bid_20261130 import PROB, bb  # noqa: F401
from tests.test_pmus_best_bid_acq_flip import FAV_NO, _check, _held_no
from tests.test_pmus_best_bid_acq_ladder import _fill_at, _ladder, _levels
from tests.test_pmus_best_bid_acq_simple import _committed
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, logged, resting)


def test_late_cutoff_keeps_no_non_hedge_bid_on_the_hedge_side(
        bb, monkeypatch, capsys):
    """Late cutoff lifts the block on the unfavoured side ONLY for the
    risk-reducing pairing bid. A resting unfavoured bid that is not a
    hedge (beyond the unpaired quantity) is new exposure and must not be
    retained by the flip rule's second (admission) test after the cutoff."""
    e, v, box = bb
    _held_no(e, v, box, monkeypatch)            # NO 0.4 held @ 0.435
    # three small YES bids, admissible at fair YES 0.40, 0.6 > unpaired 0.4
    for px in ("0.30", "0.29", "0.28"):
        e.place(SLUG, "YES", D(px), D("0.2"), "rn1_open")
    assert sum(_levels(v, "YES").values()) == D("0.6")
    monkeypatch.setattr(M, "late_for", lambda s, st=None: "Q4")
    capsys.readouterr()
    for _ in range(3):
        e.step_market(SLUG)
        _check(e, v)
    mk = e.b.m(SLUG)
    unp = D(str(mk["pos"]["NO"])) - D(str(mk["pos"]["YES"]))
    assert _levels(v, "NO") == {}
    yes = _levels(v, "YES")
    assert sum(yes.values()) <= unp, yes


def test_late_cutoff_keeps_a_resting_below_touch_hedge(bb, monkeypatch,
                                                       capsys):
    """A hedge resting BELOW the touch (hedge-depth: the touch is too dear
    to pair inside the cap) reduces risk. The late cutoff stops new
    exposure, not a hedge of what is held: it must not be cancelled
    safety:late when the cutoff arrives."""
    e, v, box = bb
    _held_no(e, v, box, monkeypatch)            # NO 0.4 held @ 0.435
    v.bid, v.ask = D("0.55"), D("0.56")         # YES touch 0.55: 0.985
    for _ in range(2):
        e.step_market(SLUG)
        _check(e, v)
    yes = _levels(v, "YES")
    assert yes and max(yes) == D("0.53"), yes   # hedge at depth
    monkeypatch.setattr(M, "late_for", lambda s, st=None: "Q4")
    capsys.readouterr()
    for _ in range(3):
        e.step_market(SLUG)
        _check(e, v)
    assert _levels(v, "NO") == {}                # favoured side stopped
    assert _levels(v, "YES") == yes              # the hedge kept
    assert not [r for r in logged(capsys, "BEST_BID_CANCEL")
                if r["side"] == "YES"]


def _locked(monkeypatch, v):
    """The prepared single-game configuration (2 Dec) as far as the engine
    reads it here: favorite simple, ladder 3, offset 1, clip 0.2, min edge
    0, conservative fair with the default AS 0.01, the guard's not-cheap leg
    NOT skipped, $1 residual, $12 per market, pair cap 0.97, pace 12/min,
    joint check off (LEVELS=0, PMUS_RN1_JOINT_EXPOSURE unset)."""
    _ladder(monkeypatch, v, n=3, clip="0.2", edge="0", fresh=False,
            skip=False)
    monkeypatch.setattr(M, "BEST_BID_ACQ_OFFSET_TICKS", 1)
    monkeypatch.setattr(M, "BEST_BID_AS_USD", D("0.01"))
    monkeypatch.setattr(M, "RN1_JOINT_EXPOSURE", False)
    monkeypatch.setattr(M, "RN1_OPEN_PACE_PER_MIN", 12)
    monkeypatch.setattr(R, "RESIDUAL_CAP_USD", D("1.00"))
    monkeypatch.setattr(R, "PER_MARKET_USD", D("12"))
    monkeypatch.setattr(R, "PAIR_CAP", D("0.97"))


def _no_fair(c):
    """A band whose CONSERVATIVE NO fair (1 - hi) is `c`."""
    hi = 1 - D(c)
    return dict(PROB, p=hi - D("0.01"), lo=hi - D("0.02"), hi=hi)


def test_trace_favourite_no_ladder_fill_replenish_flip_late(bb, monkeypatch,
                                                            capsys):
    e, v, box = bb
    _locked(monkeypatch, v)
    sent = []
    real = v.place

    def spy(slug, side, px, qty, stage, post_only=True):
        sent.append((side, str(px), str(qty), stage, post_only))
        return real(slug, side, px, qty, stage, post_only)
    monkeypatch.setattr(v, "place", spy)
    # 1. favourite NO, NO touch 0.65 (YES 0.33 / 0.35), conservative NO
    #    fair 0.62: the touch is refused (bb_negative_edge: 0.62 - 0.65 -
    #    0 fee - 0.01 AS < 0). The ladder anchor is the highest admissible
    #    tick at or below touch - 1 (within 10 ticks): 0.61. So the levels
    #    0.61 / 0.60 / 0.59 ARE placed -- below the conservative fair less
    #    AS, each admitted at its own price.
    v.bid, v.ask = D("0.33"), D("0.35")
    box["prob"] = _no_fair("0.62")
    e.step_market(SLUG)
    mk = e.b.m(SLUG)
    assert mk["acq_fav"] == "NO"
    assert not M.Engine.best_bid_admit_simple(box["prob"], "NO",
                                              D("0.65"))["ok"]
    assert M.Engine.best_bid_admit_simple(box["prob"], "NO", D("0.65"))[
        "why"] == "bb_negative_edge"
    assert _levels(v, "NO") == {D("0.61"): D("0.20"), D("0.60"): D("0.20"),
                                D("0.59"): D("0.20")}
    q = logged(capsys, "BEST_BID_QUOTE")[-1]
    assert q["acq"]["ladder"]["anchor"] == "0.61"
    assert q["admission"]["NO"]["depth_from"] == "0.65"
    # 2. the fair moves above the touch (conservative NO 0.70): the anchor
    #    target is touch - 1 = 0.64, more than N-1 = 2 ticks from 0.61, so
    #    the ladder re-centres to 0.64 / 0.63 / 0.62.
    box["prob"] = _no_fair("0.70")
    for _ in range(2):
        e.step_market(SLUG)
        _check(e, v)
    assert _levels(v, "NO") == {D("0.64"): D("0.20"), D("0.63"): D("0.20"),
                                D("0.62"): D("0.20")}
    assert len(sent) == 6 and all(s[4] for s in sent)     # 6 <= pace 12
    # 3. two levels fill; both are topped up at the SAME ticks
    _fill_at(v, "0.64")
    _fill_at(v, "0.63")
    for _ in range(2):
        e.step_market(SLUG)
        _check(e, v)
    assert D(str(mk["pos"]["NO"])) == D("0.40")
    assert D(str(mk["cost"]["NO"])) == D("0.40") * D("0.635")
    assert _levels(v, "NO") == {D("0.64"): D("0.20"), D("0.63"): D("0.20"),
                                D("0.62"): D("0.20")}
    # held NO 0.40 @ 0.635 is now hedged on the unfavoured side: YES touch
    # 0.33 + 0.635 = 0.965 <= 0.97, admitted on pair economics although
    # the YES fair refuses it, sized to the unpaired 0.40, placed first
    assert _levels(v, "YES") == {D("0.33"): D("0.40")}
    assert [s[:3] for s in sent[6:]] == [("YES", "0.33", "0.40"),
                                         ("NO", "0.64", "0.20"),
                                         ("NO", "0.63", "0.20")]
    # 4. flip to YES (fair p 0.60, conservative YES 0.58), YES 0.30 / 0.33:
    #    the old NO ladder is judged order by order: no NO bid hedges held
    #    YES (none held) and none clears NO admission at the new fair, so
    #    each is cancelled acq_flip:not_justified; the YES ladder is priced
    #    inside the pair cap against held NO 0.635 (<= 0.335).
    capsys.readouterr()
    box["prob"] = dict(PROB, p=D("0.60"), lo=D("0.58"), hi=D("0.62"))
    for _ in range(2):
        e.step_market(SLUG)
        _check(e, v)
    assert mk["acq_fav"] == "YES"
    assert _levels(v, "NO") == {}
    rows = logged(capsys, "BEST_BID_CANCEL")
    assert {r["reason"] for r in rows if r["side"] == "NO"} == \
        {"acq_flip:not_justified"}
    # the at-touch YES hedge (our own bid is the touch 0.33) is replaced by
    # the new favourite's ladder one tick below it (offset 1), still
    # pairing inside the cap: 0.32 + 0.635 = 0.955
    assert {r["reason"] for r in rows if r["side"] == "YES"} == \
        {"acq_ladder:off_ladder"}
    yes = _levels(v, "YES")
    assert yes == {D("0.32"): D("0.20"), D("0.31"): D("0.20"),
                   D("0.30"): D("0.20")}
    assert max(yes) + D("0.635") <= D("0.97")
    assert D(str(mk["pos"]["NO"])) == D("0.40")          # never sold
    # 5. late cutoff: the favoured YES ladder is buying the lighter side,
    #    i.e. pairing held NO. After the cutoff only the risk-reducing
    #    pairing remains, never more than the unpaired 0.40 and inside the
    #    pair cap; nothing new is sent on NO.
    monkeypatch.setattr(M, "late_for", lambda s, st=None: "Q4")
    n0 = len(sent)
    for _ in range(3):
        e.step_market(SLUG)
        _check(e, v)
    yes = _levels(v, "YES")
    unp = D(str(mk["pos"]["NO"])) - D(str(mk["pos"]["YES"]))
    assert sum(yes.values(), D(0)) <= unp
    assert all(p + D("0.635") <= D("0.97") for p in yes)
    assert all(s[0] == "YES" for s in sent[n0:])
    # one bid per side under the cutoff: the top YES level (0.2 of the
    # unpaired 0.4) is kept, the others cancelled; nothing new is sent
    assert yes == {D("0.32"): D("0.20")} and len(sent) == n0
    assert all(s[3] in ("rn1_open", "rn1_extend") and s[4] for s in sent)


def test_late_cutoff_keeps_only_bids_that_pair_inside_the_cap(
        bb, monkeypatch, capsys):
    """After the cutoff the side opened for the hedge keeps only bids that
    pair held inventory inside the pair cap. Here the favourite has flipped
    to the lighter side (YES) and an older YES bid at 0.55 rests: 0.55 +
    held NO 0.435 = 0.985 > 0.97. It is admissible on the fair, but it is
    not the risk-reducing pairing bid the exception allows."""
    from tests.test_pmus_best_bid_acq_flip import FAV_YES
    e, v, box = bb
    _held_no(e, v, box, monkeypatch)            # NO 0.4 held @ 0.435
    v.bid, v.ask = D("0.60"), D("0.62")         # nothing pairs: no hedge
    e.step_market(SLUG)                         # fills booked
    mk = e.b.m(SLUG)
    assert D(str(mk["pos"]["NO"])) == D("0.40")
    for oid, o in list(mk["orders"].items()):   # an older YES bid, booked
        if o.get("open"):
            v.orders[oid]["open"] = False
            o["open"] = False
    v.n += 1
    oid = "o%d" % v.n
    v.orders[oid] = {"slug": SLUG, "side": "YES", "px": D("0.55"),
                     "qty": D("0.2"), "filled": D(0), "open": True}
    mk["orders"][oid] = {"side": "YES", "px": "0.55", "qty": "0.2",
                         "filled": "0", "open": True, "stage": "rn1_open"}
    box["prob"] = dict(FAV_YES)
    v.bid, v.ask = D("0.50"), D("0.56")         # YES touch 0.50 pairs
    monkeypatch.setattr(M, "late_for", lambda s, st=None: "Q4")
    for _ in range(3):
        e.step_market(SLUG)
    assert mk["acq_fav"] == "YES"
    yes = _levels(v, "YES")
    avg = D(str(mk["cost"]["NO"])) / D(str(mk["pos"]["NO"]))
    assert D("0.55") not in yes, yes
    assert all(p + avg <= D("0.97") for p in yes)
    assert sum(yes.values(), D(0)) <= D("0.40")
