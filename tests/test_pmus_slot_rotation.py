"""PMUS_RN1_SLOT_ROTATE (economic slot rotation) and
PMUS_RN1_OPEN_PACE_PER_MIN (opening pace), both default off.

THROUGHPUT_20261129: 87-89% of edge-passing side-time is in markets with no
slot; the slots are held by bids resting 1-2c behind the touch that never
fill. Rotation releases a COMPLETELY FLAT holder for a waiting candidate
whose edge at the touch (read-only peek at the independent fair, net of the
required edge) is better by a hysteresis margin. Nothing here changes a
cap, stop, lock or gate."""
import json
import time
from decimal import Decimal as D

import pytest

from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    eng)

H1 = "aec-cfb-aaa-bbb-2026-11-29"      # holder, bid must rest behind touch
H2 = "aec-cfb-ccc-ddd-2026-11-29"      # holder, slightly better
H3 = "aec-cfb-eee-fff-2026-11-29"
H4 = "aec-cfb-ggg-hhh-2026-11-29"
C1 = "aec-cfb-iii-jjj-2026-11-29"      # candidate with edge at the touch
C2 = "aec-cfb-kkk-lll-2026-11-29"
PRE = "PMUS_TWO_SIDED "
# code defaults = the values frozen by the in-sample grid
# (analysis/l5/sports/throughput/FOUR_MARKET_TUNE_20261129.txt)
_DEF = {"MARGIN_USD": "0.02", "MIN_HOLD_S": 300, "BACKOFF_S": 600,
        "GAP_S": 600, "PERSIST_S": 600}


class G:
    """International feed double: one mid per market (None = no quote)."""
    require = True
    max_age = 20.0

    def __init__(self, mids):
        self.mids = dict(mids)
        self.stats = {"blocked": 0, "ok": 0, "no_intl": 0}
        self.tracked = []
        g = self

        class Intl:
            def fresh(self, tok, age):
                m = g.mids.get(tok)
                if m is None:
                    return None
                m = D(str(m))
                return {"bid": m - D("0.005"), "ask": m + D("0.005"), "t": 0}
        self.intl = Intl()

    def token(self, slug):
        return slug

    def prefetch(self, slugs):
        pass

    def track(self, slugs):
        self.tracked = list(slugs)

    def verdict(self, slug, prices, tick):
        return {"ok": True, "why": "intl_confirms"}


def _setup(e, v, monkeypatch, books, fairs, slots=2, on=True):
    """books: slug -> (bid, ask); fairs: slug -> YES fair or None."""
    monkeypatch.setattr(M, "RN1_TRADING_FIRST", True)
    monkeypatch.setattr(M, "RN1_TF_SELECT", "only")
    monkeypatch.setattr(M, "RN1_TF_EDGE_USD", D("0.02"))
    monkeypatch.setattr(M, "RN1_DIR_SHARP", False)
    monkeypatch.setattr(M, "RN1_SLOT_ROTATE", on)
    # the mechanics are tested at fixed values (not the tuned defaults)
    monkeypatch.setattr(M, "RN1_SLOT_ROTATE_PERSIST_S", 0.0)
    monkeypatch.setattr(M, "RN1_SLOT_ROTATE_MARGIN_USD", D("0.01"))
    monkeypatch.setattr(M, "RN1_SLOT_ROTATE_MIN_HOLD_S", 120.0)
    monkeypatch.setattr(M, "RN1_SLOT_ROTATE_BACKOFF_S", 600.0)
    monkeypatch.setattr(M, "RN1_SLOT_ROTATE_GAP_S", 60.0)
    monkeypatch.setattr(M, "RN1_RESELECT", True)
    monkeypatch.setattr(M, "MAX_MARKETS", slots)
    monkeypatch.setattr(M, "MAX_TRACKED", 2 * slots)
    monkeypatch.setattr(M, "RN1_PREGAME_QTY", D("2"))
    monkeypatch.setattr(M, "RN1_LIVE_QTY", D("2"))
    monkeypatch.setattr(R, "EDGE_GATE", False)
    for name, val in (("RESIDUAL_CAP_USD", "5"), ("PER_MARKET_USD", "12"),
                      ("TOTAL_SPEND_USD", "60"),
                      ("TOTAL_UNMATCHED_USD", "20")):
        monkeypatch.setattr(R, name, D(val))
    v.books = {s: (D(b), D(a)) for s, (b, a) in books.items()}
    monkeypatch.setattr(v, "bbo", lambda slug: {
        "bid": v.books[slug][0], "ask": v.books[slug][1]}
        if slug in v.books else None, raising=False)
    e.guard = G(fairs)
    tg = [{"slug": s, "market_meta": {"bestBidQuote": str(b),
                                      "bestAskQuote": str(a)}}
          for s, (b, a) in v.books.items()]
    monkeypatch.setattr(e, "slate_targets", lambda: list(tg))
    monkeypatch.setattr(e, "reward_programs", lambda slugs: {})


def _hold(e, v, slug, stage="rn1_open", pos=("0", "0"), held_s=600.0,
          px="0.46"):
    mk = e.b.m(slug)
    mk["pos"] = {"YES": pos[0], "NO": pos[1]}
    mk["cost"] = {"YES": str(D(pos[0]) * D("0.40")),
                  "NO": str(D(pos[1]) * D("0.40"))}
    mk["slot_since"] = time.time() - held_s
    oid = "h-" + slug
    side = "NO" if D(pos[0]) > D(pos[1]) else "YES"
    mk["orders"][oid] = {"side": side, "px": px, "qty": "2", "open": True,
                         "stage": stage, "placed_at": time.time()}
    v.orders[oid] = {"slug": slug, "side": side, "px": D(px),
                     "qty": D("2"), "filled": D(0), "open": True}
    return oid


def _rows(capsys, kind=None):
    out = [json.loads(x[len(PRE):]) for x in
           capsys.readouterr().out.splitlines() if x.startswith(PRE)]
    return [r for r in out if kind is None or r.get("kind") == kind]


# two full slots: H1 measures -0.01 at its touch (bid must rest behind),
# H2 0.00; candidate C1 +0.08
BOOKS = {H1: ("0.48", "0.50"), H2: ("0.48", "0.50"), C1: ("0.50", "0.52")}
FAIRS = {H1: "0.49", H2: "0.50", C1: "0.60"}


def _two_full(e, v, monkeypatch, **kw):
    _setup(e, v, monkeypatch, kw.pop("books", BOOKS),
           kw.pop("fairs", FAIRS), **kw)
    return _hold(e, v, H1), _hold(e, v, H2)


# ---------------------------------------------------------------- defaults
def test_flags_default_off_and_tunables():
    assert M.RN1_SLOT_ROTATE is False
    assert M.RN1_OPEN_PACE_PER_MIN == 0
    assert M.RN1_SLOT_ROTATE_MARGIN_USD == D(_DEF["MARGIN_USD"])
    assert M.RN1_SLOT_ROTATE_MIN_EDGE_USD == D("0")
    assert M.RN1_SLOT_ROTATE_MIN_HOLD_S == _DEF["MIN_HOLD_S"]
    assert M.RN1_SLOT_ROTATE_BACKOFF_S == _DEF["BACKOFF_S"]
    assert M.RN1_SLOT_ROTATE_GAP_S == _DEF["GAP_S"]
    assert M.RN1_SLOT_ROTATE_PERSIST_S == _DEF["PERSIST_S"]
    assert M.MAX_MARKETS == int(__import__("os").getenv(
        "PMUS_TWO_SIDED_MAX_MARKETS", "3"))        # code default untouched


def test_off_nothing_new_is_reached(eng, monkeypatch, capsys):
    """Flag off: full slots return before discovery exactly as before; no
    rotation code, no watch list, no slot_since, no pace check."""
    e, v = eng
    oa, ob = _two_full(e, v, monkeypatch, on=False)
    boom = lambda *a, **k: (_ for _ in ()).throw(      # noqa: E731
        AssertionError("reached while off"))
    for name in ("rn1_slot_rotate", "_rn1_slot_rotate", "rn1_rotate_edge",
                 "rn1_rotate_block", "rn1_rotate_holder_why",
                 "open_pace_take", "slate_targets"):
        monkeypatch.setattr(e, name, boom)
    before = json.dumps(e.b.d, sort_keys=True, default=str)
    e.select(v.account())
    assert json.dumps(e.b.d, sort_keys=True, default=str) == before
    assert v.orders[oa]["open"] and v.orders[ob]["open"]
    assert C1 not in e.b.d["markets"]
    assert not hasattr(e, "_rot_watch")
    assert e.guard_tracked() == [H1, H2]
    assert _rows(capsys) == []


def test_off_select_and_place_do_not_mark_the_market(eng, monkeypatch):
    e, v = eng
    _setup(e, v, monkeypatch, {C1: ("0.50", "0.52")}, {C1: "0.60"},
           on=False)
    monkeypatch.setattr(e, "open_pace_take", lambda: (_ for _ in ()).throw(
        AssertionError("pace consulted while off")))
    e.select(v.account())
    assert e.active() == [C1]
    assert "slot_since" not in e.b.m(C1)
    e.step_market(C1)
    assert any(o["open"] for o in v.orders.values())


# ---------------------------------------------------------------- rotation
def test_flat_worst_holder_is_rotated_for_a_better_candidate(
        eng, monkeypatch, capsys):
    e, v = eng
    oa, ob = _two_full(e, v, monkeypatch)
    e.select(v.account())
    assert e.b.m(H1)["done"] and e.b.m(H1)["released_flat"]
    assert v.orders[oa]["open"] is False          # its opening cancelled
    assert v.orders[ob]["open"] is True           # the other untouched
    assert sorted(e.active()) == sorted([H2, C1])
    assert len(e.slot_claimants()) <= M.MAX_MARKETS
    rows = _rows(capsys)
    rot = [r for r in rows if r.get("kind") == "ROTATED"]
    assert len(rot) == 1
    assert rot[0]["out"] == H1 and rot[0]["into"] == C1
    assert D(rot[0]["out_edge"]) == D("-0.01")
    assert D(rot[0]["in_edge"]) == D("0.08")
    assert rot[0]["cancelled"] == 1
    # logged before the candidate is selected
    ks = [r.get("kind") for r in rows]
    assert ks.index("ROTATED") < ks.index("SELECTED")
    assert e.b.m(C1)["slot_since"] <= time.time()


def test_released_market_stays_reselectable(eng, monkeypatch):
    e, v = eng
    _two_full(e, v, monkeypatch)
    e.select(v.account())
    mk = e.b.m(H1)
    assert mk["done"] and not M.Engine.reselectable(mk)       # cooling
    assert M.Engine.reselectable(mk, now=time.time() + 400)


def test_a_free_slot_means_no_rotation(eng, monkeypatch, capsys):
    e, v = eng
    oa, ob = _two_full(e, v, monkeypatch, slots=3)
    e.select(v.account())
    assert not e.b.m(H1)["done"] and v.orders[oa]["open"]
    assert sorted(e.active()) == sorted([H1, H2, C1])
    assert _rows(capsys, "ROTATED") == []


@pytest.mark.parametrize("stage, pos, why", [
    ("two_sided_complete", ("1", "0"), "inventory"),
    ("rn1_open", ("2", "1"), "inventory"),
    ("rn1_open", ("2", "2"), "inventory"),
    ("two_sided_complete", ("0", "0"), "open_completion"),
])
def test_never_rotated_with_inventory_or_open_completion(
        eng, monkeypatch, capsys, stage, pos, why):
    e, v = eng
    _setup(e, v, monkeypatch, BOOKS, FAIRS)
    oa = _hold(e, v, H1, stage=stage, pos=pos)
    ob = _hold(e, v, H2, stage=stage, pos=pos)
    assert e.rn1_rotate_holder_why(H1, e.b.m(H1), time.time()) == why
    e.select(v.account())
    assert not e.b.m(H1)["done"] and not e.b.m(H2)["done"]
    assert v.orders[oa]["open"] and v.orders[ob]["open"]   # nothing pulled
    assert _rows(capsys, "ROTATED") == []


def test_never_rotated_with_an_unconfirmed_fill(eng, monkeypatch, capsys):
    e, v = eng
    oa, ob = _two_full(e, v, monkeypatch)
    e._pilot = {"unconfirmed": [H1, H2]}
    assert e.rn1_rotate_holder_why(H1, e.b.m(H1), time.time()) == \
        "unconfirmed_fill"
    e.select(v.account())
    assert v.orders[oa]["open"] and v.orders[ob]["open"]
    assert C1 not in e.active() and _rows(capsys, "ROTATED") == []


def test_never_rotated_with_an_in_flight_or_partly_filled_order(
        eng, monkeypatch, capsys):
    e, v = eng
    oa, ob = _two_full(e, v, monkeypatch)
    e.reserve_order(H1, "YES", D("0.46"), D("2"), "rn1_open")
    e.b.m(H2)["orders"][ob]["filled"] = "1"
    now = time.time()
    assert e.rn1_rotate_holder_why(H1, e.b.m(H1), now) == "in_flight_order"
    assert e.rn1_rotate_holder_why(H2, e.b.m(H2), now) == "partial_fill"
    e.select(v.account())
    assert v.orders[oa]["open"] and v.orders[ob]["open"]
    assert C1 not in e.active() and _rows(capsys, "ROTATED") == []


def test_only_the_flat_holder_goes_the_inventory_market_keeps_working(
        eng, monkeypatch):
    e, v = eng
    _setup(e, v, monkeypatch, BOOKS, FAIRS)
    # H1 is the WORSE edge but carries a leg: never rotated; H2 flat goes
    oa = _hold(e, v, H1, stage="two_sided_complete", pos=("2", "0"))
    ob = _hold(e, v, H2)
    e.select(v.account())
    assert not e.b.m(H1)["done"] and v.orders[oa]["open"]
    assert e.b.m(H1)["orders"][oa]["stage"] == "two_sided_complete"
    assert e.b.m(H2)["done"] and v.orders[ob]["open"] is False
    assert C1 in e.active()


# --------------------------------------------------------------- hysteresis
def test_hysteresis_margin(eng, monkeypatch, capsys):
    e, v = eng
    # candidate +0.00 vs worst holder -0.01: better by exactly 1c
    oa, ob = _two_full(e, v, monkeypatch,
                       books=dict(BOOKS, **{C1: ("0.50", "0.52")}),
                       fairs=dict(FAIRS, **{C1: "0.52"}))
    monkeypatch.setattr(M, "RN1_SLOT_ROTATE_MARGIN_USD", D("0.02"))
    e.select(v.account())
    assert not e.b.m(H1)["done"] and v.orders[oa]["open"]
    assert C1 not in e.active()
    none = _rows(capsys, "ROTATE_NONE")
    assert none and none[-1]["why"] == "no_candidate_beats_holder"
    monkeypatch.setattr(M, "RN1_SLOT_ROTATE_MARGIN_USD", D("0.01"))
    e.select(v.account())
    assert e.b.m(H1)["done"] and C1 in e.active()


def test_candidate_needs_the_minimum_edge_at_its_touch(eng, monkeypatch):
    e, v = eng
    # holders at -0.01; candidate -0.005 is better by the (lowered) margin
    # but below the minimum edge at its own touch
    oa, _ob = _two_full(e, v, monkeypatch,
                        fairs={H1: "0.49", H2: "0.49", C1: "0.515"})
    monkeypatch.setattr(M, "RN1_SLOT_ROTATE_MARGIN_USD", D("0.005"))
    e.select(v.account())
    assert not e.b.m(H1)["done"] and v.orders[oa]["open"]
    monkeypatch.setattr(M, "RN1_SLOT_ROTATE_MIN_EDGE_USD", D("-0.01"))
    e.select(v.account())
    assert e.b.m(H1)["done"] or e.b.m(H2)["done"]


def test_unknown_candidate_edge_never_rotates_but_is_followed(
        eng, monkeypatch, capsys):
    e, v = eng
    oa, ob = _two_full(e, v, monkeypatch, fairs=dict(FAIRS, **{C1: None}))
    e.select(v.account())
    assert v.orders[oa]["open"] and v.orders[ob]["open"]
    assert C1 not in e.active()
    assert _rows(capsys, "ROTATE_NONE")[-1]["why"] == \
        "no_candidate_with_known_edge"
    assert C1 in e.guard_tracked()            # priced by the next pass


def test_unknown_holder_edge_is_left_to_the_idle_release(eng, monkeypatch):
    e, v = eng
    oa, ob = _two_full(e, v, monkeypatch,
                       fairs={H1: None, H2: None, C1: "0.60"})
    e.select(v.account())
    assert v.orders[oa]["open"] and v.orders[ob]["open"]
    assert C1 not in e.active()


def test_candidate_is_confirmed_on_its_live_book(eng, monkeypatch):
    """The listing quote is a hint: the live book decides."""
    e, v = eng
    oa, _ob = _two_full(e, v, monkeypatch)
    tg = [{"slug": s, "market_meta": {"bestBidQuote": "0.50",
                                      "bestAskQuote": "0.52"}}
          for s in (H1, H2, C1)]
    monkeypatch.setattr(e, "slate_targets", lambda: list(tg))
    v.books[C1] = (D("0.59"), D("0.61"))      # live: 0.60-0.59-0.02 = -0.01
    e.select(v.account())
    assert not e.b.m(H1)["done"] and v.orders[oa]["open"]
    assert C1 not in e.active()


def test_candidate_edge_must_persist(eng, monkeypatch, capsys):
    """A book that is stale for a moment after the international price
    moves is not an opportunity: the edge must hold pass after pass."""
    e, v = eng
    oa, _ob = _two_full(e, v, monkeypatch)
    monkeypatch.setattr(M, "RN1_SLOT_ROTATE_PERSIST_S", 60.0)
    e.select(v.account())                          # first seen now
    assert not e.b.m(H1)["done"] and v.orders[oa]["open"]
    assert C1 not in e.active()
    e._rot_seen[C1] -= 30
    e.select(v.account())                          # 30 s: not yet
    assert not e.b.m(H1)["done"]
    # the edge disappears for one pass: the clock restarts
    e.guard.mids[C1] = "0.51"                      # -0.01 on both sides
    e.select(v.account())
    assert C1 not in e._rot_seen
    e.guard.mids[C1] = "0.60"
    e.select(v.account())
    assert not e.b.m(H1)["done"]
    e._rot_seen[C1] -= 61
    e.select(v.account())
    assert e.b.m(H1)["done"] and C1 in e.active()
    assert len(_rows(capsys, "ROTATED")) == 1


# ------------------------------------------------------- min hold / backoff
def test_minimum_hold(eng, monkeypatch):
    e, v = eng
    _setup(e, v, monkeypatch, BOOKS, FAIRS)
    oa = _hold(e, v, H1, held_s=30)
    ob = _hold(e, v, H2, held_s=30)
    assert e.rn1_rotate_holder_why(H1, e.b.m(H1), time.time()) == "min_hold"
    e.select(v.account())
    assert v.orders[oa]["open"] and v.orders[ob]["open"]
    assert C1 not in e.active()
    e.b.m(H1)["slot_since"] = time.time() - 121
    e.select(v.account())
    assert e.b.m(H1)["done"] and C1 in e.active()


def test_a_market_tracked_before_the_flag_starts_its_hold_now(
        eng, monkeypatch):
    e, v = eng
    oa, ob = _two_full(e, v, monkeypatch)
    for s in (H1, H2):
        e.b.m(s).pop("slot_since")
    e.select(v.account())
    assert v.orders[oa]["open"] and v.orders[ob]["open"]
    assert all(e.b.m(s)["slot_since"] for s in (H1, H2))


def test_rotated_in_market_holds_and_rotated_out_market_backs_off(
        eng, monkeypatch, capsys):
    e, v = eng
    oa, ob = _two_full(e, v, monkeypatch)
    e.select(v.account())
    assert e.b.m(H1)["done"] and C1 in e.active()
    e.step_market(C1)                              # C1 quotes
    # now H1 looks far better than everything, immediately
    e.guard.mids[H1] = "0.70"
    monkeypatch.setattr(M, "RN1_SLOT_ROTATE_GAP_S", 0.0)
    monkeypatch.setattr(M, "RN1_RESELECT_COOLDOWN_S", 0.0)
    monkeypatch.setattr(M.Engine, "reselectable",
                        staticmethod(lambda mk, now=None: bool(
                            mk.get("done") and mk.get("released_flat"))))
    capsys.readouterr()
    e.b.m(H2)["slot_since"] = time.time() - 600
    e.b.m(C1)["slot_since"] = time.time() - 600
    e.select(v.account())
    # H1 is a candidate again but inside its rotation backoff: no thrash
    assert e.b.m(H1)["done"] and v.orders[ob]["open"]
    assert _rows(capsys, "ROTATED") == []
    # after the backoff it may rotate in
    e.b.m(H1)["rotate_backoff_until"] = time.time() - 1
    e.select(v.account())
    assert not e.b.m(H1)["done"]
    assert len(_rows(capsys, "ROTATED")) == 1
    assert len(e.slot_claimants()) <= M.MAX_MARKETS


def test_account_wide_gap_between_rotations(eng, monkeypatch, capsys):
    e, v = eng
    _setup(e, v, monkeypatch,
           dict(BOOKS, **{C2: ("0.50", "0.52")}),
           dict(FAIRS, **{C2: "0.58"}))
    _hold(e, v, H1)
    ob = _hold(e, v, H2)
    e.select(v.account())
    assert e.b.m(H1)["done"] and C1 in e.active()
    e.b.m(C1)["slot_since"] = time.time() - 600
    e.select(v.account())                          # within the gap
    assert v.orders[ob]["open"] and C2 not in e.active()
    assert len(_rows(capsys, "ROTATED")) == 1
    e._rot_last = time.time() - 61
    e.select(v.account())
    assert e.b.m(H2)["done"] and C2 in e.active()


# --------------------------------------------------------------------- lock
@pytest.mark.parametrize("how", ["lock", "daily", "latch", "halt",
                                 "pilot", "account_stale"])
def test_under_an_account_wide_block_nothing_rotates_in(
        eng, monkeypatch, capsys, how):
    e, v = eng
    oa, ob = _two_full(e, v, monkeypatch)
    if how == "lock":
        monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "1")
    elif how == "daily":
        monkeypatch.setattr(e, "daily_stopped", lambda: True)
    elif how == "latch":
        e.b.d["safety_latch"] = {"why": "test", "id": "x"}
    elif how == "halt":
        monkeypatch.setattr(e, "shared_halt", lambda: "HALT")
    elif how == "pilot":
        monkeypatch.setattr(e, "pilot_block", lambda: "pilot_loss_stop")
    else:
        monkeypatch.setattr(e, "account_fresh", lambda: False)
    assert e.rn1_rotate_block()
    out = e.rn1_slot_rotate([(D("0.02"), D("0"), C1)], v.account())
    assert [r[2] for r in out] == [C1]
    assert v.orders[oa]["open"] and v.orders[ob]["open"]   # nothing pulled
    assert not e.b.m(H1)["done"] and not e.b.m(H2)["done"]
    rows = _rows(capsys)
    assert not [r for r in rows if r.get("kind") == "ROTATED"]
    assert [r for r in rows if r.get("kind") == "ROTATE_NONE"][-1][
        "why"].startswith("blocked:")


def test_completions_only_window_blocks_rotation(eng, monkeypatch):
    e, v = eng
    oa, _ob = _two_full(e, v, monkeypatch)
    monkeypatch.setattr(M, "lock_state", lambda now=None: {
        "new": True, "all": False, "why": "window_completions_only"})
    assert e.rn1_rotate_block() == \
        "submission_lock:window_completions_only"
    e.select(v.account())
    assert v.orders[oa]["open"] and C1 not in e.active()


# ------------------------------------------------- cancel-confirm ordering
def test_cancel_is_confirmed_before_the_slot_is_reused(eng, monkeypatch):
    e, v = eng
    oa, _ob = _two_full(e, v, monkeypatch)
    seq = []
    real_cancel, real_status, real_sel = v.cancel, v.status, e._try_select

    def cancel(oid):
        seq.append(("cancel", oid))
        return real_cancel(oid)

    def status(oid):
        st = real_status(oid)
        seq.append(("status", oid, st["open"]))
        return st

    def sel(slug, *a, **k):
        seq.append(("select", slug))
        return real_sel(slug, *a, **k)
    monkeypatch.setattr(v, "cancel", cancel)
    monkeypatch.setattr(v, "status", status)
    monkeypatch.setattr(e, "_try_select", sel)
    e.select(v.account())
    assert seq[0] == ("cancel", oa)
    assert seq[1] == ("status", oa, False)        # read back closed
    assert seq[2] == ("select", C1)               # only then reused


def test_cancel_still_pending_keeps_the_market(eng, monkeypatch, capsys):
    e, v = eng
    oa, ob = _two_full(e, v, monkeypatch)
    monkeypatch.setattr(v, "cancel", lambda oid: True)   # venue: not yet
    e.select(v.account())
    assert not e.b.m(H1)["done"]
    assert C1 not in e.active()
    kept = _rows(capsys, "ROTATE_KEPT")
    assert kept and kept[0]["why"] == "cancel_pending"
    assert e.b.m(H1)["rotate_backoff_until"] > time.time()
    # and it is not tried again while backing off
    e._rot_last = 0.0
    e.select(v.account())
    assert e.b.m(H2)["done"] is False or v.orders[ob]["open"] is False


def test_fill_racing_the_cancel_keeps_the_market_with_its_inventory(
        eng, monkeypatch, capsys):
    e, v = eng
    oa, _ob = _two_full(e, v, monkeypatch)

    def cancel(oid):
        v.orders[oid].update(filled=D("2"), open=False)   # filled first
        return True
    monkeypatch.setattr(v, "cancel", cancel)
    e.select(v.account())
    mk = e.b.m(H1)
    assert not mk["done"] and mk["pos"]["YES"] == "2"     # fill recorded
    rows = _rows(capsys)
    kept = [r for r in rows if r.get("kind") == "ROTATE_KEPT"]
    assert kept and kept[0]["why"] == "inventory"
    assert not [r for r in rows if r.get("kind") == "ROTATED"]
    # nothing was rotated in. (As at base, a market with an unpaired leg
    # stops counting as a SELECTION slot, so the ordinary rule may select
    # another market; it still may not quote while the slots are held.)
    assert e.rn1_market_slots_full(C1, e.b.m(C1))
    # it now works its completion like any market holding a leg
    e.step_market(H1)
    assert any(o.get("open") and o["side"] == "NO" and
               o.get("stage") == "two_sided_complete"
               for o in mk["orders"].values())


def test_cancel_error_keeps_the_market(eng, monkeypatch, capsys):
    e, v = eng
    _two_full(e, v, monkeypatch)
    monkeypatch.setattr(v, "cancel", lambda oid: (_ for _ in ()).throw(
        RuntimeError("503")))
    e.select(v.account())
    assert not e.b.m(H1)["done"] and C1 not in e.active()
    assert _rows(capsys, "ROTATE_KEPT")[0]["why"] == "cancel_error"


# -------------------------------------------------------- read-only ranking
def test_rotation_never_touches_the_fair_stability_history(eng, monkeypatch):
    e, v = eng
    _two_full(e, v, monkeypatch)
    e._fair_hist = {s: [(time.time() - 30, D("0.50"))]
                    for s in (H1, H2, C1)}
    snap = json.dumps(e._fair_hist, default=str, sort_keys=True)
    monkeypatch.setattr(e, "intl_fair_band", lambda slug: (
        _ for _ in ()).throw(AssertionError("band read during rotation")))
    monkeypatch.setattr(e, "rn1_directional_prob", lambda slug: (
        _ for _ in ()).throw(AssertionError("prob read during rotation")))
    e.select(v.account())
    assert e.b.m(H1)["done"] and C1 in e.active()
    assert json.dumps(e._fair_hist, default=str, sort_keys=True) == snap


# ------------------------------------------------------------- four markets
def test_four_slots_rotate_one_and_never_exceed_four(eng, monkeypatch,
                                                     capsys):
    e, v = eng
    books = {s: ("0.48", "0.50") for s in (H1, H2, H3, H4)}
    books.update({C1: ("0.50", "0.52"), C2: ("0.50", "0.52")})
    fairs = {H1: "0.50", H2: "0.49", H3: "0.50", H4: "0.50",
             C1: "0.60", C2: "0.59"}
    _setup(e, v, monkeypatch, books, fairs, slots=4)
    oids = {s: _hold(e, v, s) for s in (H1, H2, H3, H4)}
    e.select(v.account())
    assert e.b.m(H2)["done"] and not v.orders[oids[H2]]["open"]
    assert sorted(e.active()) == sorted([H1, H3, H4, C1])
    assert len(e.active()) == 4 and len(e.slot_claimants()) == 4
    assert len(_rows(capsys, "ROTATED")) == 1     # one per pass
    assert all(v.orders[oids[s]]["open"] for s in (H1, H3, H4))
    # the newcomer may quote; a fifth market would be refused
    assert not e.rn1_market_slots_full(C1, e.b.m(C1))
    e.step_market(C1)
    assert e.rn1_market_slots_full(C2, e.b.m(C1))


def test_rotation_error_changes_nothing(eng, monkeypatch, capsys):
    e, v = eng
    oa, ob = _two_full(e, v, monkeypatch)
    monkeypatch.setattr(e, "slot_claimants", lambda: (_ for _ in ()).throw(
        RuntimeError("boom")))
    sc = [(D("0.02"), D("0"), C1)]
    assert e.rn1_slot_rotate(sc, v.account()) == sc
    assert v.orders[oa]["open"] and v.orders[ob]["open"]
    assert _rows(capsys, "ROTATE_ERROR")


# --------------------------------------------------------------- open pace
def test_open_pace_limits_openings_never_completions(eng, monkeypatch,
                                                     capsys):
    e, v = eng
    _setup(e, v, monkeypatch, {C1: ("0.50", "0.52")}, {C1: "0.60"},
           on=False)
    monkeypatch.setattr(M, "RN1_OPEN_PACE_PER_MIN", 2)
    for px in ("0.40", "0.41", "0.42", "0.43"):
        e.place(C1, "YES", D(px), D("1"), "rn1_open")
    sent = [o for o in v.orders.values() if o["slug"] == C1]
    assert len(sent) == 2                         # third and fourth not sent
    assert e.reserved_orders(C1) == []            # and nothing reserved
    assert e.open_paced == 2
    assert _rows(capsys, "OPEN_PACED")
    mk = e.b.m(C1)
    mk["pos"] = {"YES": "2", "NO": "0"}
    mk["cost"] = {"YES": "0.80", "NO": "0"}
    e.place(C1, "NO", D("0.50"), D("2"), "two_sided_complete")
    assert len([o for o in v.orders.values() if o["slug"] == C1]) == 3
    # the pace frees after a minute
    e._open_pace[:] = [t - 61 for t in e._open_pace]
    e.place(C1, "YES", D("0.44"), D("1"), "rn1_extend")
    assert len([o for o in v.orders.values() if o["slug"] == C1]) == 4
