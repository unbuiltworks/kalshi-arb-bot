"""BTC5m live campaign monitor: per-window, per-arm fill economics from lane logs (read-only, offline).

Re-run it on the get-logs dumps pulled during a campaign. It reads Railway get-logs JSON files
({"deploy": [...]}, or the tool-results wrapper), plain JSONL or JSONL.gz ({"timestamp","message"} per
line). It dedupes by (timestamp, message head), so overlapping pulls are fine. See README.md here for
the exact filters.

For each window and arm it reports:
  ACQUIRED   fills that improved the guaranteed min(UP,DOWN) payoff (`d_guar > 0`), or completed a
             pair at locked pair cost <= 0.96. Count, qty and the guarantee added.
  MISSED     (a) STEPs where the evaluator's (LOGGED, else REPLAYED) best action was a buy (or its best-guarantee
             buy existed) on a side where the controller placed nothing that step;
             (b) book moves through our price with no resting order: the side's ask at STEP k+1 is
             at or below its bid at STEP k, with no working buy on that side after STEP k. These are
             split into "profitable" (a clip there would have raised the guarantee, or completed at
             pair cost <= 0.96) and the rest;
             (c) post-only placements the venue REJECTED, when the window's SESSION_REPORT is
             present.
  CAPITAL    filled cost; capital freed at settlement (reservation freed_usd); capital redeployed
             (cost filled in later windows while freed capital was available); settlement lag.
  PAIR/RES   matched-pair P&L, residual P&L, win-win growth (rises in the guarantee while it is >= 0),
             final guarantee. Only after settlement.
  EVAL       evaluator recommendation vs the actual decision: agreement rate, and the value gap where
             they differ (MODELED). When a STEP carries `action_eval` (a release with
             L5_BTC5M_STEP_LOG_EVAL=YES and L5_BTC5M_ACTION_EVAL=SHADOW) the CONTEMPORANEOUS verdict is
             used, labelled LOGGED; it is also replayed, and logged-vs-replayed agreement is reported
             (the check that the offline reconstruction is faithful). Only when it is absent (release
             8f2cbe6f6, the switch off, or a null/errored block) is it REPLAYED from STEP state with
             src/l5_action_value.py from --worktree. Both the compact logged form (schema v1) and the
             executor's full form are read.
  ARM        from the logged `no_avg_down_arm` / `lock_grow` blocks when present (LOGGED), else from
             the slug (SLUG); a logged arm that differs from the slug's is reported.
  GUARD      G windows: steps where `sizing.no_avg_down` withheld, trimmed or cancelled orders. Also
             arm integrity (present in G, absent in C) and an H3 mirror: averaging-down extending
             contracts, by the frozen navd_ab_eval.py definition (tick 0.005, recovery excluded).
             The H3 pass is <= 0.01. At close, the frozen script is authoritative.

Labels: everything from STEP state is MODELED or REPLAYED, never profit. Window P&L is SETTLED once
a settlement record exists, and REALIZED only with --cash-confirmed (pass that after the close
reconciliation). Open windows are OPEN.

usage: python3 -I campaign_monitor.py [--arms navd|lockgrow] [--lock-grow YES|ALTERNATE|OFF]
           [--first HHMMz] [--last HHMMz] [--date YYYY-MM-DD] [--worktree PATH] [--no-eval]
           (--no-eval: no replay; LOGGED evaluator verdicts are still used)
           [--cash-confirmed] [--save-merged OUT.jsonl.gz] [--json OUT.json] [--detail] FILE [FILE...]
"""
from __future__ import annotations

import argparse
import collections
import glob
import gzip
import json
import math
import os
import sys
from decimal import Decimal as D

UP, DOWN = 'UP', 'DOWN'
SIDES = (UP, DOWN)
Z, ONE = D(0), D(1)
PAIR_CAP = D('0.96')
LIM = {'side_cap_usd': D('0.30'), 'unmatched_cap_usd': D('0.10'), 'window_loss_usd': D('0.20')}
LOCK_MIN, DIP = D('0.01'), D('0.02')
H3_TICK = 0.005          # navd_ab_eval.py TICK (frozen)
EPS = D('0.0000001')
WANTED = ('L5_BTC5M_STEP', 'L5_BTC5M_CLOSE', 'L5_BTC5M_SESSION_REPORT', 'L5_BTC5M_MIDWINDOW_SETTLEMENT',
          'L5_BTC5M_PERSISTENT_WINDOW', 'L5_BTC5M_SETTLEMENT_RECOVERY', 'L5_BTC5M_START',
          'L5_BTC5M_BLOCKED', 'L5_BTC5M_PERSISTENT_HALTED', 'L5_BTC5M_CAMPAIGN_ENDED')


def oth(s):
    return DOWN if s == UP else UP


def dd(x):
    try:
        v = D(str(x))
        return v if v.is_finite() else None
    except Exception:
        return None


# ------------------------------------------------------------------ input
def _entries(fn):
    op = gzip.open if fn.endswith('.gz') else open
    with op(fn, 'rt') as f:
        t = f.read()
    s = t.lstrip()
    if s.startswith('['):                      # tool-results wrapper [{"type":"text","text":"{...}"}]
        try:
            for it in json.loads(s):
                if isinstance(it, dict) and isinstance(it.get('text'), str):
                    for e in json.loads(it['text']).get('deploy') or []:
                        yield e
            return
        except Exception:
            pass
    if s.startswith('{"scope"') or s.startswith('{"deploy"') or (s.startswith('{') and '"deploy"' in s[:400]
                                                                 and '\n' not in s.strip()):
        for e in json.loads(s).get('deploy') or []:
            yield e
        return
    for line in t.splitlines():
        try:
            yield json.loads(line)
        except Exception:
            pass


def load(files):
    seen, rows = set(), []
    for pat in files:
        for fn in sorted(glob.glob(pat)) or [pat]:
            for e in _entries(fn):
                m = e.get('message') or ''
                lab = m.split(' ', 1)[0]
                if lab not in WANTED:
                    continue
                k = (e.get('timestamp'), m[:300])
                if k in seen:
                    continue
                seen.add(k)
                try:
                    j, _ = json.JSONDecoder().raw_decode(m[len(lab) + 1:])
                except Exception:
                    continue
                rows.append((e.get('timestamp') or '', lab, j, e))
    rows.sort(key=lambda r: r[0])
    return rows


# ------------------------------------------------------------------ helpers
def win_index(hhmm):
    return (int(hhmm[:2]) * 60 + int(hhmm[2:4])) // 5


def arm_of(mk, scheme):
    try:
        odd = win_index(mk[-5:]) % 2 == 1
    except (ValueError, IndexError):
        odd = False
    return ('G' if odd else 'C') if scheme == 'navd' else ('B' if odd else 'A')


def payoffs(inv):
    c = inv[UP][1] + inv[DOWN][1]
    return inv[UP][0] - c, inv[DOWN][0] - c


def guar(inv):
    return min(payoffs(inv))


def floor_of(inv, lock_on):
    w = guar(inv)
    if lock_on and w >= LOCK_MIN and (inv[UP][0] > 0 or inv[DOWN][0] > 0):
        return w
    return w - DIP if w >= 0 else w


def side_bid_ask(bid, ask, s):
    if bid is None or ask is None:
        return None, None
    return (bid, ask) if s == UP else (ONE - ask, ONE - bid)


def ci95(xs):
    n = len(xs)
    if n < 2:
        return None
    m = sum(xs) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1))
    return (m - 1.96 * sd / math.sqrt(n), m + 1.96 * sd / math.sqrt(n))


# ------------------------------------------------------------------ evaluator verdicts
def ev_cand(c):
    """one evaluator candidate in a common shape, from the compact logged form (schema v1: px, risk.exp_d_guar,
    top rows with d_guar), the executor's full form or a replay (price, risk_if_filled.*)"""
    if not isinstance(c, dict):
        return None
    if isinstance(c.get('risk'), dict):
        r = c['risk']
        edg, dg = r.get('exp_d_guar'), r.get('d_guar')
    else:
        r = c.get('risk_if_filled') if isinstance(c.get('risk_if_filled'), dict) else {}
        edg, dg = r.get('expected_d_guaranteed'), r.get('d_guaranteed', c.get('d_guar'))
    return dict(kind=c.get('kind'), side=c.get('side'), px=dd(c.get('px', c.get('price'))), qty=dd(c.get('qty')),
                ev=dd(c.get('ev')), exp_d_guar=dd(edg), d_guar=dd(dg), chosen_for=c.get('chosen_for'))


def ev_norm(o):
    """an evaluator verdict (logged or replayed) in the common shape, or None when unusable"""
    if not isinstance(o, dict):
        return None
    return dict(why=o.get('why'), error=o.get('error'), best=ev_cand(o.get('best')),
                best_guarantee=ev_cand(o.get('best_guarantee')), lock_growing=ev_cand(o.get('lock_growing')),
                hard_blocked_guarantee={str(k): int(v) for k, v in (o.get('hard_blocked_guarantee') or {}).items()},
                n_positive=o.get('n_positive'))


EV_TOL = D('0.000001')


def ev_diff(x, y):
    """the fields on which two normalised verdicts disagree ([] = agree): why, the best action and the best
    guarantee (kind, side, price, qty, EV, expected guarantee change), hard-blocked guarantee counts"""
    out = []
    if x['why'] != y['why']:
        out.append('why')
    for k in ('best', 'best_guarantee'):
        a_, b_ = x[k], y[k]
        if (a_ is None) != (b_ is None):
            out.append(k)
            continue
        if a_ is None:
            continue
        for f in ('kind', 'side', 'px', 'qty'):
            if a_[f] != b_[f]:
                out.append(k + '.' + f)
        for f in ('ev', 'exp_d_guar'):
            if (a_[f] is None) != (b_[f] is None) or (a_[f] is not None and abs(a_[f] - b_[f]) > EV_TOL):
                out.append(k + '.' + f)
    if x['hard_blocked_guarantee'] != y['hard_blocked_guarantee']:
        out.append('hard_blocked_guarantee')
    return out


class W:
    """one window's state"""

    def __init__(self, mk):
        self.mk = mk
        self.inv = {UP: [Z, Z], DOWN: [Z, Z]}
        self.orders = {}            # id -> dict(side, price, qty, rem, t, why, state)
        self.steps = []
        self.fills = []
        self.last_fill_px = {}
        self.settled = None
        self.settled_src = None
        self.settled_utc = None
        self.up_won = None
        self.freed = Z
        self.report = None
        self.closed = False
        self.end_ts = None


# ------------------------------------------------------------------ main pass
def run(rows, a):
    AV = None
    if not a.no_eval:
        sys.dont_write_bytecode = True      # never write into the (read-only) release worktree
        sys.path.insert(0, a.worktree)
        try:
            from src import l5_action_value as AV   # noqa: N812
        except Exception as exc:                     # noqa: BLE001
            print('evaluator unavailable (%s): EVAL section skipped' % type(exc).__name__)
            AV = None
    lo = a.first and a.first[-5:]
    hi = a.last and a.last[-5:]
    date = a.date

    def keep(mk):
        if not mk or 'btc-updown-5m' not in mk:
            return False
        if date and date not in mk:
            return False
        h = mk[-5:]
        return (not lo or h >= lo) and (not hi or h <= hi)

    Wd = collections.OrderedDict()
    misc = collections.Counter()
    settle_events = []

    def book_settle(mkt, pnl, src, ts, up_won=None):
        if not keep(mkt):
            return
        w = Wd.get(mkt) or Wd.setdefault(mkt, W(mkt))
        if w.settled is None and pnl is not None:
            w.settled, w.settled_src, w.settled_utc = dd(pnl), src, ts
        if up_won is not None:
            w.up_won = bool(up_won)

    # pass 1: which placed orders ever became live (filled/cancelled/closed); SESSION_REPORT states
    touched, rejected = set(), set()
    for ts, lab, j, _ in rows:
        if lab == 'L5_BTC5M_STEP':
            touched.update(c for c in j.get('cancelled') or [] if c)
            touched.update(f[3] for f in j.get('fills') or [] if len(f) > 3)
        elif lab == 'L5_BTC5M_CLOSE':
            touched.update(j.get('cancelled') or [])
            touched.update(j.get('filled_while_cancelling') or [])
        elif lab == 'L5_BTC5M_SESSION_REPORT':
            for o in j.get('orders') or []:
                vs = o.get('venue_state') or ''
                if vs == 'ORDER_STATE_REJECTED':
                    rejected.add(o.get('venue_order_id'))
                else:
                    touched.add(o.get('venue_order_id'))

    for ts, lab, j, _ in rows:
        mk = j.get('market') or ''
        if lab == 'L5_BTC5M_STEP' and keep(mk):
            w = Wd.get(mk) or Wd.setdefault(mk, W(mk))
            t = float(j.get('t_in_window_s') or 0)
            g_before = guar(w.inv)
            # fills first (the executor polls fills before deciding)
            for f in j.get('fills') or []:
                s, q, p, oid = f[0], D(f[1]), D(f[2]), f[3]
                o = w.orders.get(oid)
                before = {x: (w.inv[x][0], w.inv[x][1]) for x in SIDES}
                gb = guar(w.inv)
                imb_b = before[UP][0] - before[DOWN][0]
                w.inv[s][0] += q
                w.inv[s][1] += q * p
                ga = guar(w.inv)
                imb_a = w.inv[UP][0] - w.inv[DOWN][0]
                cmp_ = abs(imb_a) < abs(imb_b) - EPS
                ext = abs(imb_a) > abs(imb_b) + EPS
                comp_q = min(q, max(Z, before[oth(s)][0] - before[s][0]))
                pc = None
                if comp_q > 0 and before[oth(s)][0] > 0:
                    pc = before[oth(s)][1] / before[oth(s)][0] + p
                # H3 mirror (frozen definition): anchor = last same-side fill BEFORE placement
                anchor = None
                if o is not None:
                    # <= : fills logged on the placing STEP were polled before the order was
                    # decided (executor polls fills first), so they are already the anchor.
                    prior = [x for x in w.fills if x['side'] == s and x['ts'] <= o['ts']]
                    anchor = prior[-1]['p'] if prior else None
                d0 = max(Z, -imb_b if s == UP else imb_b)
                extq = Z if cmp_ else max(Z, q - d0)
                w.fills.append(dict(ts=ts, t=t, side=s, q=q, p=p, oid=oid, d_guar=ga - gb, g_after=ga,
                                    g_before=gb, pair_cost=pc, comp_q=comp_q, ext=ext, cmp=cmp_,
                                    extq=extq, anchor=anchor, why=(o or {}).get('why'),
                                    post_only=None))
                w.last_fill_px[s] = p
                if o is not None:
                    o['rem'] -= q
                    if o['rem'] <= 0:
                        o['state'], o['dead_ts'] = 'FILLED', ts
            for c in j.get('cancelled') or []:
                if c in w.orders and w.orders[c]['state'] == 'LIVE':
                    w.orders[c]['state'], w.orders[c]['dead_ts'] = 'CANCELLED', ts
            resting_before = [o for o in w.orders.values() if o['state'] == 'LIVE']
            placed = []
            for pl in j.get('placed') or []:
                s, p, q, oid = pl[0], D(pl[1]), D(pl[2]), pl[3]
                st_ = 'REJECTED' if oid in rejected else 'LIVE'
                w.orders[oid] = dict(id=oid, side=s, price=p, qty=q, rem=q, ts=ts, t=t, why=j.get('why'),
                                     state=st_, ever_touched=oid in touched, dead_ts=None)
                placed.append(w.orders[oid])
            bid, ask = dd(j.get('bid')), dd(j.get('ask'))
            dad = j.get('depth_at_decision') or {}
            w.steps.append(dict(ts=ts, t=t, bid=bid, ask=ask, bid_sh=dd(dad.get('bid_shares')),
                                ask_sh=dd(dad.get('ask_shares')), action=j.get('action'), why=j.get('why'),
                                placed=placed, resting_before=resting_before,
                                inv={x: (w.inv[x][0], w.inv[x][1]) for x in SIDES},
                                last=dict(w.last_fill_px), g_before=g_before,
                                clip=dd((j.get('entry') or {}).get('qty')),
                                sizing=j.get('sizing') or {}, logged_eval=j.get('action_eval'),
                                logged_navd=j.get('no_avg_down_arm'), logged_lg=j.get('lock_grow'),
                                halted=j.get('halted_reason'), p_up=j.get('p_up')))
            if j.get('action') == 'CONTROLLER_ERROR':
                misc['CONTROLLER_ERROR'] += 1
            if j.get('halted_reason'):
                misc['halted:' + str(j.get('halted_reason'))] += 1
        elif lab == 'L5_BTC5M_CLOSE' and keep(mk):
            w = Wd.get(mk)
            if w:
                for o in w.orders.values():
                    if o['state'] == 'LIVE':
                        o['state'], o['dead_ts'] = 'CLOSED', ts
                w.closed, w.end_ts = True, ts
        elif lab == 'L5_BTC5M_SESSION_REPORT' and keep(mk):
            w = Wd.get(mk) or Wd.setdefault(mk, W(mk))
            w.report = {k: j.get(k) for k in ('submitted', 'filled_orders', 'fills_cost_usd', 'cancelled',
                                              'venue_fees', 'settled_net_usd')}
            w.report['rejected'] = sum(1 for o in j.get('orders') or []
                                       if o.get('venue_state') == 'ORDER_STATE_REJECTED')
            w.report['submitted'] = j.get('submitted')
            w.report['taker'] = sum(1 for o in j.get('orders') or [] if o.get('sent_post_only') is False
                                    and dd(o.get('filled_qty') or 0))
            if j.get('settled_net_usd') is not None:
                book_settle(mk, j.get('settled_net_usd'), 'SESSION_REPORT', ts)
        elif lab in ('L5_BTC5M_MIDWINDOW_SETTLEMENT', 'L5_BTC5M_PERSISTENT_WINDOW'):
            stl = j.get('settlement') or {}
            done = stl.get('settled') or []
            for s_ in done:
                book_settle(s_.get('market'), s_.get('settlement_pnl'), lab[9:], ts)
            fr = dd((j.get('reservation') or {}).get('freed_usd')) or Z
            if fr > 0:
                settle_events.append((ts, fr, [s_.get('market') for s_ in done]))
                if len(done) == 1 and keep(done[0].get('market')):
                    Wd[done[0]['market']].freed += fr
            for u in stl.get('unreadable') or []:
                misc['SETTLE_UNREADABLE'] += 1
        elif lab == 'L5_BTC5M_SETTLEMENT_RECOVERY':
            for s_ in j.get('recovered') or []:
                book_settle(s_.get('market'), s_.get('settlement_pnl'), 'SETTLEMENT_RECOVERY', ts,
                            s_.get('up_won'))
            fr = dd(j.get('freed_usd')) or Z
            if fr > 0:
                settle_events.append((ts, fr, [s_.get('market') for s_ in j.get('recovered') or []]))
        elif lab == 'L5_BTC5M_BLOCKED' and keep(mk):
            misc['BLOCKED:' + str(j.get('reason'))] += 1
        elif lab in ('L5_BTC5M_PERSISTENT_HALTED', 'L5_BTC5M_CAMPAIGN_ENDED'):
            misc[lab] += 1
    return Wd, misc, settle_events, AV


def analyse(Wd, settle_events, AV, a):
    out = collections.OrderedDict()
    for mk, w in Wd.items():
        # ---------------- ARM: logged blocks when present, else the slug
        slug_arm = arm_of(mk, a.arms)
        akey = 'logged_navd' if a.arms == 'navd' else 'logged_lg'
        larms = {s0[akey].get('arm') for s0 in w.steps if isinstance(s0.get(akey), dict) and s0[akey].get('arm')}
        if len(larms) == 1:
            arm, arm_src = larms.pop(), 'LOGGED'
        else:
            arm, arm_src = slug_arm, ('LOGGED_INCONSISTENT' if larms else 'SLUG')
        lg_on = {bool(s0['logged_lg'].get('on')) for s0 in w.steps if isinstance(s0.get('logged_lg'), dict)}
        nv_on = {bool(s0['logged_navd'].get('on')) for s0 in w.steps if isinstance(s0.get('logged_navd'), dict)}
        if len(lg_on) == 1:
            lock_on = lg_on.pop()
        else:
            lock_on = (a.lock_grow == 'YES') or (a.lock_grow == 'ALTERNATE' and arm_of(mk, 'lockgrow') == 'B')
        if len(nv_on) == 1:
            guard_on = a.arms == 'navd' and nv_on.pop()
        else:
            guard_on = a.arms == 'navd' and arm == 'G'
        r = dict(window=mk[-5:], arm=arm, steps=len(w.steps), fills=len(w.fills), arm_src=arm_src,
                 arm_slug=slug_arm)
        # ---------------- ACQUIRED
        prof = [f for f in w.fills if f['d_guar'] > EPS or (f['pair_cost'] is not None and f['pair_cost'] <= PAIR_CAP)]
        r['acq_fills'] = len(prof)
        r['acq_qty'] = sum((f['q'] for f in prof), Z)
        r['acq_d_guar'] = sum((f['d_guar'] for f in prof if f['d_guar'] > 0), Z)
        r['locked_pairs_q'] = sum((f['comp_q'] for f in w.fills if f['pair_cost'] is not None
                                   and f['pair_cost'] <= PAIR_CAP), Z)
        r['over_cap_completion_q'] = sum((f['comp_q'] for f in w.fills if f['pair_cost'] is not None
                                          and f['pair_cost'] > PAIR_CAP), Z)
        r['guar_lowering_fills'] = sum(1 for f in w.fills if f['d_guar'] < -EPS)
        # win-win growth: rises in the guarantee while it is >= 0 after the fill
        #: win-win growth: new highs of the guarantee above $0 (each one raises the payoff in BOTH outcomes
        #: above every earlier level); a dip and re-gain is not counted twice
        hi_, ww = Z, Z
        for f in w.fills:
            if f['g_after'] > hi_:
                ww += f['g_after'] - hi_
                hi_ = f['g_after']
        r['winwin_growth'] = ww
        r['locked_pair_value'] = sum((f['comp_q'] * (ONE - f['pair_cost']) for f in w.fills
                                      if f['pair_cost'] is not None and f['pair_cost'] <= PAIR_CAP), Z)
        r['over_cap_completion_cost'] = sum((f['comp_q'] * (f['pair_cost'] - ONE) for f in w.fills
                                             if f['pair_cost'] is not None and f['pair_cost'] > ONE), Z)
        peak = max([f['g_after'] for f in w.fills] or [Z])
        r['peak_guar'] = peak
        r['final_guar'] = guar(w.inv)
        # lock breach mirror: a non-recovery fill that lowers the guarantee once it is >= LOCK_MIN
        r['lock_breach_mirror'] = sum(1 for f in w.fills if lock_on and f['g_before'] >= LOCK_MIN
                                      and f['d_guar'] < -EPS and f['why'] != 'RECOVERY_MAKER')
        # ---------------- MISSED (b): book moved through our price with no working buy on that side
        thr_all = thr_prof = 0
        forgone = Z
        sts = w.steps
        for k in range(len(sts) - 1):
            s0, s1 = sts[k], sts[k + 1]
            if s0['bid'] is None or s1['ask'] is None or s0['ask'] is None or s1['bid'] is None:
                continue
            live_after = working_at(w, s0['ts'])
            for s in SIDES:
                b0, _ = side_bid_ask(s0['bid'], s0['ask'], s)
                _, a1 = side_bid_ask(s1['bid'], s1['ask'], s)
                if a1 > b0:
                    continue
                if any(o['side'] == s for o in live_after):
                    continue
                thr_all += 1
                inv = {x: [s0['inv'][x][0], s0['inv'][x][1]] for x in SIDES}
                clip = s0['clip'] or D('0.05')
                g0 = guar(inv)
                inv[s][0] += clip
                inv[s][1] += clip * b0
                dg = guar(inv) - g0
                light = s0['inv'][s][0] < s0['inv'][oth(s)][0]
                pc = (s0['inv'][oth(s)][1] / s0['inv'][oth(s)][0] + b0) if light and s0['inv'][oth(s)][0] > 0 else None
                if dg > EPS or (pc is not None and pc <= PAIR_CAP):
                    thr_prof += 1
                    forgone += max(dg, Z)
        r['moves_through_no_order'] = thr_all
        r['moves_through_profitable'] = thr_prof
        r['moves_through_forgone_guar_MODELED'] = forgone
        r['rejected_postonly'] = (w.report or {}).get('rejected')
        r['submitted'] = (w.report or {}).get('submitted')
        r['taker_fills'] = (w.report or {}).get('taker')
        # ---------------- EVAL: LOGGED (contemporaneous) when the STEP carries action_eval, else REPLAYED
        ev = collections.Counter()
        gap = Z
        ggap = Z
        lr_diffs = collections.Counter()
        for s0 in sts:
            lo_ = s0.get('logged_eval')
            logged = ev_norm(lo_) if isinstance(lo_, dict) and not lo_.get('error') else None
            if isinstance(lo_, dict) and lo_.get('error'):
                ev['logged_error:' + str(lo_['error'])] += 1
            rep_ = None
            if AV is not None and s0['bid'] is not None and s0['ask'] is not None:
                anchors = ({x: str(v) for x, v in s0['last'].items()} if guard_on else None)
                work = [{'side': o['side'], 'price': o['price'], 'qty': o['qty']}
                        for o in working_at(w, s0['ts'])][-8:]
                try:
                    rep_ = ev_norm(AV.evaluate(
                        inv={x: (s0['inv'][x][0], s0['inv'][x][1]) for x in SIDES},
                        book={'bid': str(s0['bid']), 'ask': str(s0['ask']),
                              'bid_shares': str(s0['bid_sh'] or 0), 'ask_shares': str(s0['ask_sh'] or 0)},
                        working=work, t=s0['t'], limits=LIM,
                        static={'pair_cap': PAIR_CAP, 'floor': floor_of(s0['inv'], lock_on),
                                'anchors': anchors, 'cutoff_s': None, 'clip': s0['clip']}))
                except Exception as exc:          # noqa: BLE001
                    ev['error:' + type(exc).__name__] += 1
            if logged is not None:
                o_ = logged
                ev['logged'] += 1
                if rep_ is not None:
                    d_ = ev_diff(logged, rep_)
                    ev['logged_vs_replayed_agree' if not d_ else 'logged_vs_replayed_differ'] += 1
                    lr_diffs.update(d_)
            elif rep_ is not None:
                o_ = rep_
                ev['replayed'] += 1
            else:
                continue
            if o_.get('why'):
                ev['eval_why:' + o_['why']] += 1
                continue
            best = o_.get('best') or {}
            bg = o_.get('best_guarantee')
            placed_sides = {o['side'] for o in s0['placed'] if o['state'] != 'REJECTED'}
            rec_buy = best.get('kind') in ('MAKER', 'TAKER')
            ev['steps'] += 1
            if rec_buy:
                ev['rec_buy'] += 1
                agree = best.get('side') in placed_sides
            else:
                ev['rec_hold'] += 1
                agree = not placed_sides
            ev['agree' if agree else 'differ'] += 1
            if not agree:
                # value gap (MODELED): best EV minus the EV of what was placed (maker EV is 0 under
                # the default no-edge model, taker EV is fair - price - fee)
                gap += dd(best.get('ev') or 0) or Z
            # missed (a): a guarantee-raising buy at EV >= 0 on a side where nothing was placed
            if bg:
                ev['rec_guarantee_buy'] += 1
                if bg.get('side') in placed_sides:
                    ev['guarantee_buy_agree'] += 1
                else:
                    ev['missed_guarantee_buy'] += 1
                    ggap += bg.get('exp_d_guar') or Z
            if rec_buy and best.get('side') not in placed_sides:
                ev['missed_best_buy'] += 1
        r['eval'] = dict(ev)
        r['eval_source'] = ('LOGGED' if ev['logged'] and not ev['replayed'] else
                            'REPLAYED' if ev['replayed'] and not ev['logged'] else
                            'LOGGED+REPLAYED' if ev['logged'] else '-')
        r['logged_vs_replayed_diff_fields'] = dict(lr_diffs)
        r['eval_value_gap_MODELED'] = gap
        r['eval_missed_guarantee_MODELED'] = ggap
        # ---------------- GUARD
        gst = collections.Counter()
        for s0 in sts:
            nv = (s0['sizing'] or {}).get('no_avg_down')
            if nv is not None:
                gst['steps_with_guard_block'] += 1
                gst['withheld'] += len(nv.get('withheld') or [])
                gst['trimmed'] += len(nv.get('trimmed') or [])
                gst['cancelled'] += len(nv.get('cancelled') or [])
        r['guard'] = dict(gst)
        if a.arms == 'navd':
            present = gst['steps_with_guard_block'] > 0
            r['arm_integrity'] = ('OK' if (present == guard_on or not sts) else
                                  ('GUARD_BLOCK_MISSING' if guard_on else 'GUARD_BLOCK_IN_C'))
        h3 = Z
        h3_rows = []
        for f in w.fills:
            if (arm == 'G' or a.arms != 'navd') and f['extq'] > EPS and f['anchor'] is not None \
                    and float(f['p']) < float(f['anchor']) - H3_TICK and f['why'] != 'RECOVERY_MAKER':
                h3 += f['extq']
                h3_rows.append((str(f['side']), str(f['p']), str(f['anchor']), str(f['extq'])))
        r['h3_avg_down_q'] = h3
        r['h3_rows'] = h3_rows
        # ---------------- CAPITAL
        cost = w.inv[UP][1] + w.inv[DOWN][1]
        r['capital'] = cost
        r['freed'] = w.freed
        # ---------------- SETTLEMENT decomposition
        qu, cu = w.inv[UP]
        qd, cd = w.inv[DOWN]
        pu, pdn = payoffs(w.inv)
        up_won = w.up_won
        if up_won is None and w.settled is not None and abs(pu - pdn) > D('0.00001'):
            if abs(w.settled - pu) < D('0.00002'):
                up_won = True
            elif abs(w.settled - pdn) < D('0.00002'):
                up_won = False
        r['winner'] = None if up_won is None else (UP if up_won else DOWN)
        au = cu / qu if qu else Z
        ad = cd / qd if qd else Z
        mq = min(qu, qd)
        r['pair_q'] = mq
        r['pair_cost'] = (au + ad) if mq > 0 else None
        heavy = UP if qu > qd else (DOWN if qd > qu else None)
        r['heavy'] = heavy
        if w.settled is not None:
            r['pair_pnl'] = mq * (ONE - au - ad)
            if heavy is None:
                r['residual_pnl'] = Z
            elif up_won is None:
                r['residual_pnl'] = None
            else:
                ex = abs(qu - qd)
                ah = au if heavy == UP else ad
                r['residual_pnl'] = ex * ((ONE if (heavy == UP) == up_won else Z) - ah)
            r['pnl'] = w.settled
            r['label'] = 'REALIZED' if a.cash_confirmed else 'SETTLED'
            r['settled_src'] = w.settled_src
        else:
            r['pnl'] = None
            r['label'] = 'OPEN' if not w.closed else 'PENDING_SETTLEMENT'
            r['pair_pnl'] = r['residual_pnl'] = None
        r['_ts_first'] = w.steps[0]['ts'] if w.steps else None
        out[mk] = r
    # capital redeployed: cost filled in a window that started after capital was freed (FIFO pool)
    pool = Z
    ev_i = 0
    evs = sorted(settle_events)
    for mk, r in out.items():
        t0 = r['_ts_first'] or ''
        while ev_i < len(evs) and evs[ev_i][0] <= t0:
            pool += evs[ev_i][1]
            ev_i += 1
        use = min(pool, r['capital'])
        r['redeployed'] = use
        pool -= use
    return out


def working_at(w, ts):
    """orders that can still fill just after the STEP at `ts`: placed at or before it, not yet filled out,
    cancelled or closed, and not rejected. In a closed window an order never seen again (no fill, cancel
    or close) was rejected by the venue (post-only cross) and is excluded; in an open window it counts."""
    return [o for o in w.orders.values()
            if o['ts'] <= ts and o['state'] != 'REJECTED'
            and (o['dead_ts'] is None or o['dead_ts'] > ts)
            and (o['ever_touched'] or not w.closed)]


def fmt(x, n=4):
    if x is None:
        return '-'
    if isinstance(x, D):
        return ('%+.' + str(n) + 'f') % x
    return str(x)


def report(out, misc, settle_events, a):
    print('BTC5m campaign monitor | arms=%s lock_grow=%s | windows %d | labels: STEP-derived = MODELED/REPLAYED; '
          'P&L = %s once settled' % (a.arms, a.lock_grow, len(out), 'REALIZED' if a.cash_confirmed else 'SETTLED'))
    hdr = ('win', 'arm', 'fills', 'acqF', 'acqQ', 'lockQ', 'lockVal', 'ovcapQ', 'mvThru', 'mvProf', 'rej', 'evAgr',
           'missG', 'guard', 'H3q', 'cap', 'pairPnL', 'resPnL', 'wwGrow', 'pnl', 'label')
    print(' '.join('%7s' % h for h in hdr))
    for mk, r in out.items():
        e = r['eval']
        agr = ('%d/%d' % (e.get('agree', 0), e.get('steps', 0))) if e.get('steps') else '-'
        g = r['guard']
        gs = '%d/%d/%d' % (g.get('withheld', 0), g.get('trimmed', 0), g.get('cancelled', 0)) if g else '-'
        print(' '.join('%7s' % v for v in (
            r['window'], r['arm'], r['fills'], r['acq_fills'], fmt(r['acq_qty'], 2),
            fmt(r['locked_pairs_q'], 2), fmt(r['locked_pair_value']), fmt(r['over_cap_completion_q'], 2), r['moves_through_no_order'],
            r['moves_through_profitable'], fmt(r['rejected_postonly']), agr, e.get('missed_guarantee_buy', 0), gs,
            fmt(r['h3_avg_down_q'], 2), fmt(r['capital']), fmt(r['pair_pnl']), fmt(r['residual_pnl']),
            fmt(r['winwin_growth']), fmt(r['pnl']), r['label'])))
        if a.detail and r['h3_rows']:
            print('        H3 rows (side, price, anchor, extq):', r['h3_rows'])
        if a.detail and r.get('arm_integrity') not in (None, 'OK'):
            print('        ARM INTEGRITY:', r['arm_integrity'])
        if r['arm_src'] != 'SLUG' and (a.detail or r['arm'] != r['arm_slug'] or r['arm_src'] != 'LOGGED'):
            print('        ARM %s %s (slug says %s)' % (r['arm_src'], r['arm'], r['arm_slug']))
        if a.detail and r['logged_vs_replayed_diff_fields']:
            print('        logged vs replayed evaluator differ on:', r['logged_vs_replayed_diff_fields'])
    arms = sorted({r['arm'] for r in out.values()})
    print()
    print('BY ARM')
    for A in arms:
        rs = [r for r in out.values() if r['arm'] == A]
        st_ = [r for r in rs if r['pnl'] is not None]
        e = collections.Counter()
        for r in rs:
            e.update(r['eval'])
        g = collections.Counter()
        for r in rs:
            g.update(r['guard'])
        pn = [float(r['pnl']) for r in st_]
        c = ci95(pn)
        S = lambda k: sum((r[k] for r in rs if r.get(k) is not None), Z)  # noqa: E731
        Ss = lambda k: sum((r[k] for r in st_ if r.get(k) is not None), Z)  # noqa: E731
        print('-- arm %s: windows %d (settled %d) fills %d | capital %s | %s P&L %s (mean/window %s, 95%% CI %s)'
              % (A, len(rs), len(st_), sum(r['fills'] for r in rs), fmt(S('capital')),
                 'REALIZED' if a.cash_confirmed else 'SETTLED', fmt(Ss('pnl')),
                 fmt(D(str(sum(pn) / len(pn))) if pn else None, 5),
                 ('[%+.4f, %+.4f]' % c) if c else 'n<2'))
        print('   acquired (profitable): %d fills, qty %s | locked pairs at cost <= 0.96: qty %s, locked value %s | '
              'completions above $1: qty %s, cost %s | guarantee-lowering fills %d'
              % (sum(r['acq_fills'] for r in rs), fmt(S('acq_qty'), 2), fmt(S('locked_pairs_q'), 2),
                 fmt(S('locked_pair_value')), fmt(S('over_cap_completion_q'), 2), fmt(S('over_cap_completion_cost')),
                 sum(r['guar_lowering_fills'] for r in rs)))
        print('   matched-pair P&L %s | residual P&L %s | win-win growth (new guarantee highs above $0, fill-time) %s | windows ending win-win %d'
              ' | peak guarantee sum %s, final %s'
              % (fmt(Ss('pair_pnl')), fmt(Ss('residual_pnl')), fmt(S('winwin_growth')),
                 sum(1 for r in rs if r['final_guar'] > 0), fmt(S('peak_guar')), fmt(S('final_guar'))))
        hasrep = any(r['rejected_postonly'] is not None for r in rs)
        nmg = e.get('missed_guarantee_buy', 0)
        print('   missed: book moved through with no working buy %d (profitable %d, forgone guarantee %s MODELED, '
              'assumes a fill at the prior bid) | post-only rejected %s | evaluator guarantee-raising buy not placed '
              'on %d steps (mean expected d_guar %s/step MODELED; the same order is re-offered every step)'
              % (sum(r['moves_through_no_order'] for r in rs), sum(r['moves_through_profitable'] for r in rs),
                 fmt(S('moves_through_forgone_guar_MODELED')),
                 ('%d of %d submitted' % (sum(r['rejected_postonly'] or 0 for r in rs),
                                          sum(r['submitted'] or 0 for r in rs))) if hasrep else 'n/a (no SESSION_REPORT)',
                 nmg, fmt(S('eval_missed_guarantee_MODELED') / nmg if nmg else None, 5)))
        if e.get('steps'):
            src_ = ('LOGGED' if e.get('logged') and not e.get('replayed') else
                    'REPLAYED' if not e.get('logged') else 'LOGGED+REPLAYED')
            print('   evaluator (%s; %d replayed, %d logged): best-EV action buy %d / hold %d; agreement %d/%d = %.1f%%; '
                  'EV gap where they differ %s (MODELED, default no-edge model) | best-guarantee buy offered on %d steps, '
                  'controller placed that side on %d'
                  % (src_, e.get('replayed', 0), e.get('logged', 0),
                     e.get('rec_buy', 0), e.get('rec_hold', 0), e.get('agree', 0), e['steps'],
                     100.0 * e.get('agree', 0) / e['steps'], fmt(S('eval_value_gap_MODELED')),
                     e.get('rec_guarantee_buy', 0), e.get('guarantee_buy_agree', 0)))
        if e.get('logged'):
            nc = e.get('logged_vs_replayed_agree', 0) + e.get('logged_vs_replayed_differ', 0)
            df = collections.Counter()
            for r in rs:
                df.update(r['logged_vs_replayed_diff_fields'])
            print('   logged vs replayed evaluator (same STEP): agree %d/%d%s%s'
                  % (e.get('logged_vs_replayed_agree', 0), nc,
                     (' = %.1f%%' % (100.0 * e.get('logged_vs_replayed_agree', 0) / nc)) if nc else ' (no replay)',
                     ('; differing fields %s' % dict(df.most_common(8))) if df else ''))
        lerr = {k: v for k, v in e.items() if k.startswith('logged_error:')}
        if lerr:
            print('   logged evaluator blocks with an error (REPLAYED instead): %s' % lerr)
        asrc = collections.Counter(r['arm_src'] for r in rs)
        if set(asrc) != {'SLUG'}:
            mism = [r['window'] for r in rs if r['arm_src'] == 'LOGGED' and r['arm'] != r['arm_slug']]
            print('   arm source: %s%s' % (dict(asrc), ('; logged arm differs from slug in %s' % mism) if mism else ''))
        if a.arms == 'navd':
            bad = [r['window'] + ':' + r['arm_integrity'] for r in rs if r.get('arm_integrity') not in (None, 'OK')]
            h3 = S('h3_avg_down_q')
            print('   guard: steps with sizing.no_avg_down %d | withheld %d trimmed %d cancelled %d | arm integrity %s'
                  % (g.get('steps_with_guard_block', 0), g.get('withheld', 0), g.get('trimmed', 0), g.get('cancelled', 0),
                     'OK' if not bad else bad))
            print('   H3 mirror (averaging-down extending contracts, recovery excluded): %s -> %s (pass <= 0.01; '
                  'informational in C)' % (fmt(h3, 4), ('PASS' if h3 <= D('0.01') else 'FAIL') if A == 'G' else 'n/a'))
        print('   lock-breach mirror (non-recovery fill lowering a guarantee >= $0.01): %d (O6 checker is authoritative)'
              % sum(r['lock_breach_mirror'] for r in rs))
    tot_freed = sum((e[1] for e in settle_events), Z)
    tot_cap = sum((r['capital'] for r in out.values()), Z)
    tot_red = sum((r['redeployed'] for r in out.values()), Z)
    print()
    print('CAPITAL: deployed %s | freed at settlement %s | redeployed from freed capital %s (%.0f%% of deployed)'
          % (fmt(tot_cap), fmt(tot_freed), fmt(tot_red), 100.0 * float(tot_red) / float(tot_cap) if tot_cap else 0))
    pend = [r['window'] for r in out.values() if r['pnl'] is None]
    print('PENDING (not settled): %s' % (pend or 'none'))
    print('EVENTS: %s' % (dict(misc) or 'none'))
    allp = [r['pnl'] for r in out.values() if r['pnl'] is not None]
    print('TOTAL %s: %s over %d settled windows' % ('REALIZED' if a.cash_confirmed else 'SETTLED (not cash-confirmed)',
                                                    fmt(sum(allp, Z)), len(allp)))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('files', nargs='+')
    ap.add_argument('--arms', choices=('navd', 'lockgrow'), default='navd')
    ap.add_argument('--lock-grow', choices=('YES', 'ALTERNATE', 'OFF'), default='YES')
    ap.add_argument('--first')
    ap.add_argument('--last')
    ap.add_argument('--date')
    ap.add_argument('--worktree', default='/home/user/wt-navd')
    ap.add_argument('--no-eval', action='store_true')
    ap.add_argument('--cash-confirmed', action='store_true')
    ap.add_argument('--save-merged')
    ap.add_argument('--json')
    ap.add_argument('--detail', action='store_true')
    a = ap.parse_args(argv)
    rows = load(a.files)
    if a.save_merged:
        with gzip.open(a.save_merged, 'wt') as f:
            for ts, lab, j, e in rows:
                f.write(json.dumps({'timestamp': ts, 'message': e.get('message')}) + '\n')
    Wd, misc, settle_events, AV = run(rows, a)
    out = analyse(Wd, settle_events, AV, a)
    report(out, misc, settle_events, a)
    if a.json:
        def enc(o):
            return str(o) if isinstance(o, D) else o
        json.dump({k: {kk: vv for kk, vv in v.items() if not kk.startswith('_')} for k, v in out.items()},
                  open(a.json, 'w'), default=enc, indent=1)
    return out


if __name__ == '__main__':
    main()
