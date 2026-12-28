"""BTC5m SIMPLE RULES over THREE consecutive five-minute markets of one campaign.

OFFLINE MECHANISM TEST. The real `Btc5mExecutor`, one production `Session`
per market, the real limits, reservation file, authorization claim, campaign
loss halt and settlement bookkeeping, on the scripted venue. The selector
L5_BTC5M_SIMPLE_RULES is research-only and cannot be armed: it is applied
after each session's start (tests/l5_btc5m_research_session). Fresh synthetic
documents; no order ids, no account data, no live I/O.

EVERY FILL AND EVERY SETTLEMENT BELOW IS SCRIPTED. Quote paths are the step
books recorded in tests/test_l5_btc5m_simple_rules_executor (times and
quotes only) or synthetic. A quote an order could have traded at is not a
fill. No number here is a trading result, realized or expected.

What is real and what is a stand-in:
  real      executor, Session (start, gates, trade loop, close, settle),
            Win-Win set step with the selector on, `_place`, shared
            reservation, authorization claim and window reservation,
            campaign loss halt, envelope, account-risk arithmetic, the
            opening taker recovery, exact-id cancel, durable ledger
  stand-in  the venue (orders, fills, cancels, positions, settlement), the
            clock, the account-risk DOCUMENT (the arithmetic on it is
            real), the reference price, the shared halt; the persistent
            loop of `main()` is not run: `campaign` repeats its
            per-market sequence (one window, settle_wait 0, then
            `reconcile_pending`, then `sync_reservation`)
  masked    readiness / arming see the environment WITHOUT the selector
            (they refuse it: tests/test_l5_btc5m_simple_rules_policy)

PROFILES (opening contracts a side / gross exposure / unmatched cost):
  P0  control    0.50 / 1.00 / 0.40, every stop as the last package
  P1  requested  5 / 10 / 4 with window loss 0.50, campaign 0.50, daily 4:
                 the table does not parse; nothing can be sent
  P2  HYPOTHETICAL, NOT PROPOSED, NOT AUTHORIZED: 5 / 10 / 4 with the
                 smallest limits the stage validation accepts for a
                 one-sided 0.80 leg. Shown only so the mechanics at that
                 size can be observed. Every value is a limit change that
                 needs the owner's explicit approval.
  P3  optional   2 / 4 / 1.60, the same two ways

PINS. Written against the first build of the overlay; brought into tests/ on
the follow-up branch and re-pinned there. Only pinned values moved, each
marked `RE-PINNED` with its cause: the strict one-tick resting rule (every
order one tick under its own bid; a leg is withdrawn alone and the pair is
not re-quoted) or the fee-inclusive loss figures. In the runs of the
re-pinned tests no step trace carries an open-lot refusal (`OPEN_LOT_COST`,
`OPEN_LOT_BOUND`), and they run the same with the open-lot bound off.
"""
import collections
import contextlib
import datetime as dt
import json
import os
from decimal import Decimal as D

import pytest

from scripts import l5_btc5m_arming_package as P
from src import l5_behaviour_probe as PROBE
from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from src import l5_btc5m_readiness as READY
from src import l5_btc5m_runner as R
from src import l5_btc5m_simple_rules as SRM
from src import l5_btc5m_stage_limits as S
from src import l5_btc5m_taker_open as TO
from tests import l5_btc5m_admission_check as A
from tests import test_l5_btc5m_0140_recovery_retry as T
from tests import test_l5_btc5m_simple_rules_executor as E
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests.l5_btc5m_research_session import research_session  # noqa: F401
from tests.test_l5_btc5m_retention_controls import settings, lane, maker  # noqa: F401

T0, ISSUED, CID = F.T0, F.ISSUED, F.CID
ON = {X.SIMPLE_RULES_ENV: "ON"}
OVERLAP = {R.CAMPAIGN_OVERLAP_ENV: R.CAMPAIGN_OVERLAP_TOKEN}
ZERO = D("0")
#: the synthetic account rooms every existing harness run uses (never an account's own figures)
ROOMS = {k: D(v) for k, v in A.simulate_admission.__kwdefaults__.items() if k.endswith("_headroom")}
DUMP = os.environ.get("BTC5M_WINDOWS_DUMP")          # report generator only: a directory for run records


# ------------------------------------------------------------------------------ profiles

def table(contracts, exposure, unmatched, window_loss, campaign, daily, side):
    return dict(stage="%sx3" % contracts, contracts=contracts, windows="3", scaling="OPEN_QTY",
                exposure_usd=exposure, side_usd=side, campaign_loss_usd=campaign, daily_loss_usd=daily,
                window_loss_usd=window_loss, unmatched_usd=unmatched, taker_allowance_usd="0.04",
                taker_allowance_per_contract_usd="0.08")


P0 = table("0.50", "1.00", "0.40", "0.50", "0.50", "4", "1.00")
P1 = table("5", "10.00", "4.00", "0.50", "0.50", "4", "4.00")
#: HYPOTHETICAL ONLY. unmatched 4.00 and exposure 10.00 are the request; the rest is forced:
#:   window_loss 4.00  parse: window loss >= unmatched
#:   side 4.00         parse: side >= unmatched (a 0.80 leg of five costs 4.00)
#:   campaign 4.14     parse: campaign >= window loss; 4.14 = a one-sided 0.80 leg (4.00) plus the
#:                     recovery fee buffer the opening pre-check holds (0.14 at five contracts)
#:   daily 14.14       parse: daily >= campaign + exposure
P2 = table("5", "10.00", "4.00", "4.00", "4.14", "14.14", "4.00")
P3_ASKED = table("2", "4.00", "1.60", "0.50", "0.50", "4", "1.60")
P3_HYPOTHETICAL = table("2", "4.00", "1.60", "1.60", "1.66", "5.66", "1.60")


def packaged(control, stage):
    """`control` with every stage-dependent variable and owner document regenerated by the package
    tool for `stage` (test-only stage table, as the existing `lane` fixture does). Raises SystemExit
    where the tool itself refuses the table."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(P, "STAGE_TABLE", dict(stage))
        kw = dict(t0=T0, issued=ISSUED, deployment=CID, n=3, accumulation=True,
                  loss_usd=stage["campaign_loss_usd"], maker_only=False,
                  window_loss_usd=stage["window_loss_usd"], exposure_usd=stage["exposure_usd"],
                  daily_loss_usd=stage["daily_loss_usd"], stop_k="3", stop_usd="0.15")
        pkg = P.build(campaign_id=CID, accumulation_all=True, dynamic_accum=True,
                      open_qty=stage["contracts"], window_loss_usd_all=stage["window_loss_usd"],
                      unmatched_usd=stage["unmatched_usd"], release_sha="0" * 40,
                      hard_expiry=T0 + dt.timedelta(minutes=15), ww_open_taker_pair_cap="1.15",
                      ww_open_taker_max_loss_usd=stage["taker_allowance_usd"], ww_open_taker_wait_s=30,
                      ww_open_taker_move_ticks=20, **kw)
        assert not P.validate(pkg, **kw)
        arm = P.arm_set(pkg, dict(P.winwin_phased_vars(True, mode=2, two_sided_open=True),
                                  L5_BTC5M_CAMPAIGN="ON", L5_BTC5M_ACCUMULATION="ALL"))
        env = dict(control, **arm)
        assert not P.validate(env, **kw) and not P.stage_failures(env)
    return env


def forced(control, stage):
    """`stage` written by hand into every place a stage is stated (the table, the four owner
    documents and the lane variables), for a table the package tool refuses to produce. Used only
    to observe what the code does with it."""
    env = dict(control)
    env[S.ENV] = json.dumps(stage, sort_keys=True)
    limits = {"L5_PERSISTENT_ENVELOPE": dict(max_aggregate_usd="exposure_usd", max_per_market_usd="exposure_usd",
                                             max_daily_loss_usd="daily_loss_usd"),
              "L5_CAMPAIGN_APPROVAL_BTC5M": dict(max_total_exposure_usd="exposure_usd",
                                                 max_daily_loss_usd="daily_loss_usd"),
              "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN": dict(max_window_loss_usd="window_loss_usd",
                                                        max_window_loss_usd_all="window_loss_usd",
                                                        max_campaign_loss_usd="campaign_loss_usd"),
              "L5_BTC5M_CAMPAIGN_LOSS_HALT": dict(max_loss_usd="campaign_loss_usd")}
    for name, fields in limits.items():
        doc = json.loads(env[name])
        doc[S.DOC_FIELD] = dict(stage)
        doc.update({k: stage[v] for k, v in fields.items()})
        env[name] = json.dumps(doc, separators=(",", ":"))
    env[PROBE.ACCUMULATION_DOC_SHA256_ENV] = PROBE.campaign_document_sha256(env[PROBE.CAMPAIGN_DOC_ENV])
    env.update(L5_BTC5M_OPEN_QTY=stage["contracts"], L5_BTC5M_STRADDLE_MAX_SIDE_USD=stage["side_usd"],
               L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD=stage["unmatched_usd"],
               L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD=stage["window_loss_usd"],
               L5_BTC5M_SIZE_ALL_LIMITS=json.dumps({"unmatched_usd": stage["unmatched_usd"],
                                                    "window_loss_usd": stage["window_loss_usd"]}),
               L5_BTC5M_WINWIN_SEED_PARAMS=json.dumps({"phased": 2, "two_sided_open": True,
                                                       "max_imbalance_shares": stage["contracts"]}))
    return env


@pytest.fixture
def control(settings):
    """P0: the profile every existing simple-rules executor test runs (the last package's limits)."""
    env = T.live_settings(settings)
    assert S.parse(env[S.ENV]) == S.parse(dict(P0, stage=json.loads(env[S.ENV])["stage"]))
    return env


# ------------------------------------------------------------------------------ the campaign driver

def window(rows, *, touch=True, script=None, takes=None, settle="UP", publish=0):
    """One market's script. `rows` [(seconds, UP bid, UP ask)]; `touch`: a resting maker bid fills in
    full at the first later step whose own-side ask is at or below it, a taker order fills in full
    when sent; `script` {step seconds: [(side, cumulative filled quantity)]}; `takes`: filled
    quantity per taker order in the order sent (overrides `touch` for takers); `settle`: the side
    the scripted venue settles to; `publish`: how many LATER windows start before the venue
    publishes that settlement (0: at this window's close; None: never)."""
    return dict(rows=E.rows_of(rows), touch=touch, script=script or {}, takes=takes, settle=settle,
                publish=publish)


def campaign(tmp_path, env, plan, *, extra=None, rooms=None, fault=None, room_usd=None, read_hook=None,
             carried_read=None):
    """`plan` (a list of `window`) traded as consecutive markets of ONE campaign on one scripted
    venue, clock, durable ledger, reservation file and authorization ledger.

    `fault`: (window index, name, argument):
      "cancel_partial"  the first maker cancel of that window finds `argument` contracts filled and
                        needs two more exact-id reads to confirm
      "restart"         a new executor object on the same durable ledger before the first step at or
                        after `argument` seconds
      "crash"           the process dies before the first step at or after `argument` seconds (orders
                        stay at the venue); a new executor AND a new Session resume the same market
    `room_usd`: the campaign loss room the halt reports, for one probe of that gate (None: the
    real one). `rooms`: the stand-in account document's loss rooms.
    `carried_read` (absent by default): the campaign runs on a durable ledger that ALREADY holds the
    rows of an earlier campaign (the caller put that ledger file in `tmp_path` first). Those orders are
    not this venue double's: carried_read(venue order id, seconds since T0) is what an exact-order read
    of one of them returns (or raises). Rows of markets outside this campaign are left out of the
    per-market usage cross-check below, which is about this campaign's markets."""
    rooms = dict(ROOMS, **(rooms or {}))
    starts = [T0 + dt.timedelta(seconds=300 * i) for i in range(len(plan))]
    markets = [P.slug(s) for s in starts]
    out = {"markets": markets, "windows": [], "steps": [], "orders": [], "peak": {}}
    live = {"i": 0, "in_step": False}
    publish_at = {}
    for i, w in enumerate(plan):
        if w["publish"] is not None:
            publish_at[markets[i]] = starts[i].timestamp() + 300 * (1 + w["publish"])

    def record(t):
        i = max(0, min(len(plan) - 1, int(t // 300)))
        rows = plan[i]["rows"]
        return i, next((r for r in reversed(rows) if r[0] <= t - 300 * i + 1e-5), rows[0])

    def path(t):
        _, row = record(t)
        return dict(bid=D(row[1]), ask=D(row[2]), age_s=.1)

    with pytest.MonkeyPatch.context() as mp, contextlib.redirect_stdout(open(os.devnull, "w")):
        for k in list(os.environ):
            if k.startswith(("L5_", "PMUS_")):
                mp.delenv(k)
        arm = {k: v for k, v in env.items() if k not in X.OPEN_EXPERIMENTS}
        mp.setattr(F, "package", lambda: ({}, arm))
        more = dict(A.SERVICE_ENV, RAILWAY_DEPLOYMENT_ID=CID, L5_SHARED_RESERVATION=str(tmp_path / "reserve.json"),
                    **{READY.RUNNING_SHA_ENV: "0" * 40}, **{k: v for k, v in env.items() if k in X.OPEN_EXPERIMENTS})
        more.update(extra or {})
        if room_usd is not None:
            real_verdict = X.campaign_loss_verdict
            mp.setattr(X, "campaign_loss_verdict",
                       lambda doc, hist, now: dict(real_verdict(doc, hist, now), room_usd=str(room_usd)))
        sim = F.Sim(tmp_path, mp, path, extra_env=more)
        for k, val in (extra or {}).items():                    # after the harness's own defaults
            mp.setenv(k, val)
        sim.ex._ev_waiver_fn = PROBE.evaluate
        v = sim.venue
        submit, read, cancel, positions, depth0 = v.submit, v.order, v.cancel, v.positions, v.ws_book.snapshot

        def now():
            return sim.clock() - T0.timestamp()

        def at():
            return dt.datetime.fromtimestamp(sim.clock(), dt.timezone.utc)

        def settled():
            return sim.ex._ledger["settled"]

        def settlement(slug):
            due = publish_at.get(slug)
            done = due is not None and sim.clock() >= due
            px = D(1) if plan[markets.index(slug)]["settle"] == "UP" else D(0)
            return {"terminal": done, "settlement_px": px if done else None,
                    "not_terminal_reason": None if done else "STATE_NOT_TERMINAL"}

        def risk(now_, own):
            done = {m: str(x) for m, x in sim.ex.day_settled_by_market().items()}
            total = sum(map(D, done.values()), ZERO)
            doc = A._account_doc(now_, rooms["conservative_headroom"] + total, rooms["venue_headroom"])
            r = doc["account_risk"]
            r["lifetime_realized_usd"] = str(D(r["lifetime_realized_usd"]) + total)
            r["retired_results_utc_day"] = dict(utc_day=r["utc_day"], results=done)
            r["utc_day_realized_usd"] = str(total)
            return R.account_risk(url="http://account.invalid/registry", now=now_, own_unaccounted=own,
                                  fetch=lambda _: doc,
                                  own_pending=lambda: R.own_pending_reserve_context(sim.ex, now_))

        def usage(market):
            e = C.exposure(sim.ex.inventory(market), sim.ex._resting(market, at()))
            return D(str(e["total_exposure_usd"]))

        def snap(tag):
            holds = X.RESV.snapshot()
            rows = sim.ex._ledger["orders"]
            by = {m: ZERO for m in markets}
            for key, h in (holds.get("holds") or {}).items():
                by[rows[key]["market"]] += D(str(h["usd"]))
            use = {m: usage(m) for m in markets}
            worst = {m: sim.ex.market_worst_loss(m, at()) for m in markets}
            again = {m: ZERO for m in markets}                  # the same figure, from the order rows alone
            for r in rows.values():
                if carried_read is not None and r["market"] not in again:
                    continue                                    # an earlier campaign's row (carried ledger)
                done = D(r["filled_qty"])
                again[r["market"]] += D(r["filled_cost"]) if r.get("filled_cost") is not None else done * D(r["price"])
                if r["state"] in X.OPEN:
                    again[r["market"]] += (D(r["qty"]) - done) * D(r["price"])
            st = {"w": live["i"], "t": round(now() - 300 * live["i"], 2), "tag": tag, "usage": use, "again": again,
                  "held": by, "held_total": D(str(holds.get("usd", "0"))), "worst": worst,
                  "unsettled": [m for m in markets if use[m] > 0 and m not in settled()]}
            st["tied"] = sum((use[m] for m in st["unsettled"]), ZERO)
            for k, val in (("held", st["held_total"]), ("tied", st["tied"]),
                           ("worst", sum((worst[m] or ZERO for m in st["unsettled"]), ZERO))):
                out["peak"][k] = max(out["peak"].get(k, ZERO), val)
            return st

        def send(intent):
            r = submit(intent)
            oid, i = str(r.get("order_id")), live["i"]
            w = plan[i]
            maker_ = bool(intent["post_only"])
            o = {"w": i, "t": round(now() - 300 * i, 2), "market": intent["market"], "side": intent["side"],
                 "price": D(str(intent["price"])), "qty": D(str(intent["qty"])), "maker": maker_,
                 "reason": intent["reason"], "oid": oid}
            out["orders"].append(o)
            if not maker_:
                n = sum(1 for x in out["orders"] if x["w"] == i and not x["maker"]) - 1
                got = intent["qty"] if w["takes"] is None else (w["takes"] + [0] * n)[n]
                if D(str(got)) > 0:
                    v.fill(oid, D(str(got)))                     # scripted
            out["steps"].append(snap("sent"))
            return r

        def order(oid):
            """the venue's own record: identity, side and limit as that venue states them, and its
            commission (scripted: zero for a resting fill, the formula fee for a crossing one)"""
            r, o = read(oid), v.by_oid[oid]
            up = o["side"] == "UP"
            wire = str(D(str(o["price"])) if up else 1 - D(str(o["price"])))
            r.update(marketSlug=o["market"], price={"value": wire}, action="ORDER_ACTION_BUY",
                     intent="ORDER_INTENT_BUY_LONG" if up else "ORDER_INTENT_BUY_SHORT",
                     outcomeSide="OUTCOME_SIDE_YES" if up else "OUTCOME_SIDE_NO",
                     side="ORDER_SIDE_BUY" if up else "ORDER_SIDE_SELL")
            if D(r.get("cumQuantity", 0)) > 0:
                px = D(str(o["price"]))
                fee = ZERO if o["post_only"] else TO.worst_fee(px, px, D(r["cumQuantity"]), D(".11"), True)
                r.update(avgPx={"value": wire}, commissionNotionalTotalCollected={"value": str(fee)})
            return r

        def on_cancel(oid, market_slug=None):
            if (fault and fault[1] == "cancel_partial" and fault[0] == live["i"] and v.by_oid[oid]["post_only"]
                    and not live.get("raced")):
                live["raced"] = oid
                v.fill(oid, D(str(fault[2])))                    # scripted: lands while the cancel is in flight
                v.lag[oid] = 2
            return cancel(oid, market_slug)

        def depth(slug):
            _, row = record(now())
            return dict(depth0(slug), bid_shares=row[3], ask_shares=row[4], stream_age_s=row[5])

        def book(slug):
            i, row = record(now())
            w = plan[i]
            bid, ask = D(row[1]), D(row[2])
            for oid, o in list(v.by_oid.items()):
                if o["market"] != slug or not o["post_only"] or oid in v.full or oid in v.retired:
                    continue
                for side, cum in w["script"].get(row[0], ()):
                    cum = D(str(o["qty"])) if cum is None else D(str(cum))
                    if o["side"] == side and D(v.cum[oid]) < cum <= D(str(o["qty"])):
                        v.fill(oid, cum)                         # scripted
                side_ask = ask if o["side"] == "UP" else 1 - bid
                if w["touch"] and oid not in v.full and side_ask <= D(str(o["price"])):
                    v.fill(oid)                                  # scripted: the touch rule
            return path(now())

        v.submit, v.order, v.cancel, v.settlement = send, order, on_cancel, settlement
        if read_hook is not None:
            #: scripted (absent by default): what an exact-order read returns, after the venue double has
            #: built it -- read_hook(row, oid, window index of the order's market, seconds since T0)
            v.order = lambda oid: read_hook(order(oid), oid, markets.index(v.by_oid[oid]["market"]),
                                            round(now(), 2))
        if carried_read is not None:
            own_read = v.order
            v.order = lambda oid: (own_read(oid) if oid in v.by_oid
                                   else carried_read(oid, round(now(), 2)))
        #: the venue stops listing a settled market; the rows also carry the two decimal fields the
        #: runner's check of an earlier unsettled window reads
        v.positions = lambda: [dict(p, qtyBoughtDecimal=p["qtyBought"], qtySoldDecimal=p["qtySold"])
                               for p in positions() if p["marketSlug"] not in settled()]
        v.ws_book.snapshot = depth
        class Crash(BaseException):
            pass

        def new_executor():
            return X.Btc5mExecutor(v, sim.ledger, now_fn=at)

        def run_one(i, market, start, resumed=False):
            session = R.Session(
                market=market, executor=sim.ex, transport=v, root=str(tmp_path / "root"), book_fn=book,
                p_fn=lambda *_: {"ok": True, "p_up": "0.63"}, risk_fn=risk, halt_fn=F.TR.ok_halt,
                clock=sim.clock, sleep=sim.clock.sleep, max_windows=len(plan), settle_wait_s=0.0,
                bounds_fn=lambda _, s=start: {"start": s.isoformat(), "source": "VENUE",
                                             "end": (s + dt.timedelta(seconds=300)).isoformat()})
            ex = sim.ex
            step, trade = ex.step, session.trade
            rows = plan[i]["rows"]

            def one_step(**kw):
                t = now() - 300 * i
                if (fault and fault[0] == i and fault[1] in ("restart", "crash") and t >= fault[2]
                        and not live.get("faulted")):
                    if fault[1] == "restart":
                        live["faulted"] = True
                        out["restart"] = {"before": snap("before restart")}
                        new = new_executor()
                        wiring = {k: f for k, f in vars(ex).items() if callable(f)}
                        vars(ex).clear()
                        vars(ex).update(vars(new), **wiring)
                        out["restart"]["after"] = snap("after restart")
                    if fault[1] == "crash":
                        live["faulted"] = True
                        raise Crash()
                live["in_step"] = True
                try:
                    rep = step(**kw)
                finally:
                    live["in_step"] = False
                ww = dict(rep.get("winwin") or {})
                mine = [o for o in out["orders"] if "kind" not in o]
                for o in mine:
                    o["kind"] = "TAKER"
                for o, kind in zip([o for o in mine if o["maker"]], ww.get("placed_kinds") or ()):
                    o["kind"] = kind
                st = snap("step")
                if carried_read is not None:
                    #: what the step log says of commission evidence (carried-ledger runs only)
                    st["fee_evidence"] = ww.get("fee_evidence")
                st.update(simple=ww.get(SRM.KEY), why=ww.get("why"), kinds=list(ww.get("placed_kinds") or ()),
                          cancelled=len(ww.get("cancelled") or ()),
                          recovery=((rep.get("maker_hybrid") or {}).get("fallback") or {}).get("outcome"),
                          refused=[str(r.get("reason") if isinstance(r, dict) else r)
                                   for r in rep.get("refused") or ()],
                          resting=sorted((r["side"], str(r["price"]), str(D(r["qty"]) - D(r["filled_qty"])),
                                          bool(r.get("cancel_requested")))
                                         for r in ex._ledger["orders"].values()
                                         if r.get("state") in X.OPEN and r["market"] == market))
                out["steps"].append(st)
                return rep

            def traded():
                first = start.timestamp() + rows[0][0]
                if not resumed:
                    sim.clock.t = max(sim.clock.t, first)

                def advance(sess, *args, **kw):
                    nxt = next((r[0] for r in rows if r[0] > now() - 300 * i + 1e-5), 299.)
                    sim.clock.t = max(sim.clock.t + .25, start.timestamp() + nxt)

                with pytest.MonkeyPatch.context() as m2:
                    m2.setattr(R, "stale_recompute_wait", advance)
                    return trade()

            ex.step, session.trade = one_step, traded
            try:
                return session, session.run()
            finally:
                ex.step = step

        for i, (market, start) in enumerate(zip(markets, starts)):
            live.update(i=i)
            mp.setenv(X.MARKET_ENV, market)
            before = snap("window start")
            room = X.campaign_loss_verdict(X.campaign_loss_halt_doc(), sim.ex.settled_history(), start)
            pending = sorted(m for m in sim.ex.pending_settlement() if m != market)
            results = [D(str(x)) for x in sim.ex.day_settled_by_market(start).values()]
            try:
                session, report = run_one(i, market, start)
            except Crash:
                out["crash"] = {"before": snap("before crash"),
                                "venue_open": len(v.open_orders()), "claims": claims(tmp_path)}
                sim.ex = new_executor()                          # a new process: nothing remembered
                sim.ex._ev_waiver_fn = PROBE.evaluate
                v.cancel_owner_oracle = sim.ex.owns_venue_order_id
                out["crash"]["after"] = snap("after crash")
                session, report = run_one(i, market, start, resumed=True)
                out["crash"]["claims_after"] = claims(tmp_path)
            recon = R.reconcile_pending(sim.ex, v, clock=sim.clock)   # what the persistent loop does next
            freed = sim.ex.sync_reservation()
            after = snap("window end")
            blocked = {}
            for e in session.events:
                if e.get("kind") == "L5_BTC5M_BLOCKED":
                    key = str(e.get("reason"))
                    if e.get("first_refusal"):
                        key += ":" + str(e["first_refusal"])
                    blocked[key] = blocked.get(key, 0) + 1
            rows_ = [dict(r) for _, r in sorted(sim.ex._ledger["orders"].items(),
                                                key=lambda kv: str(kv[1].get("created_at")))
                     if r["market"] == market]
            out["windows"].append({
                "market": market, "report": report, "blocked": blocked, "rows": rows_,
                "start": before, "end": after, "pending_at_start": pending, "results_at_start": results,
                "room_at_start": (D(room["room_usd"]) if room.get("ok") else None, room.get("reason")),
                "reconcile": A._reconcile(sim.ex, market), "recon": recon, "freed": freed,
                "proofs": [(e.get("ok"), e.get("reason"), e.get("worst_loss_usd"), e.get("gross_usd"))
                           for e in session.events if e.get("kind") == "L5_BTC5M_FINISHED_WINDOW_PROOF"],
                "preflight": next((e.get("preflight") for e in session.events
                                   if e.get("kind") == "L5_BTC5M_START"), None),
                "halted": sim.ex.halted_reason, "open_at_close": len(sim.ex.live_orders()),
                "settled": market in settled(), "claims": claims(tmp_path)})
        end = T0 + dt.timedelta(seconds=300 * len(plan) - 1)
        final = X.campaign_loss_verdict(X.campaign_loss_halt_doc(), sim.ex.settled_history(), end)
        out["room_end"] = (D(final["room_usd"]) if final.get("ok") else None, final.get("reason"))
        out["settled"] = {m: D(str(x)) for m, x in sim.ex.day_settled_by_market(end).items()}
        out["venue_orders"], out["ledger_rows"] = len(v.by_oid), len(sim.ex._ledger["orders"])
        out["scaled"] = sim.ex.size_scaled()
        out["cap"] = sim.ex._ww_cap_usd()
    return out


def claims(tmp_path):
    """how many windows of the approval have been claimed (durable, whatever restarts)"""
    root = tmp_path / "auth_root"
    return sum(len(json.loads(p.read_text()).get("windows") or ())
               for p in (root.rglob("*.json") if root.exists() else ()))



# ------------------------------------------------------------------------------ what a run is held to

OPENING, RUNG, COMPLETION = "OPEN_2S", "LADDER_RUNG", "COMPLEMENT"
LATE_FROM_S, LAST_SEND_S = 210, 300 - R.CANCEL_LEAD_S
PROFILES = {"P0": P0, "P2_HYPOTHETICAL": P2, "P3_HYPOTHETICAL": P3_HYPOTHETICAL}
#: the stand-in account document's loss room for a hypothetical profile (the harness default refuses
#: it: see the refusal map)
RAISED = dict(conservative_headroom=D("20"))


@pytest.fixture
def envs(control):
    def of(name):
        if name == "P0":
            return dict(control, **ON), None
        return dict(packaged(control, PROFILES[name]), **ON), RAISED
    return of


def facts(out, stage):
    """One run as numbers, a row per market. SIMULATED / SCRIPTED: none is a trading result."""
    cap, wins = D(stage["exposure_usd"]), []
    for i, w in enumerate(out["windows"]):
        m = w["market"]
        steps = [s for s in out["steps"] if s["w"] == i]
        sent = [o for o in out["orders"] if o["w"] == i]
        rows = w["rows"]
        said = collections.Counter()
        for st in steps:
            said.update(st.get("refused") or ())
            said.update("PROPOSER:%s:%s" % kv for kv in ((st.get("simple") or {}).get("why") or {}).items())
            if str(st.get("recovery") or "").startswith(("NO_CROSS", "REFUSED")):
                said["RECOVERY:" + st["recovery"]] += 1
        said.update({"SESSION:" + k: n for k, n in w["blocked"].items()})
        need = [sum((D(q) * (D("0.99") - D(u)) for q, u in st["simple"].get("lots") or ()), ZERO)
                for st in steps if st.get("simple")]
        use = [st["usage"][m] for st in steps]
        fee = {k: sum((D(str(r.get("venue_fees") or 0)) for r in rows if (r.get("post_only") is not False) == mk),
                      ZERO) for k, mk in (("maker", True), ("taker", False))}
        rec = w["reconcile"]
        wins.append({
            "window": i + 1, "start_usage": w["start"]["usage"][m], "peak_usage": max(use, default=ZERO),
            "end_usage": w["end"]["usage"][m], "room_left_at_peak": cap - max(use, default=ZERO),
            "peak_held": max((st["held"][m] for st in steps), default=ZERO),
            "sent": len(sent), "filled": sum(1 for r in rows if D(r["filled_qty"]) > 0),
            "cancelled": sum(1 for r in rows if r["state"] == "CANCELLED"),
            "takers": sum(1 for o in sent if not o["maker"]),
            "opening": [(o["side"], o["price"], o["qty"]) for o in sent if o.get("kind") == OPENING][:2],
            "rungs_sent": sum(1 for o in sent if o.get("kind") == RUNG),
            "rungs_filled": sum(1 for o in sent if o.get("kind") == RUNG
                                and D(next(r for r in rows if r["venue_order_id"] == o["oid"])["filled_qty"]) > 0),
            "refusals": dict(sorted(said.items())), "completion_room_peak": max(need, default=ZERO),
            "min_qty_sent": min((o["qty"] for o in sent), default=None),
            "fees": fee, "payoff_up": D(rec["payoff_if_up_usd"]), "payoff_down": D(rec["payoff_if_down_usd"]),
            "worst_loss_peak": max((st["worst"][m] or ZERO for st in steps), default=ZERO),
            "settled": w["settled"], "result_scripted_settlement": out["settled"].get(m),
            "campaign_room_at_start": w["room_at_start"][0], "windows_claimed": w["claims"],
            "last_send_s": max((o["t"] for o in sent), default=None),
            "series": [(st["t"], st["usage"][m], st["held_total"], st["tied"]) for st in steps
                       if st["tag"] == "step"]})
    return {"stage": stage, "windows": wins, "peak": out["peak"], "room_end": out["room_end"][0],
            "exposure_cap": cap, "orders": len(out["orders"]),
            "restart": {k: {kk: (x["tied"], x["held_total"]) for kk, x in out[k].items() if isinstance(x, dict)}
                        for k in ("restart", "crash") if k in out}}


def held_to(out, stage, request, note=""):
    """THE INVARIANTS OF EVERY RUN, then its numbers (written out for the report when asked)."""
    cap, markets = D(stage["exposure_usd"]), out["markets"]
    assert out["scaled"] and D(str(out["cap"])) == cap
    for st in out["steps"]:
        for m in markets:
            #: NO DOUBLE COUNTING: filled cost plus what is still working, each once, from the rows
            assert st["usage"][m] == st["again"][m], st
            #: A MARKET'S USE, AND WHAT IS RESERVED FOR IT, NEVER PASS THE PER-MARKET FIGURE
            assert st["usage"][m] <= cap and st["held"][m] <= cap, st
        #: A FRESH ALLOWANCE: nothing of a market is used or held before its own window
        for m in markets[st["w"] + 1:]:
            assert st["usage"][m] == 0 and st["held"][m] == 0, st
        #: EVERYTHING UNSETTLED TOGETHER never passes the per-window figure either
        assert st["held_total"] <= cap and st["tied"] <= cap, st
    for o in out["orders"]:
        #: THE CUTOFFS: after 210 s only a completion, after the cancel lead nothing
        assert o["t"] < LAST_SEND_S, o
        assert o["t"] < LATE_FROM_S or o.get("kind") == COMPLETION, o
        assert o["market"] == markets[o["w"]]
    #: ONE VENUE ORDER PER ROW, and the venue's position equals ours in every market
    assert out["venue_orders"] == out["ledger_rows"] == len(out["orders"])
    for w in out["windows"]:
        assert w["reconcile"]["qty_match"] is True and w["open_at_close"] == 0 and w["halted"] is None
        assert w["start"]["usage"][w["market"]] == 0
        #: THE CARRIED LOSS: the room a window starts with is the limit less every SETTLED loss so
        #: far (a gain adds no room; an unsettled market is not a result)
        lost = -sum((x for x in w["results_at_start"] if x < 0), ZERO)
        assert w["room_at_start"][0] == D(stage["campaign_loss_usd"]) - lost, w["room_at_start"]
    f = facts(out, stage)
    if DUMP:
        os.makedirs(DUMP, exist_ok=True)
        with open(os.path.join(DUMP, request.node.name.replace("/", "_") + note + ".json"), "w") as fh:
            json.dump(f, fh, default=str, indent=1)
    return f


RECORDED = ("0110", "0115", "0105")                  # three recorded step-quote paths (times and quotes only)


def recorded(**first):
    return [window(E.QUOTES[k], **(first if i == 0 else {})) for i, k in enumerate(RECORDED)]


#: one leg fills (scripted), then the market leaves: the other side's ask puts the pair above the
#: recovery pair cap, nothing else fills, and the venue settles against the held side
STRAND = dict(rows=[(5, ".80", ".82"), (10, ".80", ".82"), (20, ".62", ".64"), (45, ".60", ".62"),
                    (80, ".60", ".62"), (130, ".58", ".60"), (200, ".58", ".60"), (240, ".58", ".60")],
              touch=False, script={10: [("UP", None)]}, settle="DOWN")
#: one leg fills (scripted) and the other side stays offered at a pair of 0.99
ONE_LEG = dict(rows=[(t, ".50", ".51") for t in (5, 10, 20, 35, 45, 60, 90, 130, 180, 220, 250)],
               touch=False, script={10: [("UP", None)]})
NEAR_49 = [(t, ".50", ".51") for t in (5, 15, 40, 80, 125, 180, 215, 250)]       # legs 0.49 / 0.48
NEAR_80 = [(t, ".81", ".82") for t in (5, 15, 40, 80, 125, 180, 215, 250)]       # legs 0.80 / 0.17


def three(first):
    return [window(**first)] + [window(E.QUOTES[k]) for k in RECORDED[1:]]


# ------------------------------------------------------------------------------ (a) settled in turn

@pytest.mark.parametrize("name", list(PROFILES))
def test_three_settled_windows_each_start_from_zero(tmp_path, envs, request, name):
    env, rooms = envs(name)
    stage = PROFILES[name]
    out = campaign(tmp_path, env, recorded(), rooms=rooms)
    f = held_to(out, stage, request)
    qty = D(stage["contracts"])
    for w in f["windows"][:2]:
        #: the same full opening in every market that opens, whatever the market before it used
        assert [q for _, _, q in w["opening"]] == [qty, qty] and w["settled"]
    #: UNUSED ROOM IS NOT CARRIED: the first market left room, and the second was still held to the
    #: one per-market figure (a rung was cut or refused for it)
    one, two = f["windows"][:2]
    assert one["room_left_at_peak"] > 0 and two["peak_usage"] <= f["exposure_cap"]
    assert two["rungs_sent"] >= 1 and two["rungs_filled"] >= 1          # accumulation is exercised
    #: nothing is held once a market has settled
    assert [w["end"]["held_total"] for w in out["windows"]] == [ZERO] * 3
    if name == "P0":
        #: RE-PINNED (strict one-tick rule): was [2, 10, 2]. Market 1 sends its DOWN leg once more, as
        #: a completion; market 2 no longer re-quotes the pair and sends two fewer
        assert [w["sent"] for w in f["windows"]] == [3, 8, 2]
        assert any(k.startswith("PROPOSER:R3:LIMIT:EXPOSURE_CAP") for k in two["refusals"])
        #: RE-PINNED (strict one-tick rule): was 0.9744 and 0.06 (the rung prices are a tick under the bid)
        assert f["peak"]["held"] == D("0.9887") and two["min_qty_sent"] == D("0.07")
    else:
        #: the second market's SCRIPTED loss leaves less campaign room than one more opening needs
        assert f["windows"][2]["sent"] == 0 and f["windows"][2]["windows_claimed"] == 2


# ------------------------------------------------------------------------------ (b) an earlier window unsettled

@pytest.mark.parametrize("name", ["P0", "P2_HYPOTHETICAL"])
def test_an_unsettled_earlier_window_makes_the_next_one_sit_out(tmp_path, envs, request, name):
    """THE DEFAULT (the last package states no overlap): the venue publishes market 1's settlement
    only when market 2 has closed. Market 2 sends nothing; market 1 is never counted as settled
    meanwhile; market 3 opens."""
    env, rooms = envs(name)
    out = campaign(tmp_path, env, recorded(publish=1), rooms=rooms)
    f = held_to(out, PROFILES[name], request)
    one, two, three_ = out["windows"]
    assert not one["settled"] and two["pending_at_start"] == [out["markets"][0]]
    assert f["windows"][1]["sent"] == 0 and f["windows"][1]["windows_claimed"] == 1
    assert set(two["blocked"]) == {"CAMPAIGN_PREVIOUS_WINDOW_NOT_SETTLED", "CAMPAIGN_WINDOW_SAT_OUT"}
    #: the unsettled market is still held at its gross cost all through market 2, and is no result
    assert all(st["held"][out["markets"][0]] == one["end"]["held"][out["markets"][0]] > 0
               for st in out["steps"] if st["w"] == 1)
    assert two["room_at_start"][0] == D(PROFILES[name]["campaign_loss_usd"])
    assert f["windows"][2]["sent"] >= 2 and three_["pending_at_start"] == []


def test_a_window_that_never_settles_stops_every_later_one(tmp_path, envs, request):
    env, _ = envs("P0")
    out = campaign(tmp_path, env, recorded(publish=None))
    f = held_to(out, P0, request)
    #: RE-PINNED (strict one-tick rule): was [2, 0, 0]; market 1 sends its DOWN leg once more, as a completion
    assert [w["sent"] for w in f["windows"]] == [3, 0, 0] and out["markets"][0] not in out["settled"]
    assert out["windows"][2]["end"]["held_total"] == out["windows"][0]["end"]["held_total"] > 0
    assert f["room_end"] == D("0.50")                      # nothing settled, so nothing counted


@pytest.mark.parametrize("name", ["P0", "P2_HYPOTHETICAL"])
def test_the_overlap_setting_trades_beside_one_unsettled_window_inside_one_figure(tmp_path, envs, request, name):
    """NOT IN THE LAST PACKAGE: L5_BTC5M_CAMPAIGN_OVERLAP = ONE_VERIFIED_UNSETTLED_WINDOW. With it
    market 2 trades while market 1 is unsettled (after the venue's own records prove market 1
    finished), and BOTH count against the ONE exposure figure."""
    env, rooms = envs(name)
    out = campaign(tmp_path, env, recorded(publish=1), rooms=rooms, extra=OVERLAP)
    f = held_to(out, PROFILES[name], request)
    cap, (m1, m2, _) = f["exposure_cap"], out["markets"]
    both = [st for st in out["steps"] if st["w"] == 1 and st["held"][m1] > 0 and st["held"][m2] > 0]
    assert both and f["windows"][1]["sent"] >= 2
    assert all(st["held_total"] == st["held"][m1] + st["held"][m2] <= cap for st in both)
    assert all(st["unsettled"] == [m1, m2] for st in both if st["tag"] == "sent")
    assert out["windows"][1]["proofs"][0][0] is True
    #: what the second market may add is what the first left: its rungs are refused or cut.
    #: RE-PINNED, A NAME AND NOT A NUMBER (strict one-tick rule): the refusal was
    #: ENVELOPE:AGGREGATE_EXPOSURE (P0) / ACCOUNT_EXPOSURE_CAP (P2). No pair is re-quoted now, and
    #: the refusal recorded is the shared reservation's, the one figure that holds both markets
    assert "SHARED_RESERVATION:RESERVATION_WOULD_EXCEED_CAP" in f["windows"][1]["refusals"]


def test_the_account_cap_counts_both_unsettled_windows(tmp_path, envs, request):
    """The harness arms every run with an account exposure cap of 10. With the cap at 7.50 instead (the
    figure the sizing audit names), two unsettled five-contract windows do not both fit: market 2's
    opening is refused by the account cap and nothing of it is sent."""
    env, rooms = envs("P2_HYPOTHETICAL")
    out = campaign(tmp_path, env, recorded(publish=1), rooms=rooms, extra=dict(OVERLAP, **{X.ACCOUNT_CAP_ENV: "7.50"}))
    #: the per-market figure the executor works to is then 7.50 itself, not the stage's 10
    f = held_to(out, dict(P2, exposure_usd="7.50"), request)
    assert f["peak"]["held"] <= D("7.50") and f["windows"][1]["sent"] == 0, f["windows"][1]
    assert any("ACCOUNT" in k for k in f["windows"][1]["refusals"]), f["windows"][1]["refusals"]


# ------------------------------------------------------------------------------ (c) a fill during a cancel

@pytest.mark.parametrize("name", ["P0", "P2_HYPOTHETICAL"])
def test_a_partial_fill_landing_while_its_cancel_is_in_flight_counts_once(tmp_path, envs, request, name):
    env, rooms = envs(name)
    stage = PROFILES[name]
    part = D(stage["contracts"]) * D("0.4")
    out = campaign(tmp_path, env, recorded(), rooms=rooms, fault=(1, "cancel_partial", part))
    f = held_to(out, stage, request)
    m = out["markets"][1]
    rows = out["windows"][1]["rows"]
    raced = next(r for r in rows if D(r["filled_qty"]) == part and r["state"] == "CANCELLED")
    px, qty = D(raced["price"]), D(raced["qty"])
    #: while the cancel is unconfirmed the unfilled rest still counts, once, beside the fill
    flying = [st for st in out["steps"] if st["w"] == 1 and any(r[3] for r in st.get("resting") or ())]
    #: RE-PINNED (strict one-tick rule): `+ qty * 0.46` is new. One leg is withdrawn alone; its
    #: sibling (0.46 a contract) had filled in full and is counted beside it, once
    assert flying and flying[0]["usage"][m] == part * px + (qty - part) * px + qty * D("0.46")
    assert flying[0]["resting"] == [(raced["side"], str(px), str(qty - part), True)]
    #: afterwards only the fills count, once each, beside the next order's own cost
    after = next(st for st in out["steps"] if st["w"] == 1 and st["tag"] == "sent" and st["t"] > flying[0]["t"])
    done = next(o for o in out["orders"] if o["w"] == 1 and o["t"] == after["t"])
    #: RE-SHAPED (strict one-tick rule): before it, the raced order was the lone leg and the next
    #: order completed `part` on the other side. Now the sibling has filled in full, so what is
    #: unmatched is `qty - part` on the sibling's side and the next order is never larger than that
    assert after["usage"][m] == part * px + qty * D("0.46") + done["qty"] * done["price"]
    assert 0 < done["qty"] <= qty - part
    assert D(out["windows"][1]["reconcile"]["rows_qty"][raced["side"]]) >= part
    assert f["windows"][1]["cancelled"] >= 2


# ------------------------------------------------------------------------------ (d) a restart mid-window

@pytest.mark.parametrize("how", ["restart", "crash"])
@pytest.mark.parametrize("name", ["P0", "P2_HYPOTHETICAL"])
def test_a_restart_mid_window_keeps_the_same_usage_and_sends_nothing_twice(tmp_path, envs, request, name, how):
    """`restart`: a new executor object on the same durable ledger. `crash`: the process dies with an
    order resting; a new executor AND a new Session take the same market up again."""
    env, rooms = envs(name)
    stage = PROFILES[name]
    plain = campaign(tmp_path / "plain", env, recorded(), rooms=rooms)
    out = campaign(tmp_path / "faulted", env, recorded(), rooms=rooms, fault=(1, how, 150))
    f = held_to(out, stage, request)
    got = out[how]
    for k in ("usage", "held", "worst", "tied", "held_total"):
        assert got["before"][k] == got["after"][k], k
    assert got["before"]["usage"][out["markets"][1]] > 0
    if how == "crash":
        #: NO SECOND ALLOWANCE: the market's one claim on the approval is not made again
        assert got["venue_open"] >= 1 and got["claims"] == got["claims_after"] == 2
    sent = [[(o["w"], o["t"], o["side"], o["price"], o["qty"], o["maker"]) for o in x["orders"]]
            for x in (plain, out)]
    assert sent[0] == sent[1]                              # NO DUPLICATE, nothing missing
    assert [w["claims"] for w in out["windows"]] == [w["claims"] for w in plain["windows"]]
    assert out["settled"] == plain["settled"] and out["peak"] == plain["peak"]
    #: RE-PINNED (strict one-tick rule): was 10 in both profiles (no pair re-quote any more)
    assert f["windows"][1]["sent"] == {"P0": 8, "P2_HYPOTHETICAL": 9}[name]


# ------------------------------------------------------------------------------ (e) the carried loss stop

@pytest.mark.parametrize("name", ["P0", "P2_HYPOTHETICAL"])
def test_a_campaign_loss_taken_in_window_one_stops_windows_two_and_three(tmp_path, envs, request, name):
    """Market 1: one leg fills near 0.80, the market leaves, and the SCRIPTED settlement goes against
    it. What is left of the campaign loss limit cannot carry another opening's worst case, so
    markets 2 and 3 send nothing and claim no window -- also after a restart before market 3."""
    env, rooms = envs(name)
    stage = PROFILES[name]
    out = campaign(tmp_path, env, three(STRAND), rooms=rooms, fault=(2, "restart", 0))
    f = held_to(out, stage, request)
    one = f["windows"][0]
    loss = D(stage["contracts"]) * D("0.79")
    assert one["result_scripted_settlement"] == -loss and one["worst_loss_peak"] >= loss
    left = D(stage["campaign_loss_usd"]) - loss
    for w in f["windows"][1:]:
        assert w["sent"] == 0 and w["windows_claimed"] == 1 and w["campaign_room_at_start"] == left
        assert "OPEN_PAIR_OR_SKIP:SET_PRECHECK:CAMPAIGN_LOSS_HALT:WORST_CASE_EXCEEDS_ROOM" in w["refusals"]
    assert out["restart"]["before"]["usage"] == out["restart"]["after"]["usage"]
    assert f["room_end"] == left and 0 < left < D(stage["contracts"]) * D("0.40")


# ------------------------------------------------------------------------------ (f) one leg only

@pytest.mark.parametrize("name", ["P0", "P2_HYPOTHETICAL"])
def test_a_one_leg_opening_and_what_the_unchanged_recovery_allowance_does(tmp_path, envs, request, name):
    """One leg fills at 0.49 and the other side stays offered at 0.50 (a pair of 0.99). The recovery
    allowance is the last package's in every profile: 0.04 in all, 0.08 a contract."""
    env, rooms = envs(name)
    stage = PROFILES[name]
    qty = D(stage["contracts"])
    out = campaign(tmp_path, env, three(ONE_LEG), rooms=rooms)
    f = held_to(out, stage, request)
    one = f["windows"][0]
    take = next(o for o in out["orders"] if not o["maker"])
    row = next(r for r in out["windows"][0]["rows"] if r.get("post_only") is False)
    fee = D(str(row["venue_fees"]))
    assert one["worst_loss_peak"] == qty * D("0.49") and one["takers"] == 1 and take["reason"] == "TAKER_OPEN_COMPLETE"
    #: what the crossing costs against a one-dollar pair, fee included, stays inside the allowance
    assert take["qty"] * (D("0.49") + take["price"] - 1) + fee <= D(stage["taker_allowance_usd"])
    assert one["fees"] == {"maker": ZERO, "taker": fee}
    if name == "P0":
        #: the whole gap is closed; 0.5 x 0.11 x 0.25 = 0.01375 is booked as the venue states it
        assert (take["qty"], take["price"], fee) == (qty, D("0.50"), D("0.01"))
        assert one["payoff_up"] == one["payoff_down"] == D("-0.0050")
        #: RE-PINNED (fee-inclusive stop): was +0.0050, the redemption less the fill cost WITHOUT the
        #: 0.01 crossing fee. The figure the campaign loss room is taken from now carries the fee,
        #: in this profile too (no payoff sizing switch, as the last package)
        assert one["result_scripted_settlement"] == D("-0.0050")
    else:
        #: 0.04 buys 2.28 of the 5; the other 2.72 stay one-sided behind a resting bid
        assert (take["qty"], fee) == (D("2.28"), D("0.06"))
        assert one["payoff_down"] == D("-1.3700") and one["payoff_up"] == D("1.3500")
        rest = [o for o in out["orders"] if o["w"] == 0 and o.get("kind") == COMPLETION]
        assert [(o["side"], o["qty"]) for o in rest] == [("DOWN", qty - take["qty"])]


# ------------------------------------------------------------------------------ the cutoffs

def test_nothing_new_after_the_cutoffs(tmp_path, envs, request):
    """Market 1 is first quoted at 215 s: no opening. Market 2 is left one-sided and quoted to 296 s:
    the completion bid is kept, no rung is added after 210 s, and no step runs inside the cancel
    lead before the close."""
    env, _ = envs("P0")
    late = [(t, ".50", ".51") for t in (215, 230, 250, 272, 296)]
    held = [(5, ".50", ".51"), (10, ".50", ".51"), (20, ".30", ".32"), (100, ".30", ".32"), (150, ".44", ".46"),
            (230, ".30", ".32"), (250, ".30", ".32"), (272, ".52", ".53"), (296, ".52", ".53")]
    out = campaign(tmp_path, env, [window(late), window(held, touch=False, script={10: [("UP", None)]}),
                                   window(E.QUOTES["0105"])])
    f = held_to(out, P0, request)
    one, two = f["windows"][:2]
    assert one["sent"] == 0 and set(one["refusals"]) == {"PROPOSER:R1:COMPLETION_ONLY_PHASE"}
    assert two["refusals"].get("PROPOSER:R3:COMPLETION_ONLY_PHASE", 0) >= 1 and two["last_send_s"] < LATE_FROM_S
    assert max(st["t"] for st in out["steps"] if st["w"] in (0, 1)) < LAST_SEND_S


# ------------------------------------------------------------------------------ P1: where it is refused

def refusals_of(out):
    said = collections.Counter()
    for st in out["steps"]:
        said.update(st.get("refused") or ())
        said.update("PROPOSER:%s:%s" % kv for kv in ((st.get("simple") or {}).get("why") or {}).items())
    return said


@pytest.mark.parametrize("asked", [P1, P3_ASKED], ids=["P1", "P3_AS_ASKED"])
def test_the_requested_size_with_unchanged_stops_is_not_a_limits_table(control, asked):
    """GATE 1, the package tool, and GATE 2, the table parse."""
    with pytest.raises(SystemExit) as stop:
        packaged(control, asked)
    assert "below campaign loss" in str(stop.value) and "exposure" in str(stop.value)
    assert S.parse(json.dumps(asked)) is None
    #: the two rules it breaks, and by how much
    short = {"5": (D("3.50"), D("6.50")), "2": (D("1.10"), D("0.50"))}[asked["contracts"]]
    assert D(asked["unmatched_usd"]) - D(asked["window_loss_usd"]) == short[0]
    assert D(asked["campaign_loss_usd"]) + D(asked["exposure_usd"]) - D(asked["daily_loss_usd"]) == short[1]
    #: either one mended alone still does not parse
    assert S.parse(json.dumps(dict(asked, window_loss_usd=asked["unmatched_usd"]))) is None
    assert S.parse(json.dumps(dict(asked, daily_loss_usd="14.50"))) is None


def test_the_requested_table_written_in_by_hand_cannot_be_armed(tmp_path, control):
    """GATE 3, arming: an unreadable table leaves every code ceiling at its constant, and the $10
    documents are above them. No Session starts; nothing is sent."""
    with pytest.raises(AssertionError) as stop:
        campaign(tmp_path, dict(forced(control, P1), **ON), [window(NEAR_49)])
    assert "ENVELOPE:ENVELOPE_EXCEEDS_CODE_CEILING" in str(stop.value)


@pytest.mark.parametrize("rows", [NEAR_49, NEAR_80], ids=["legs_49_48", "legs_80_17"])
def test_five_contracts_inside_the_unchanged_stops_is_refused_by_the_proposer(tmp_path, control, rows):
    """GATE 4, the proposer. The largest table the UNCHANGED stops allow for five contracts is exposure
    3.50 (daily 4 less campaign 0.50) and unmatched 0.50 (the window loss). A five-contract pair
    costs about 4.85: no opening is proposed."""
    table_ = table("5", "3.50", "0.50", "0.50", "0.50", "4", "0.50")
    out = campaign(tmp_path, dict(packaged(control, table_), **ON), [window(rows)])
    assert not out["orders"] and out["windows"][0]["claims"] == 0
    assert set(refusals_of(out)) == {"PROPOSER:R1:LIMIT:EXPOSURE_CAP", "PROPOSER:R1:COMPLETION_ONLY_PHASE"}


#: (quote path, the one-sided worst case of five contracts, the smallest campaign room that admits it)
ROOM_NEEDED = [(NEAR_49, "2.45", "2.59"), (NEAR_80, "4.00", "4.14")]
PRE = "OPEN_PAIR_OR_SKIP:SET_PRECHECK:"


@pytest.mark.parametrize("rows,worst,need", ROOM_NEEDED, ids=["legs_49_48", "legs_80_17"])
def test_the_unchanged_campaign_stop_refuses_five_contracts_before_sending(tmp_path, control, rows, worst, need):
    """GATE 5, the pre-send campaign room, isolated: every other limit as the HYPOTHETICAL table and
    the campaign loss room REPORTED as a chosen figure. The unchanged 0.50, and anything under the
    worst one-sided leg, is refused by name; from there to one cent under the leg plus the 0.14
    recovery fee reserve it is refused under the reserve's name; at exactly that it opens."""
    env = dict(packaged(control, P2), **ON)
    for room, reason in (("0.50", "CAMPAIGN_LOSS_HALT:WORST_CASE_EXCEEDS_ROOM"),
                         (str(D(worst) - D("0.01")), "CAMPAIGN_LOSS_HALT:WORST_CASE_EXCEEDS_ROOM"),
                         (worst, "OPEN_RECOVERY_RESERVATION_ROOM"),
                         (str(D(need) - D("0.01")), "OPEN_RECOVERY_RESERVATION_ROOM")):
        out = campaign(tmp_path / room, env, [window(rows)], rooms=RAISED, room_usd=room)
        assert not out["orders"] and PRE + reason in refusals_of(out), (room, refusals_of(out))
    out = campaign(tmp_path / need, env, [window(rows)], rooms=RAISED, room_usd=need)
    assert [o["qty"] for o in out["orders"][:2]] == [D("5.00")] * 2
    assert D(need) - D(worst) == D("0.14")


def test_the_account_loss_room_refuses_five_contracts_too(tmp_path, control):
    """GATE 6, the account-wide loss room (the reservation's): with the stand-in account document
    left at the harness default the HYPOTHETICAL table is still refused before sending."""
    out = campaign(tmp_path, dict(packaged(control, P2), **ON), [window(NEAR_49)])
    assert not out["orders"]
    assert PRE + "BTC5M_ROOM_WORST_LOSS" in refusals_of(out)


def test_the_hypothetical_table_is_the_smallest_the_validation_accepts():
    """P2 IS NOT PROPOSED AND NOT AUTHORIZED. Each forced value one cent lower does not parse, or
    (campaign) parses and is refused at GATE 5 above."""
    assert S.parse(json.dumps(P2)) is not None
    for key in ("window_loss_usd", "side_usd", "daily_loss_usd"):
        assert S.parse(json.dumps(dict(P2, **{key: str(D(P2[key]) - D("0.01"))}))) is None, key
    assert S.parse(json.dumps(dict(P2, campaign_loss_usd="3.99"))) is None
    assert S.parse(json.dumps(P3_HYPOTHETICAL)) is not None


# ------------------------------------------------------------------------------ the crossing fee and the stops

@pytest.mark.parametrize("payoff_sizing", [None, "ON"], ids=["as_last_package", "payoff_sizing_on"])
def test_which_settled_figure_carries_the_crossing_fee(tmp_path, control, payoff_sizing):
    """OBSERVED, NOT ENDORSED. One leg fills at 0.49 and the recovery crosses the other at 0.53: the
    pair costs 1.02 on half a contract (0.01 over a dollar) and the venue states a 0.01 commission on
    the crossing order, in the field and shape the real client returns
    (`commissionNotionalTotalCollected {"value": ...}`). The commission reaches the order row either
    way. The figure the campaign loss room, the consecutive-loss stop and the lane's daily figure
    are taken from is NET OF THE FEE with or without L5_BTC5M_STRADDLE_PAYOFF_SIZING (the last
    package has no such key): the fee-inclusive loss figures. When this file was written that
    figure was redemption less fill cost WITHOUT the fee unless the switch was ON. The switch
    still decides whether the fee is in the COST (`fees_in_cost`)."""
    rows = [(5, ".50", ".51"), (10, ".50", ".51")] + [(t, ".47", ".48") for t in (20, 35, 45, 60, 90, 130, 180)]
    env = dict(control, **ON)
    if payoff_sizing:
        env[X.STRADDLE_PAYOFF_SIZING_ENV] = payoff_sizing
    out = campaign(tmp_path, env, [window(rows, touch=False, script={10: [("UP", None)]}),
                                   window([(t, ".50", ".51") for t in (215, 250)])])
    one, two = out["windows"]
    take = next(r for r in one["rows"] if r.get("post_only") is False)
    assert (D(take["filled_qty"]), D(take["filled_cost"]), D(take["venue_fees"])) == (D("0.50"), D("0.265"), D("0.01"))
    assert one["room_at_start"][0] == D("0.50") and one["settled"]
    report = one["report"]
    assert D(report["settled_net_usd"]) == D("-0.0200")              # the Session report: net of the fee
    assert report["settlement"]["fees_in_cost"] is bool(payoff_sizing)
    ledger = out["settled"][out["markets"][0]]
    #: RE-PINNED (fee-inclusive stop): without the switch this was -0.0100 and 0.4900 (the 0.01
    #: commission never reached the room). Both ways it is now the 0.01 pair loss and the fee
    assert ledger == D("-0.0200") and two["room_at_start"][0] == D("0.4800")
    assert out["room_end"][0] == two["room_at_start"][0]
