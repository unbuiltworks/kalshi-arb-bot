"""fix2 (live 2026-12-12, release cf7ec2d79): the production runner +
controller + executor driven END TO END with the exact generated campaign
configuration (scripts/l5_btc5m_arming_package.py arm set) against a
SIMULATED venue. Offline and deterministic; nothing here is evidence about
the real venue or about economics. It proves the sequence:

  * every submission gate passes with the full arm set, and Win-Win PAIR
    (phased=2) orders reach the transport (they were all refused NOT_ARMED
    live because L5_BTC5M_LIVE was not in the campaign variable set);
  * without L5_BTC5M_LIVE the window-start preflight now FAILS CLOSED and
    the transport is never armed;
  * the Win-Win lifecycle (initial purchase, repeated accumulation,
    profitable completion, continued accumulation after pairing) and the
    no-reversal case (caps hold, no loss-making pair is forced);
  * hard expiry / halt / pause / shadow block every submission, including
    after a simulated restart on the same durable ledger;
  * the generator's arm set and close-out set.
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
import os
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_readiness as READY
from src import l5_btc5m_runner as RUN
from src import l5_btc5m_winwin_seed as WW
from src import l5_campaign_approval as CA
from src import l5_live_authorization as AUTH
from tests import test_l5_btc5m_execution as T5
from tests import test_l5_btc5m_runner as TR

UTC = dt.timezone.utc
T0 = dt.datetime(2026, 12, 12, 18, 20, tzinfo=UTC)
ISSUED = dt.datetime(2026, 12, 12, 17, 50, 1, tzinfo=UTC)
CID = "btc5m-pair24-20261212-1820z"
M0 = "cpc-btc-updown-5m-2026-12-12-1820z"

_spec = importlib.util.spec_from_file_location(
    "arming_pkg", os.path.join(os.path.dirname(__file__), "..", "scripts",
                               "l5_btc5m_arming_package.py"))
PKG = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(PKG)


def package():
    """The 2026-12-12 1820z campaign, regenerated with the flags that
    reproduce ../go/gen.json (only nonces differ)."""
    pkg = PKG.build(T0, CID, CID, ISSUED, n=24, accumulation=True,
                    accumulation_all=True, loss_usd="2.00",
                    window_loss_usd="0.50", exposure_usd="2.00",
                    daily_loss_usd="5.00", unmatched_usd="0.40",
                    stop_k="3", stop_usd="0.15", dynamic_accum=True,
                    adaptive_completion="ON", ac_budget_usd="0.05",
                    hard_expiry=dt.datetime(2026, 12, 12, 20, 20,
                                            tzinfo=UTC))
    also = {"L5_BTC5M_CAMPAIGN": "ON", "L5_BTC5M_ACCUMULATION": "ALL",
            **PKG.winwin_phased_vars(True, mode=2)}
    return pkg, PKG.arm_set(pkg, also)


SID = "dummy-session-id-fix2"


class Venue(TR.LiveVenue):
    """LiveVenue whose window is T0 and whose fills follow the scripted
    book: a resting maker BUY fills when that side's ask reaches it."""

    def settlement(self, slug):
        done = self.clock() >= T0.timestamp() + self.settle_after_s
        return {"terminal": done, "settlement_px":
                D(self.settle_px) if done else None,
                "not_terminal_reason": None if done else "STATE_NOT_TERMINAL"}


def apply_arm_env(mp, tmp_path, clock, arm, drop=()):
    T5.authorize_5m(mp, tmp_path, now_fn=lambda: dt.datetime.fromtimestamp(
        clock(), UTC), starts=(T0,))
    for k, v in arm.items():
        if k in drop:
            mp.delenv(k, raising=False)
            continue
        if k == "PMUS_Q1_ARM":
            v = SID                       # the ${{PMUS_Q1_SESSION_ID}} reference
        mp.setenv(k, v)
    mp.setenv("PMUS_Q1_SESSION_ID", SID)
    # the approval gate reads L5_CAMPAIGN_APPROVAL; the lane carries the
    # package's L5_CAMPAIGN_APPROVAL_BTC5M document there (same value)
    if "L5_CAMPAIGN_APPROVAL_BTC5M" in arm:
        mp.setenv(CA.APPROVAL_ENV, arm["L5_CAMPAIGN_APPROVAL_BTC5M"])
    mp.setenv(X.ACCOUNT_CAP_ENV, "10")
    mp.setenv(RUN.HALT_URL_ENV, "http://watchdog.internal:8080")
    mp.setenv("L5_DEPLOYMENT_ID", CID)
    mp.setenv("L5_EXPERIMENT_ID", CID)
    for k in ("L5_LIVE_PROBE_MARKET", "L5_LIVE_AUTH_MARKET_SERIES",
              "L5_WINDOW_STRATEGY", "L5_CAMPAIGN_BUDGET_USD",
              ):
        mp.delenv(k, raising=False)
    # the durable persistent-mode state, and the boot ceremony main() runs
    from src import l5_persistent_mode as PMODE
    mp.setenv(PMODE.STATE_PATH_ENV, str(tmp_path / "pstate" / "state.json"))
    if "L5_BTC5M_LIVE" not in drop:
        got = PMODE.enter_armed(
            raw_campaign=os.environ.get(CA.APPROVAL_ENV),
            first_window_utc=T0,
            not_after_utc=os.environ.get(X.NOT_AFTER_ENV, ""),
            now=T0 - dt.timedelta(minutes=5))
        assert got.get("ok"), got
    # the campaign runs per window with L5_BTC5M_MARKET naming the window
    mp.setenv(X.MARKET_ENV, M0)


class Sim:
    def __init__(self, tmp_path, mp, path, *, settle_px="1", drop=(),
                 extra_env=None):
        self.clock = TR.Clock(T0.timestamp() - 40)
        self.pkg, self.arm = package()
        apply_arm_env(mp, tmp_path, self.clock, self.arm, drop=drop)
        for k, v in (extra_env or {}).items():
            mp.setenv(k, v)
        self.path = path
        self.venue = Venue(self.clock, settle_px=settle_px,
                           settle_after_s=360.0)
        self.ledger = str(tmp_path / "btc5m" / "ledger.json")
        self.ex = X.Btc5mExecutor(
            self.venue, self.ledger,
            now_fn=lambda: dt.datetime.fromtimestamp(self.clock(), UTC))
        self.session = RUN.Session(
            market=M0, executor=self.ex, transport=self.venue,
            root=str(tmp_path / "root"), book_fn=self._book,
            p_fn=lambda m, ws, now: {"ok": True, "p_up": "0.63"},
            risk_fn=TR.ok_risk, halt_fn=TR.ok_halt, clock=self.clock,
            sleep=self.clock.sleep, arm_fn=None,      # the production arm
            max_windows=24,                          # as main() passes
            bounds_fn=lambda m: {
                "start": T0.isoformat(),
                "end": (T0 + dt.timedelta(minutes=5)).isoformat(),
                "source": "VENUE"} if m == M0 else None)
        self.venue.ws_book = TR.MirrorAuthBook(
            lambda: self.path(self.clock() - T0.timestamp()))

    def _book(self, market):
        q = self.path(self.clock() - T0.timestamp())
        bid, ask = D(q["bid"]), D(q["ask"])
        v = self.venue
        for oid, intent in list(v.by_oid.items()):
            if oid in v.full or oid in v.retired:
                continue
            px = D(str(intent["price"]))
            side_ask = ask if intent["side"] == "UP" else D(1) - bid
            side_bid = bid if intent["side"] == "UP" else D(1) - ask
            # a seller reached our price, or the market traded through it
            if side_ask <= px or side_bid < px:
                v.fill(oid)
        return q

    def steps(self):
        return [e for e in self.session.events if e["kind"] == "L5_BTC5M_STEP"]


def oscillating(t):
    """UP mid swings 0.67 -> 0.55 -> 0.75 -> 0.55 -> 0.75: both sides trade
    through resting maker bids repeatedly."""
    import math
    mid = D("0.65") + D(str(round(0.10 * math.sin(t / 25.0), 2)))
    return {"bid": mid - D("0.01"), "ask": mid + D("0.01"), "age_s": 0.1}


def one_way(t):
    """No reversal: UP falls steadily from 0.70 to 0.20 and never returns."""
    mid = max(D("0.21"), D("0.70") - D("0.002") * D(int(t)))
    return {"bid": mid - D("0.01"), "ask": mid + D("0.01"), "age_s": 0.1}


def ww_orders(sim):
    return [s for s in sim.venue.sent if s.get("reason") == WW.REASON]


# ---------------------------------------------------------------- arming
def test_readiness_zero_blockers_for_the_generated_arm_set(tmp_path,
                                                           monkeypatch):
    sim = Sim(tmp_path, monkeypatch, oscillating)
    r = READY.evaluate(market=M0, now=T0 + dt.timedelta(seconds=1))
    assert r["blockers"] == [], r["blockers"]
    g = {x["gate"]: x for x in r["gates"]}
    assert g["winwin_pair_mode"]["ok"] is True
    assert g["executor_arming_refusal"]["ok"] is True
    assert g["pmus_arm_token"]["arm_matches_session"] is True
    # never prints the token or session id values
    assert SID not in json.dumps(r, default=str)
    del sim


def test_without_l5_btc5m_live_preflight_fails_closed(tmp_path, monkeypatch):
    sim = Sim(tmp_path, monkeypatch, oscillating, drop=("L5_BTC5M_LIVE",))
    r = READY.evaluate(market=M0, now=T0 + dt.timedelta(seconds=1))
    assert "executor_arming_refusal:NOT_ARMED" in r["blockers"]
    rep = sim.session.run()
    start = [e for e in sim.session.events
             if e["kind"] == "L5_BTC5M_START"][0]
    assert start["preflight"] == "FAILED"
    assert "readiness:executor_arming_refusal:NOT_ARMED" in \
        start["preflight_failed"]
    assert start["executor_arming_refusal"] == "NOT_ARMED"
    assert start["transport_armed"] is False
    assert sim.venue.sent == [] and rep["submitted"] == 0


def test_every_gate_reported_at_once(tmp_path, monkeypatch):
    Sim(tmp_path, monkeypatch, oscillating, drop=("L5_BTC5M_LIVE",),
        extra_env={"L5_SUBMIT_PAUSE": "1", "L5_SHADOW_ONLY": "1",
                   "L5_LIVE_HALT": "1", "PMUS_Q1_ARM": "other"})
    r = READY.evaluate(market=M0, now=T0 + dt.timedelta(seconds=1))
    gates = {b.split(":", 1)[0] for b in r["blockers"]}
    assert {"submit_pause", "shadow_only", "operator_halt", "pmus_arm_token",
            "executor_arming_refusal"} <= gates


# ---------------------------------------------------------------- lifecycle
def test_pair_mode_orders_reach_transport_fill_and_accumulate(tmp_path,
                                                             monkeypatch):
    sim = Sim(tmp_path, monkeypatch, oscillating)
    rep = sim.session.run()
    steps = sim.steps()
    start = [e for e in sim.session.events
             if e["kind"] == "L5_BTC5M_START"][0]
    assert start["preflight"] == "PASSED" and start["transport_armed"] is True
    assert start["executor_arming_refusal"] is None
    assert all(s["arming_refusal"] is None for s in steps)
    sent = ww_orders(sim)
    assert len(sent) >= 4, len(sent)
    assert all(s["post_only"] is True for s in sent)
    sides = {s["side"] for s in sent}
    assert sides == {"UP", "DOWN"}
    inv = sim.ex.inventory(M0)
    up, dn = D(str(inv["UP"]["qty"])), D(str(inv["DOWN"]["qty"]))
    assert up > 0 and dn > 0                       # pairs formed
    # caps: exposure never above the $2.00 approval / per-side and loss caps
    for s in steps:
        assert s["arming_refusal"] is None
    cost = D(str(inv["UP"]["cost"])) + D(str(inv["DOWN"]["cost"]))
    assert cost <= D("2.00")
    # the payoff floor after settlement accounting
    floor = min(up, dn) - cost
    assert floor > D("-0.50")
    assert rep["settlement"]["settled"] is True
    # settled from booked fills, matched and no residual: a profitable pair
    st = rep["settlement"]
    assert D(str(st["residual_qty"])) == 0 and D(str(st["matched_qty"])) > 0
    assert D(str(st["pair_cost"])) < D("1")
    assert D(str(st["settlement_pnl"])) > 0
    # accumulation continued after the first pair (fills after both sides
    # first held inventory)
    seen, after = set(), 0
    for s_ in steps:
        for f in s_["fills"]:
            if seen == {"UP", "DOWN"}:
                after += 1
            seen.add(f[0])
    assert after >= 2


def test_no_reversal_stays_within_caps_and_forces_no_losing_pair(
        tmp_path, monkeypatch):
    sim = Sim(tmp_path, monkeypatch, one_way, settle_px="0")
    rep = sim.session.run()
    inv = sim.ex.inventory(M0)
    up, dn = D(str(inv["UP"]["qty"])), D(str(inv["DOWN"]["qty"]))
    cu, cd = D(str(inv["UP"]["cost"])), D(str(inv["DOWN"]["cost"]))
    # worst case bounded by the tighter of the $0.40 unmatched and $0.50
    # window limits (before fix2 the seed's 0.60 default reached 0.5992)
    assert up > 0                                  # it did buy, and lost
    assert cu + cd - min(up, dn) <= D("0.40")
    assert D(str(rep["settlement"]["settlement_pnl"])) >= D("-0.40")
    # no loss-making completion: any matched pair cost per share < 1
    if up > 0 and dn > 0:
        assert cu / up + cd / dn < D("1")
    assert rep["settlement"]["settled"] is True


# ---------------------------------------------------------------- disarm
@pytest.mark.parametrize("env,why", [
    ({"L5_LIVE_HALT": "1"}, X.HALT_ENV),
    ({"L5_SHADOW_ONLY": "1"}, X.SHADOW_ONLY_ENV),
    ({"L5_BTC5M_LIVE": ""}, "NOT_ARMED"),
    ({"L5_BTC5M_NOT_AFTER": "2026-12-12T18:20:30Z"}, "NOT_AFTER_PASSED"),
])
def test_disarm_and_expiry_block_after_restart(tmp_path, monkeypatch, env,
                                               why):
    sim = Sim(tmp_path, monkeypatch, oscillating)
    now = T0 + dt.timedelta(seconds=60)
    sim.venue.armed = True                  # as after a successful arm
    assert sim.ex.arming_refusal(M0, now) is None
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    # a restart: a NEW executor on the SAME durable ledger
    ex2 = X.Btc5mExecutor(sim.venue, sim.ledger, now_fn=lambda: now)
    assert ex2.arming_refusal(M0, now) == why
    r = READY.evaluate(market=M0, now=now)
    assert not r["ready"]


def test_submit_pause_blocks_submission(tmp_path, monkeypatch):
    sim = Sim(tmp_path, monkeypatch, oscillating,
              extra_env={"L5_SUBMIT_PAUSE": "1"})
    rep = sim.session.run()
    assert sim.venue.sent == [] and rep["submitted"] == 0
    start = [e for e in sim.session.events
             if e["kind"] == "L5_BTC5M_START"][0]
    assert start["transport_armed"] is False


def test_hard_expiry_passed_blocks(tmp_path, monkeypatch):
    sim = Sim(tmp_path, monkeypatch, oscillating)
    late = dt.datetime(2026, 12, 12, 20, 20, 1, tzinfo=UTC)
    assert sim.ex.arming_refusal(M0, late) is not None
    assert not READY.evaluate(market=M0, now=late)["ready"]


def test_generator_arm_and_closeout_sets():
    pkg, arm = package()
    assert arm["L5_BTC5M_LIVE"] == "ARMED_BY_OWNER"
    assert arm["L5_SHADOW_ONLY"] == "0" and arm["L5_SUBMIT_PAUSE"] == ""
    assert arm["PMUS_Q1_ARM"] == "${{PMUS_Q1_SESSION_ID}}"
    assert arm["L5_BTC5M_WINWIN_SEED"] == "ON"
    assert json.loads(arm["L5_BTC5M_WINWIN_SEED_PARAMS"]) == {"phased": 2}
    # limits unchanged
    assert arm["L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD"] == "0.40"
    assert arm["L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD"] == "0.50"
    co = PKG.closeout_set()
    assert co == {"L5_BTC5M_LIVE": "", "PMUS_Q1_ARM": "",
                  "L5_SHADOW_ONLY": "1", "L5_SUBMIT_PAUSE": "1"}
    # applying the close-out set leaves the executor unable to arm
    env = dict(arm, **co)
    env[X.MARKET_ENV] = M0
    r = READY.evaluate(market=M0, now=T0 + dt.timedelta(seconds=5), env=env)
    gates = {b.split(":", 1)[0] for b in r["blockers"]}
    assert {"executor_arming_refusal", "shadow_only", "submit_pause",
            "pmus_arm_token"} <= gates


def test_stored_armed_does_not_rearm_after_expiry_or_cleared_switch(
        tmp_path, monkeypatch):
    """A durable ARMED written for this campaign (as a boot ceremony does)
    is no permission once the campaign expired or the owner's switch is
    cleared: a 'restarted' process (new executor, same ledger and state)
    refuses every order, and a new ceremony past the expiry is refused."""
    from src import l5_persistent_mode as PMODE
    sim = Sim(tmp_path, monkeypatch, oscillating)
    assert PMODE.read_state().get("state") == PMODE.ARMED
    late = dt.datetime(2026, 12, 12, 20, 20, 5, tzinfo=UTC)
    ex2 = X.Btc5mExecutor(sim.venue, sim.ledger, now_fn=lambda: late)
    sim.venue.armed = True
    assert ex2.arming_refusal(M0, late) is not None
    again = PMODE.enter_armed(
        raw_campaign=os.environ.get(CA.APPROVAL_ENV), first_window_utc=T0,
        not_after_utc=os.environ.get(X.NOT_AFTER_ENV, ""), now=late)
    assert not again.get("ok")
    # cleared switch, same stored ARMED, inside the window
    for k, v in PKG.closeout_set().items():
        monkeypatch.setenv(k, v)
    inside = T0 + dt.timedelta(seconds=30)
    ex3 = X.Btc5mExecutor(sim.venue, sim.ledger, now_fn=lambda: inside)
    assert ex3.arming_refusal(M0, inside) == "NOT_ARMED"
    assert not READY.evaluate(market=M0, now=inside)["ready"]
