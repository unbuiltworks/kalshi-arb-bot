"""P1 accumulation extension of the Sports Win-Win maker (offline, default
OFF, synthetic inputs only). Issue #251."""
import json
import pathlib
from dataclasses import replace
from decimal import Decimal as D

from src import sports_winwin_maker as W
from src import sports_winwin_shadow as S

A = W.ACCUM_DEFAULT
BOOK = W.Book(D("0.50"), D("0.52"), D(50), D(50))
FAIR = (D("0.56"), D("0.58"))          # YES cheap vs the quote at 0.48
OK = dict(book_age_s=0.5, fair_age_s=1.0, tte_s=7200.0, loss_stopped=False)
NONE = {"YES": None, "NO": None}


def run(inv=None, resting=None, book=BOOK, fair=FAIR, acfg=A, **kw):
    args = dict(OK)
    args.update(kw)
    return W.accumulate(acfg, W.PMUS, book, inv or W.Inventory(),
                        resting or dict(NONE), fair=fair, **args)


def act(out, s):
    a = out["actions"][s]
    return a if isinstance(a, str) else a[0]


# ------------------------------------------------------------- economics
def test_marginal_delta_vector_and_ev_exact():
    e = W.evaluate_add(W.Inventory(), "YES", D("0.48"), D(5), venue=W.PMUS,
                       acfg=A, fair=FAIR, resting=NONE)
    assert e["delta_vector"] == {"YES": D("2.60"), "NO": D("-2.40")}
    assert e["fee"] == 0                              # PMUS maker fee 0
    assert e["ev"] == D(5) * (D("0.56") - D("0.02") - D("0.48"))
    assert e["floor_after"] == D("-2.40") and e["d_floor"] == D("-2.40")


def test_void_state_included_when_configured():
    a = replace(A, void_px=D("0.5"))
    e = W.evaluate_add(W.Inventory(), "NO", D("0.30"), D(10), venue=W.PMUS,
                       acfg=a, fair=FAIR, resting=NONE)
    assert e["delta_vector"]["VOID"] == D("2.00")


def test_taker_fee_and_log_only():
    out = run()
    for s in W.SIDES:
        t = out["taker_eval"][s]
        assert t["taker"] and t["executable"] is False \
            and t["authorized"] is False and t["fee"] > 0
    assert out["taker_eval"]["YES"]["px"] == D("0.52")
    # no action anywhere is a taker action
    assert all(not isinstance(a, tuple) or len(a) == 3
               for a in out["actions"].values())


def test_rewards_never_in_ev():
    a = run(credited_reward_usd=D("5"))
    b = run()
    assert a["evals"] == b["evals"] and a["actions"] == b["actions"]
    assert a["rewards"] == {"credited_usd": D("5"), "in_ev": False}


# ------------------------------------------------------------ accumulation
def test_repeat_same_side_fills_extend():
    st = W.AccumState()
    for i in range(3):
        out = run(st.inventory(), st.resting)
        assert act(out, "YES") in ("NEW", "KEEP", "REPLENISH")
        if i:
            assert out["evals"]["YES"]["role"] == "EXTEND"
        _, px, q = out["actions"]["YES"] if act(out, "YES") != "KEEP" \
            else ("KEEP",) + st.resting["YES"]
        st.resting["YES"] = (px, q)
        st.on_fill("YES", px, D(2))
    assert st.inventory().qty == {"YES": D(6), "NO": D(0)}


def test_asymmetric_inventory_allowed_and_no_forced_pairing():
    inv = W.Inventory()
    inv.add("YES", D("0.48"), D(4))
    out = run(inv)
    # NO is worth at most 1 - 0.58 = 0.42 - haircut < its quote 0.46
    assert act(out, "NO") == "NONE"
    assert out["evals"]["NO"]["reason"] == "marginal_ev_not_positive"
    assert act(out, "YES") == "NEW"
    assert out["evals"]["YES"]["role"] == "EXTEND"


def test_unfavorable_marginal_ev_no_action():
    out = run(fair=(D("0.40"), D("0.62")))
    assert out["actions"] == {"YES": "NONE", "NO": "NONE"}
    for s in W.SIDES:
        assert out["evals"][s]["reason"] == "marginal_ev_not_positive"


def test_haircut_is_conservative_and_configurable():
    fair = (D("0.495"), D("0.505"))
    assert act(run(fair=fair, acfg=replace(A, adverse_haircut=ZERO)),
               "YES") == "NEW"
    assert act(run(fair=fair), "YES") == "NONE"


ZERO = D(0)


def test_replenishment_after_partial_and_full_fill():
    st = W.AccumState()
    out = run(st.inventory(), st.resting)
    _, px, q = out["actions"]["YES"]
    st.resting["YES"] = (px, q)
    st.on_fill("YES", px, D(1))                 # partial: 4 of 5 left
    assert act(run(st.inventory(), st.resting), "YES") == "KEEP"
    st.on_fill("YES", px, D(2))                 # 2 of 5 left < 50%
    o = run(st.inventory(), st.resting)
    assert act(o, "YES") == "REPLENISH" and o["actions"]["YES"][2] == q
    st.on_fill("YES", px, D(2))                 # full fill
    assert st.resting["YES"] is None
    assert act(run(st.inventory(), st.resting), "YES") == "NEW"


def test_time_to_expiry_size_decay_and_cutoff():
    assert W.accum_size(A, 7200) == D(5)
    assert W.accum_size(A, 1800) == D(2)         # 5 * 0.5
    assert W.accum_size(A, 400) == D(1)          # floor at min_size_frac
    o = run(tte_s=1800.0)
    assert o["actions"]["YES"][2] == D(2)
    o = run(resting={"YES": (D("0.48"), D(5)), "NO": None}, tte_s=100.0)
    assert o["status"] == "HOLD" and o["why"] == "near_expiry"
    assert o["actions"] == {"YES": "CANCEL", "NO": "NONE"}


def test_boundary_prices():
    a = replace(A, limits=replace(W.CONFIG_B, px_min=D("0.01"),
                                  px_max=D("0.99")))
    lo = W.Book(D("0.02"), D("0.04"))          # YES quote 0.00 < 0.01
    o = run(book=lo, fair=(D("0.10"), D("0.12")), acfg=a)
    assert o["evals"]["YES"]["reason"] == "boundary_px"
    hi = W.Book(D("0.97"), D("0.99"))          # YES quote 0.95
    o = run(book=hi, fair=(D("0.98"), D("0.99")), acfg=a)
    # max gain per contract at 0.99 is 0.01; taker at 0.99 cannot clear fee
    assert o["taker_eval"]["YES"]["ev"] <= 0
    # NO quote 1-0.99-0.02 = -0.01: boundary
    assert o["evals"]["NO"]["reason"] == "boundary_px"
    edge = W.Book(D("0.03"), D("0.05"))        # YES quote exactly 0.01
    o = run(book=edge, fair=(D("0.20"), D("0.22")), acfg=a)
    assert o["actions"]["YES"][1] == D("0.01")
    # default limits keep the existing 0.05..0.95 bounds unchanged
    assert run(book=edge, fair=(D("0.20"), D("0.22")))["evals"]["YES"][
        "reason"] == "boundary_px"


def test_stale_inputs_stop_and_cancel():
    r = {"YES": (D("0.48"), D(5)), "NO": None}
    for kw, why in ((dict(book_age_s=9.0), "stale_book"),
                    (dict(book_age_s=None), "stale_book"),
                    (dict(fair_age_s=60.0), "stale_fair"),
                    (dict(fair_age_s=None), "stale_fair")):
        o = run(resting=r, **kw)
        assert o["status"] == "STOP" and o["why"] == why
        assert o["actions"] == {"YES": "CANCEL", "NO": "NONE"}
    assert run(fair=None)["why"] == "no_fair"
    assert run(book=W.Book(D("0.52"), D("0.50")))["why"] == "crossed_book"


def test_loss_stop_and_unknown_loss_state():
    assert run(loss_stopped=True)["why"] == "loss_stop"
    assert run(loss_stopped=None)["why"] == "loss_state_unknown"


def test_inventory_caps_reused_unchanged():
    inv = W.Inventory()
    inv.add("YES", D("0.48"), D(20))           # $9.60 of $12
    o = run(inv)
    e = o["evals"]["YES"]
    # per_market_usd 12: 9.60 + 0.48*q <= 12 -> q <= 5, but max_loss 5:
    # floor -9.60 - 0.48q must stay >= -5 -> refused outright
    assert e["reason"] == "limit:max_loss_usd" and act(o, "YES") == "NONE"
    lim = A.limits
    assert (lim.per_market_usd, lim.max_loss_usd, lim.max_imbalance,
            lim.max_qty) == (D(12), D(5), D(15), D(15))


def test_shrinks_to_fit_limits():
    inv = W.Inventory()
    inv.add("YES", D("0.48"), D(8))            # floor -3.84
    o = run(inv)
    # -3.84 - 0.48q >= -5 -> q <= 2
    assert o["actions"]["YES"] == ("NEW", D("0.48"), D(2))


def test_pending_orders_count_as_exposure():
    inv = W.Inventory()
    inv.add("YES", D("0.48"), D(4))            # floor -1.92
    free = run(inv)
    assert free["actions"]["YES"][2] == D(5)
    # a resting NO order can fill: usd and worst floor include it
    r = {"YES": None, "NO": (D("0.30"), D(9))}
    e = W.evaluate_add(inv, "YES", D("0.48"), D(5), venue=W.PMUS, acfg=A,
                       fair=FAIR, resting=r)
    assert e["usd_after"] == D("1.92") + D("2.40") + D("2.70")
    # worst corner: candidate fills, NO order does not, NO wins
    assert e["floor_after"] == -(D("1.92") + D("2.40"))
    assert e["floor_before"] == D("-1.92")
    # a large pending NO order consumes the market cap / loss budget
    big = {"YES": None, "NO": (D("0.30"), D(30))}
    o = run(inv, big)
    assert act(o, "YES") == "NONE"
    assert o["evals"]["YES"]["reason"].startswith("limit:")
    assert o["evals"]["YES"]["usd_after"] >= D("1.92") + D("9.00")


def test_restart_state_reload_identical():
    st = W.AccumState()
    st.on_fill("YES", D("0.48"), D(3))
    st.resting = {"YES": (D("0.48"), D(2)), "NO": None}
    blob = json.dumps(st.to_json())
    st2 = W.AccumState.from_json(json.loads(blob))
    assert st2.fills == st.fills and st2.resting == st.resting
    assert run(st.inventory(), st.resting) == run(st2.inventory(), st2.resting)


# ----------------------------------------------------------- default off
def test_flag_default_off_and_exact():
    assert not W.accumulation_on({})
    for v in ("", "0", "true", "YES", "on"):
        assert not W.accumulation_on({W.ACCUM_ENV: v})
    assert W.accumulation_on({W.ACCUM_ENV: "1"})


def test_default_off_parity_with_78a8e346():
    """With the accumulation flag absent, decide() and the shadow log are
    identical to the golden outputs generated at 78a8e346."""
    from tests import sports_winwin_parity_grid as G
    gold = json.loads(pathlib.Path(
        "tests/fixtures/sports_winwin_parity_78a8e346.json").read_text())
    assert G.outputs() == gold


def test_shadow_logs_accumulation_only_when_on():
    mk = {"pos": {"YES": "4", "NO": "0"}, "cost": {"YES": "1.92", "NO": "0"},
          "orders": {}}
    calls = []
    S.shadow_pass("x", mk, {"bid": "0.50", "ask": "0.52"},
                  lambda k, **kw: calls.append(kw), env={S.ENV: "1"})
    assert "accumulation" not in calls[0]
    calls = []
    env = {S.ENV: "1", W.ACCUM_ENV: "1"}
    S.shadow_pass("x", mk, {"bid": "0.50", "ask": "0.52"},
                  lambda k, **kw: calls.append(kw), env=env)
    a = calls[0]["accumulation"]
    assert a["status"] == "STOP" and a["why"] == "loss_state_unknown"
    calls = []
    S.shadow_pass("x", mk, {"bid": "0.50", "ask": "0.52"},
                  lambda k, **kw: calls.append(kw), env=env,
                  accum_inputs=dict(OK, fair=("0.56", "0.58")))
    a = calls[0]["accumulation"]
    assert a["status"] == "RUN" and a["actions"]["YES"][0] == "NEW"
    json.dumps(calls[0])                     # log line is JSON-safe
    assert mk["orders"] == {}


def test_accumulation_has_no_order_or_authorization_path():
    src = pathlib.Path("src/sports_winwin_maker.py").read_text()
    for bad in ("place_order", "submit", "post_order", "requests",
                "authorize(", "TAKER_ALLOWED"):
        assert bad not in src
