"""SIMULATED decision-parity driver for REFERENCE_0973.md (part 2). Copied to tests/ of a git-archived tree and run
under pytest with PARITY_CFG (JSON of non-secret L5_BTC5M_* strategy keys) and PARITY_OUT. Mechanism only."""
import json, math, os, re
from decimal import Decimal as D
from tests import test_l5_btc5m_winwin_live_fix2 as F

CFG = json.load(open(os.environ["PARITY_CFG"]))
ONLY = [s for s in (os.environ.get("PARITY_ONLY") or "").split(",") if s]


def _q(mid):
    mid = min(D("0.97"), max(D("0.03"), D(str(round(mid, 2)))))
    return {"bid": mid - D("0.01"), "ask": mid + D("0.01"), "age_s": 0.1}


PATHS = {
    "oscillating": F.oscillating,
    "one_way": F.one_way,
    "flat50": lambda t: _q(0.50 + 0.03 * math.sin(t / 9.0)),
    "low_osc": lambda t: _q(0.27 + 0.08 * math.sin(t / 20.0)),
    "high_osc": lambda t: _q(0.78 + 0.07 * math.sin(t / 17.0)),
    "up_trend": lambda t: _q(0.45 + 0.0015 * t + 0.04 * math.sin(t / 11.0)),
    "reversal": lambda t: _q(0.60 - 0.20 * math.sin(t / 60.0) * (1 if t < 190 else -1)),
    "fast_osc": lambda t: _q(0.52 + 0.12 * math.sin(t / 6.0)),
    "drop_recover": lambda t: _q(0.55 - (0.25 if 40 < t < 120 else 0.0) + 0.03 * math.sin(t / 7.0)),
}


def _inject(mp, sim, mode):
    """Fault injection (a6ab5825 only). PRESEND_OPEN: 2nd pre-send check stale. PRESEND_LATE: the first pre-send
    check after the first fill is stale. VENUE_DROP2: the venue drops the 2nd opening leg after accepting it.
    REFUSE2: the 2nd opening leg is refused before it is sent (as a reservation refusal would)."""
    if not mode:
        return
    from src import l5_btc5m_execution as X
    if mode in ("PRESEND_OPEN", "PRESEND_LATE"):
        real = X.presend_book_fault
        st = {"n": 0, "done": False}

        def fake(side, price, book, fresh, tol=None):
            st["n"] += 1
            hit = (mode == "PRESEND_OPEN" and st["n"] == 2) or (
                mode == "PRESEND_LATE" and not st["done"] and any(D(c) > 0 for c in sim.venue.cum.values()))
            if hit:
                st["done"] = True
                return {"why": "PRESEND_TOUCH_MOVED", "test": True}
            return real(side, price, book, fresh) if tol is None else real(side, price, book, fresh, tol=tol)
        mp.setattr(X, "presend_book_fault", fake)
    elif mode == "VENUE_DROP2":
        orig = sim.venue.submit
        n = {"k": 0}

        def submit(intent):
            ack = orig(intent)
            n["k"] += 1
            if n["k"] == 2:
                sim.venue.retired.add(ack["order_id"])
            return ack
        sim.venue.submit = submit
    elif mode == "REFUSE2":
        real = X.Btc5mExecutor._place
        n = {"k": 0}

        def place(self, market, op, now, report, **kw):
            n["k"] += 1
            if n["k"] == 2:
                report["refused"].append({"order": dict(op), "reason": "TEST_SECOND_LEG_REFUSED"})
                return None
            return real(self, market, op, now, report, **kw)
        mp.setattr(X.Btc5mExecutor, "_place", place)


def run_all(tmp_path, monkeypatch):
    out = {}
    for name, path in PATHS.items():
        if ONLY and name not in ONLY:
            continue
        with monkeypatch.context() as mp:
            for k in list(os.environ):
                if k.startswith("L5_BTC5M_") and k in CFG.get("__clear__", []):
                    mp.delenv(k, raising=False)
            env = {k: v for k, v in CFG.items() if k != "__clear__"}
            try:
                sim = F.Sim(tmp_path / name, mp, path, extra_env=env)
                lag = float(os.environ.get('PARITY_WS_LAG') or 0)
                if lag:
                    sim.venue.ws_book = F.TR.MirrorAuthBook(lambda _s=sim, _p=path: _p(_s.clock() - F.T0.timestamp() + lag))
                ev = []
                v = sim.venue
                rs, rc = v.submit, v.cancel

                def submit(intent, _rs=rs, _sim=sim, _ev=ev):
                    _ev.append(["SEND", round(_sim.clock() - F.T0.timestamp(), 1), intent.get("side"),
                                str(intent.get("price")), str(intent.get("qty")), bool(intent.get("post_only")),
                                str(intent.get("reason")), str(intent.get("tif") or intent.get("time_in_force") or "")])
                    return _rs(intent)

                def cancel(order_id, market_slug=None, _rc=rc, _sim=sim, _ev=ev, _v=v):
                    it = _v.by_oid.get(order_id, {})
                    _ev.append(["CANCEL", round(_sim.clock() - F.T0.timestamp(), 1), it.get("side"),
                                str(it.get("price")), str(it.get("qty"))])
                    return _rc(order_id, market_slug)
                v.submit, v.cancel = submit, cancel
                fl = []
                rf = v.fill

                def fill(oid, qty=None, _rf=rf, _sim=sim, _fl=fl, _v=v):
                    if oid not in _v.full:
                        it = _v.by_oid.get(oid, {})
                        _fl.append([round(_sim.clock() - F.T0.timestamp(), 1), it.get("side"), str(it.get("price")),
                                    str(qty if qty is not None else it.get("qty"))])
                    return _rf(oid, qty)
                v.fill = fill
                _inject(mp, sim, os.environ.get("PARITY_FAULT") or "")
                sim.session.run()
                fills = sorted([it.get("side"), str(it.get("price")), str(v.cum.get(o))]
                               for o, it in v.by_oid.items() if D(v.cum.get(o, "0")) > 0)
                whys = {}
                for s in sim.steps():
                    w = str(s.get("why"))
                    whys[w] = whys.get(w, 0) + 1
                ref_ = {}
                for s_ in sim.steps():
                    for r_ in (s_.get("refused") or []):
                        w_ = str((r_ or {}).get("why") if isinstance(r_, dict) else r_)[:60]
                        ref_[w_] = ref_.get(w_, 0) + 1
                rr_ = {}
                for s_ in sim.steps():
                    for r_ in (s_.get("refused") or []):
                        if isinstance(r_, dict):
                            k_ = "%s|%s" % (r_.get("reason"), ((r_.get("detail") or {}) if isinstance(r_.get("detail"), dict) else {}).get("why"))
                            rr_.setdefault(k_, []).append(s_.get("t_in_window_s"))
                bk_ = {}
                for e_ in ev:
                    q_ = path(e_[1])
                    bk_[str(e_[1])] = [str(q_["bid"]), str(q_["ask"])]
                out[name] = {"fill_log": fl, "refusal_reasons": rr_, "book_at": bk_, "refused": ref_, "events": ev, "fills": fills, "n_steps": len(sim.steps()), "whys": whys,
                             "non_post_only": [e for e in ev if e[0] == "SEND" and not e[5]]}
            except Exception as exc:                                    # noqa: BLE001
                out[name] = {"error": "%s:%s" % (type(exc).__name__, str(exc)[:300])}
    return out


def test_dump(tmp_path, monkeypatch):
    with open(os.environ["PARITY_OUT"], "w") as fh:
        json.dump(run_all(tmp_path, monkeypatch), fh, sort_keys=True, default=str)
