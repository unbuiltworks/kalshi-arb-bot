"""Review 30 Nov: the tennis fair path before the ATP Challenger probe.

(1) international first; Kalshi ONLY when the international price is
    genuinely unavailable (no international market listed, or mapped with no
    fresh two-sided quote); every refusal of the strict international
    mapping, every gate-rejected international quote, every Kalshi mapping
    or settlement doubt -> no fair at all.
(2) the unchanged-Kalshi-book cutoff is 60 s and cannot be raised.
(3) fair_source attribution: log only, behind PMUS_RN1_LOG_FAIR_SOURCE.
(4) Kalshi reads: keyless GETs, own daemon thread, 4 s timeout, paced,
    counted in the public-read meter, no lock held across a request.
"""
import json
import threading
from decimal import Decimal as D

import pytest

from src import pmus_campaign_economics as CE
from src import pmus_sports_two_sided as M
from src import pmus_sports_xv as XV
from src import pmus_tennis as TN
from src import pmus_tennis_kalshi as K
from tests.test_pmus_sports_final_gate import g, sent  # noqa: F401
from tests.test_pmus_tennis_kalshi import (SEC_HALF, SLUG, US_DESC, kev,
                                           pm)

KAL = {"mid": .7, "lo": .69, "hi": .71, "spread": .02}


class Reader:
    def __init__(self):
        self.calls = 0

    def fair(self, slug, ub, ua, live):
        self.calls += 1
        return dict(KAL), None


class WS:
    def fresh_bbo(self, slug):
        return {"bid": D("0.69"), "ask": D("0.71")}


class Intl:
    q = None

    def fresh(self, tok, age):
        return self.q


class Guard:
    max_age = 20

    def __init__(self, tok=None, known=True, q=None):
        self.tok, self._known = tok, known
        self.intl = Intl()
        self.intl.q = q

    def token(self, slug):
        return self.tok

    def known(self, slug):
        return self._known


class V:
    ws = WS()
    states = {SLUG: {"live": True, "period": "S1"}}


class E:
    intl_fair = M.Engine.intl_fair
    _intl_fair_core = M.Engine._intl_fair_core
    _kalshi_tennis_fair = M.Engine._kalshi_tennis_fair
    _intl_quote_present = M.Engine._intl_quote_present
    _intl_refused_why = M.Engine._intl_refused_why
    _fair_src_note = M.Engine._fair_src_note
    fair_source_now = M.Engine.fair_source_now

    def __init__(self, guard):
        self.guard, self.v = guard, V()


@pytest.fixture
def kal(monkeypatch):
    r = Reader()
    monkeypatch.setattr(K, "reader", lambda: r)
    monkeypatch.setattr(M, "RN1_TENNIS", True)
    monkeypatch.setattr(M, "RN1_TENNIS_KALSHI", True)
    return r


# ------------------------------------------------- (1) precedence / fail closed
def test_no_intl_market_listed_falls_back_to_kalshi(kal, monkeypatch):
    monkeypatch.setitem(XV.TENNIS_WHY, SLUG, "not_listed")
    e = E(Guard(tok=None))
    assert e.intl_fair(SLUG) == D("0.7") and kal.calls == 1


def test_intl_mapped_without_fresh_two_sided_quote_falls_back(kal):
    for q in (None, {"bid": 0.69, "ask": None}, {"bid": 0.70, "ask": 0.70}):
        e = E(Guard(tok="TOK", q=q))
        assert e.intl_fair(SLUG) == D("0.7")


@pytest.mark.parametrize("why", [
    "ambiguous_2", "intl_names_ambiguous", "intl_wrong_competition",
    "intl_start_mismatch", "intl_settlement_text_not_verified",
    "intl_market_shape_unverified", "intl_search_failed",
    "us_settlement_text_not_verified", "us_names_ambiguous",
    "doubles_refused", "league_not_enabled", "error:OSError",
    "intl_class_missing_reference", "intl_class_mismatch",
    "intl_class_conflict", None])
def test_refused_intl_mapping_means_no_fair_and_no_kalshi(kal, monkeypatch,
                                                          why):
    monkeypatch.setitem(XV.TENNIS_WHY, SLUG, why)
    e = E(Guard(tok=None))
    assert e.intl_fair(SLUG) is None and kal.calls == 0
    assert e._intl_refused_why(SLUG) == "intl_mapping_refused:%s" % (
        why or "unknown")


def test_mapping_pending_unknown_or_no_guard_fails_closed(kal, monkeypatch):
    monkeypatch.delitem(XV.TENNIS_WHY, SLUG, raising=False)
    assert E(Guard(tok=None, known=False)).intl_fair(SLUG) is None
    assert E(Guard(tok=None, known=True)).intl_fair(SLUG) is None
    assert E(None).intl_fair(SLUG) is None
    assert kal.calls == 0


@pytest.mark.parametrize("q", [
    {"bid": 0.60, "ask": 0.70},            # wide
    {"bid": 0.97, "ask": 0.98},            # outside 5c..95c
    {"bid": 0.29, "ask": 0.30},            # orientation by price: disagrees
])
def test_intl_quote_rejected_by_gates_means_no_fair(kal, q):
    e = E(Guard(tok="TOK", q=q))
    assert e.intl_fair(SLUG) is None and kal.calls == 0


def test_intl_good_wins_and_kalshi_is_never_asked(kal):
    e = E(Guard(tok="TOK", q={"bid": 0.69, "ask": 0.70}))
    assert e.intl_fair(SLUG) == D("0.695") and kal.calls == 0


def test_resolver_hook_records_why_for_the_fallback(monkeypatch):
    monkeypatch.setenv("PMUS_RN1_TENNIS", "1")
    monkeypatch.setenv("PMUS_RN1_TENNIS_LEAGUES", "atp")
    monkeypatch.delenv("PMUS_RN1_TENNIS_KALSHI", raising=False)
    m = dict(pm(), description=US_DESC)
    assert XV.resolve_market(lambda p: {"events": []}, SLUG, m) is None
    assert XV.TENNIS_WHY[SLUG] == "not_listed"
    ev = {"slug": "wta-guna-ilkel-2026-11-29", "closed": False,
          "markets": [{"slug": "wta-guna-ilkel-2026-11-29",
                       "sportsMarketType": "moneyline", "closed": False,
                       "outcomes": json.dumps(["Robert Guna", "Cem Ilkel"]),
                       "clobTokenIds": json.dumps(["A", "B"]),
                       "gameStartTime": "2026-11-29 13:30:00+00"}]}
    assert XV.resolve_market(lambda p: {"events": [ev]}, SLUG, m) is None
    assert XV.TENNIS_WHY[SLUG] == "intl_wrong_competition"
    assert XV.resolve_market(lambda p: None, SLUG, m) is None
    assert XV.TENNIS_WHY[SLUG] == "intl_search_failed"


@pytest.mark.parametrize("events,why", [
    ([kev(), kev(day="26NOV30")], "kalshi_ambiguous_2"),
    ([kev(sec=SEC_HALF)], "kalshi_walkover_pays_otherwise"),
    ([kev(prim="If {y} wins the Guna vs Ilkel professional tennis match in "
                "the 2026 ATP Chisinau after a ball has been played, then "
                "the market resolves to Yes.")],
     "kalshi_competition_mismatch"),
    ([kev(ser="KXATPMATCH", prim="If {y} wins the Guna vs Ilkel match in "
          "the 2026 ATP Challenger Chisinau after a ball has been played, "
          "then the market resolves to Yes.")],
     "kalshi_competition_mismatch"),
])
def test_kalshi_mapping_doubt_fails_closed(events, why):
    info = {}
    assert K.resolve(SLUG, pm(), events, info) is None and info["why"] == why
    r = K.Reader(lambda p: {"events": [
        e for e in events if "series_ticker=%s&" % K.series_of(
            e["event_ticker"]) in p]}, clock=lambda: 1.0)
    r.note(SLUG, pm())
    r.poll_once()
    assert r.fair(SLUG, .69, .71, live=True) == (None, why)


# ---------------------------------------------------------- (2) 60 s cutoff
def test_unchanged_cutoff_is_60_and_tighten_only(monkeypatch):
    monkeypatch.delenv("PMUS_RN1_TENNIS_KALSHI_UNCHANGED_MAX_S",
                       raising=False)
    assert K.unchanged_max_s() == 60.0
    monkeypatch.setenv("PMUS_RN1_TENNIS_KALSHI_UNCHANGED_MAX_S", "300")
    assert K.unchanged_max_s() == 60.0
    monkeypatch.setenv("PMUS_RN1_TENNIS_KALSHI_UNCHANGED_MAX_S", "45")
    assert K.unchanged_max_s() == 45.0


def test_book_unchanged_61s_refused_59s_kept():
    r = K.Reader(lambda p: {}, clock=lambda: 0.0)
    q = {"bid": .5, "ask": .51, "bid_size": 500, "ask_size": 500, "t": 0,
         "chg": 0.0}
    assert r.frozen_why("T", q, 59.0, .5, .51) is None
    assert r.frozen_why("T", q, 61.0, .5, .51) == "kalshi_book_unchanged"


# ------------------------------------------------- (3) fair_source attribution
def _lines(capsys, kind):
    pre = "PMUS_TWO_SIDED "
    return [json.loads(x[len(pre):]) for x in
            capsys.readouterr().out.splitlines()
            if x.startswith(pre) and '"kind":"%s"' % kind in x]


T1 = "aec-atp-a-b-2026-11-30"


def test_order_carries_fair_source_only_with_the_flag(g, capsys,  # noqa: F811
                                                       monkeypatch):
    e, v = g
    monkeypatch.setattr(M, "LOG_FAIR_SOURCE", False)
    e.place(T1, "YES", D("0.47"), D("1"), "rn1_open")
    row = _lines(capsys, "ORDER")[-1]
    assert "fair_source" not in row
    assert "fair_sources" not in e.b.m(T1)
    monkeypatch.setattr(M, "LOG_FAIR_SOURCE", True)
    e._fair_src_note(T1, "kalshi")
    # a completion needs a held imbalance (always-on completion sizing
    # safety, merged from dev/l5-completion-fix): the YES leg has filled
    e.b.m(T1)["pos"]["YES"], e.b.m(T1)["cost"]["YES"] = "1", "0.47"
    e.place(T1, "NO", D("0.45"), D("1"), "two_sided_complete")
    assert _lines(capsys, "ORDER")[-1]["fair_source"] == "kalshi"
    e._fair_src_note(T1, "intl")
    e.place(T1, "YES", D("0.46"), D("1"), "rn1_extend")
    assert _lines(capsys, "ORDER")[-1]["fair_source"] == "intl"
    mk = e.b.m(T1)
    assert M.Engine.fair_source_of(mk) == ["kalshi", "intl"]
    assert e.fair_source_kw(mk) == {"fair_source": ["kalshi", "intl"]}
    assert len(sent(v)) == 3                 # attribution changed no order


def test_source_note_never_changes_the_fair(kal, monkeypatch):
    monkeypatch.setitem(XV.TENNIS_WHY, SLUG, "not_listed")
    e = E(Guard(tok=None))
    monkeypatch.setattr(M, "LOG_FAIR_SOURCE", False)
    a = e.intl_fair(SLUG)
    monkeypatch.setattr(M, "LOG_FAIR_SOURCE", True)
    assert e.intl_fair(SLUG) == a and e.fair_source_now(SLUG) == "kalshi"
    e.guard = Guard(tok="TOK", q={"bid": 0.69, "ask": 0.70})
    e.intl_fair(SLUG)
    assert e.fair_source_now(SLUG) == "intl"
    e.guard = Guard(tok="TOK", q={"bid": 0.60, "ask": 0.70})
    assert e.intl_fair(SLUG) is None and e.fair_source_now(SLUG) == "none"


def _pilot():
    row = {"status": "settled", "yes": "2", "no": "2", "cost": "1.90",
           "fills": 4, "completed_pairs": "2", "pair_edge": "0.10",
           "residual_qty": "0", "residual_cost": "0", "net": "0.10",
           "realized_net": "0.10"}
    return {"by_market": {"aec-atp-a-b-2026-11-30": row,
                          "aec-atp-c-d-2026-11-30": dict(row, net="-0.20")}}


def test_economics_by_source_and_unchanged_without_it():
    base = CE.economics(_pilot(), [], since=None)
    assert "by_source" not in base and all(
        "fair_source" not in m for m in base["by_market"].values())
    out = CE.economics(_pilot(), [], since=None, fair_sources={
        "aec-atp-a-b-2026-11-30": "intl",
        "aec-atp-c-d-2026-11-30": ["kalshi", "intl"]},
        markouts_by_source={"kalshi": {"h": {"30": {"mean_markout": -.01}}}})
    assert out["by_market"]["aec-atp-c-d-2026-11-30"]["fair_source"] == \
        ["kalshi", "intl"]
    bs = out["by_source"]
    assert bs["intl"]["settled_net_usd"] == "0.10"
    assert bs["kalshi"]["settled_net_usd"] == "-0.20"
    assert bs["kalshi"]["source_changed"] == 1
    assert bs["kalshi"]["matched_pair_edge_usd"] == "0.10"
    assert bs["kalshi"]["markout_mean"] == {"30": -.01}
    strip = {k: v for k, v in out.items()
             if k not in ("by_source", "by_source_rule")}
    for m in strip["by_market"].values():
        m.pop("fair_source")
    assert strip == base


CAMPAIGN_FIELDS = {          # by_source field -> campaign field
    "markets": "markets", "fills": "fills", "contracts": "contracts",
    "spend_usd": "spend_usd", "completed_pairs": "completed_pairs",
    "matched_pair_edge_usd": "pair_edge_usd",
    "residual_contracts": "residual_contracts",
    "residual_cost_usd": "residual_cost_usd",
    "fees_charged_usd": "fees_charged_usd",
    "settled_trading_usd": "settled_trading_usd",
    "realized_cash_basis_usd": "realized_cash_basis_usd",
    "rewards_paid_usd": "rewards_paid_usd",
    "rewards_pending_usd": "rewards_pending_usd",
    "rewards_skipped_usd": "rewards_skipped_usd",
    "rewards_other_usd": "rewards_other_usd",
    "settled_net_usd": "net_realized_usd"}
MIX = "aec-atp-e-f-2026-11-30"


def _mixed():
    """A market opened on Kalshi, extended on Kalshi, completed on intl;
    3 YES (Kalshi 1 @.40 + 2 @.42) / 2 NO (intl 2 x 1 @.52): 2 pairs,
    1 YES residual (the second Kalshi order's last contract)."""
    pilot = _pilot()
    pilot["by_market"][MIX] = {
        "status": "settled", "yes": "3", "no": "2", "cost": "2.28",
        "fills": 4, "completed_pairs": "2", "pair_edge": "0.12",
        "residual_qty": "1", "residual_cost": "0.42", "net": "0.70",
        "realized_net": "0.70", "fees_charged": "0.03"}
    pilot["by_market"]["aec-atp-g-h-2026-11-30"] = {
        "status": "open", "yes": "1", "no": "0", "cost": "0.30", "fills": 1,
        "completed_pairs": "0", "residual_qty": "1", "residual_cost": "0.30",
        "net": "-0.30", "realized_net": None}
    fills = {MIX: [
        {"side": "YES", "qty": "1", "cost": "0.40", "source": "kalshi"},
        {"side": "YES", "qty": "2", "cost": "0.84", "source": "kalshi"},
        {"side": "NO", "qty": "1", "cost": "0.52", "source": "intl"},
        {"side": "NO", "qty": "1", "cost": "0.52", "source": "intl"}],
        "aec-atp-g-h-2026-11-30": [
            {"side": "YES", "qty": "1", "cost": "0.30", "source": "intl"}]}
    rows = [{"marketSlug": MIX, "date": "2026-11-30", "reward": "0.50",
             "status": "PAID"},
            {"marketSlug": MIX, "date": "2026-11-30", "reward": "0.07",
             "status": "PENDING"}]
    return CE.economics(pilot, rows, since=None, fair_sources={
        "aec-atp-a-b-2026-11-30": "intl",
        "aec-atp-c-d-2026-11-30": ["kalshi", "intl"],
        MIX: ["kalshi", "intl"], "aec-atp-g-h-2026-11-30": "intl"},
        fair_fills=fills)


def test_mixed_source_market_attributed_once_and_sums_exact():
    out = _mixed()
    camp, bs = out["campaign"], out["by_source"]
    for f_, cf in CAMPAIGN_FIELDS.items():
        tot = sum(D(str(v.get(f_) or 0)) for v in bs.values())
        assert tot == D(str(camp[cf])), (f_, tot, camp[cf])
    k, i = bs["kalshi"], bs["intl"]
    # each fill once, to its own order's source (the meter's 4 fills)
    # (c-d: 4 to its opening kalshi; MIX: 2 kalshi + 2 intl orders; a-b 4
    # and g-h 1 to intl)
    assert (k["fills"], i["fills"]) == (4 + 2, 4 + 2 + 1)
    # matched legs: 2 Kalshi YES + 2 intl NO -> pair edge 50/50; the
    # residual (Kalshi YES) carries settled - pair edge
    assert D(k["matched_pair_edge_usd"]) - D("0.06") == \
        D(str(_mixed_part("kalshi", "c")))
    assert D(i["residual_contracts"]) == D("1")      # the g-h intl lone leg
    assert D(k["residual_contracts"]) == D("1")      # MIX's Kalshi YES
    mix_k = D("0.06") + (D("0.70") - D("0.12"))
    assert D(k["settled_trading_usd"]) - mix_k == D(str(
        _mixed_part("kalshi", "settled_c")))
    # rewards pro rata contracts on MIX: Kalshi 3/5, intl 2/5
    assert D(k["rewards_paid_usd"]) == D("0.30") and \
        D(i["rewards_paid_usd"]) == D("0.20")
    assert out["by_source_rule"] == CE.ATTRIBUTION_RULE


def _mixed_part(src, what):
    """The c-d market (opening kalshi, no per-fill data): whole market to
    the opening source."""
    return {"c": D("0.10"), "settled_c": D("-0.20")}[what] \
        if src == "kalshi" else 0


# ------------------------------------------------------- (4) Kalshi reads
def test_reads_are_keyless_gets_with_a_4s_timeout(monkeypatch):
    seen = {}

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"{}"

    def urlopen(req, timeout):
        seen["method"], seen["timeout"] = req.get_method(), timeout
        seen["headers"] = {k.lower() for k in req.headers}
        seen["url"] = req.full_url
        return Resp()
    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    K._get("/markets?tickers=X")
    assert seen["method"] == "GET" and seen["timeout"] == 4.0
    assert not seen["headers"] & {"authorization", "kalshi-access-key",
                                  "kalshi-access-signature", "cookie"}
    assert seen["url"].startswith("https://api.elections.kalshi.com/")


def test_every_read_is_metered_and_no_lock_held_during_it(monkeypatch):
    paths = []
    monkeypatch.setattr(K, "METER", paths.append)
    holder = {}

    def get(path):
        assert not holder["r"]._lock.locked()      # never across a request
        if path.startswith("/events?series_ticker=KXATPCHALLENGERMATCH"):
            return {"events": [kev()]}
        if path.startswith("/events"):
            return {"events": []}
        return {"markets": []}
    r = holder["r"] = K.Reader(get, clock=lambda: 1.0)
    r.note(SLUG, pm())
    r.poll_once()
    assert len(paths) == 3 and paths[-1].startswith("/markets?tickers=")
    monkeypatch.setattr(K, "METER", lambda p: 1 / 0)   # a broken meter
    r.poll_once()                                      # is ignored
    assert r.stats["errors"] == 0


def test_reader_runs_on_its_own_daemon_thread_paced(monkeypatch):
    started = {}

    class Th:
        def __init__(self, target, daemon, name):
            started.update(daemon=daemon, name=name)

        def start(self):
            started["go"] = True
    monkeypatch.setattr(threading, "Thread", Th)
    r = K.Reader(lambda p: {})
    r.start()
    assert started == {"daemon": True, "name": "kalshi-tennis", "go": True}
    assert r.poll_s >= 1.0


def test_engine_wires_the_public_meter_not_the_signed_budget(monkeypatch):
    monkeypatch.setattr(M, "RN1_TENNIS_KALSHI", True)
    monkeypatch.setattr(K, "METER", None)
    notes = []

    class Ven:
        def _gw_note(self, table, path):
            notes.append((table, path))

    class Bk:
        d = {}
    try:
        M.Engine(Ven(), Bk())
    except Exception:                                 # noqa: BLE001
        pass                                # only the wiring line matters
    assert K.METER is not None
    K.METER("/markets?tickers=A,B")
    assert notes == [("by_route", "/kalshi/markets")]
    monkeypatch.setattr(K, "METER", None)


def test_meter_reaches_public_recent_rps(monkeypatch):
    monkeypatch.setattr(M, "PUBLIC_RPS_MAX", 10.0)
    v = M.Venue.__new__(M.Venue)
    v._gw_note("by_route", "/kalshi/markets")
    v._gw_note("by_route", "/kalshi/markets")
    assert v.public_recent_rps() > 0
    assert v.gateway_report()["recent_by_route"] == {
        "GET /kalshi/markets": 2}


def test_engine_fair_fills_feed_is_per_order_in_placement_order():
    class B:
        d = {"markets": {MIX: {"orders": {
            "o1": {"side": "YES", "px": "0.40", "filled": "1",
                   "fill_cost": "0.40", "fair_source": "kalshi"},
            "o2": {"side": "NO", "px": "0.52", "filled": "0",
                   "fair_source": "intl"},
            "o3": {"side": "NO", "px": "0.52", "filled": "2"}}}}}

    class Eng:
        fair_fills_by_market = M.Engine.fair_fills_by_market
        b = B()
    assert Eng().fair_fills_by_market() == {MIX: [
        {"side": "YES", "qty": "1", "cost": "0.40", "source": "kalshi"},
        {"side": "NO", "qty": "2", "cost": "1.04", "source": "none"}]}
