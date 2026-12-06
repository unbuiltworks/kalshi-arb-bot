"""AMENDMENT A1 to the v2 data-set (b) evaluation: settlement of PMData windows whose final book is ONE-SIDED.

Why: hbt_benchmark.infer_settlement needs a TWO-SIDED mid in the last 10 s; on all 40 PMData BTC5m 2026-11-08..14
windows the books turn one-sided before the close (adapter one_sided_rows > 0 in 40/40), so every window came out
AMBIGUOUS_NO_FINAL_BOOK and data set (b) had 0 evaluable windows. Declared and committed BEFORE any arm P&L on
these windows is computed; v2_sim.py and v2_pmdata_eval.py are unchanged (this file only replaces the
settlement function they call). Labels stay INFERRED (not venue-confirmed).

Rule, per window (UP / long view):
  1. final book = the last applied OPEN book with exchange time in [end - 10 s, end + 60 s] (as before) that has
     at least one side; reference r = mid if two-sided, else the best bid if only bids, else the best ask if only
     asks. No such book -> AMBIGUOUS_NO_FINAL_BOOK.
  2. last trades = quantity-weighted price of the window's trades with exchange time in [end - 30 s, end]
     (none -> no check).
  3. Up iff r >= 0.85 and (no last trades or their VWAP >= 0.50); Down iff r <= 0.15 and (no last trades or VWAP
     <= 0.50); r in (0.15, 0.85) -> AMBIGUOUS_FINAL_REF_<r>; book and trades disagree -> AMBIGUOUS_CONFLICT.
     AMBIGUOUS windows stay excluded from P&L and are counted.
usage: python3 -I v2_pmdata_settle.py CONTROLLER_TREE MODEL.json --dir data/pmdata --json OUT.json [--seeds 5]
"""
import os
import sys

import numpy as np

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import v2_pmdata_eval as E  # noqa: E402

HB, A = E.HB, E.A
T_END = 300
UP_REF, DOWN_REF, TRADE_SPLIT = 0.85, 0.15, 0.50
_TRADES = {}


def last_trades_vwap(trades, start_ns):
    if trades is None or len(trades) == 0:
        return None
    ts = A._ns(trades['timestamp'])
    m = (ts >= start_ns + (T_END - 30) * A.NS) & (ts <= start_ns + T_END * A.NS)
    q = trades['quantity'].to_numpy(float)[m]
    if q.sum() < 0.01:
        return None
    return float((trades['price'].to_numpy(float)[m] * q).sum() / q.sum())


def infer_settlement_a1(path, start_ns):
    lo, hi = start_ns + (T_END - 10) * A.NS, start_ns + (T_END + 60) * A.NS
    i = path.at(hi)
    while i is not None and i >= 0 and path.t[i] >= lo and not (
            np.isfinite(path.bb[i]) or np.isfinite(path.ba[i])):
        i -= 1
    if i is None or i < 0 or path.t[i] < lo:
        return None, 'AMBIGUOUS_NO_FINAL_BOOK'
    bb, ba = path.bb[i], path.ba[i]
    two = np.isfinite(bb) and np.isfinite(ba)
    r = (bb + ba) / 2 if two else (bb if np.isfinite(bb) else ba)
    v = _TRADES.get(start_ns)
    lab = 'INFERRED_FINAL_BOOK' if two else 'INFERRED_FINAL_BOOK_ONE_SIDED'
    if r >= UP_REF:
        return (True, lab) if v is None or v >= TRADE_SPLIT else (None, 'AMBIGUOUS_CONFLICT')
    if r <= DOWN_REF:
        return (False, lab) if v is None or v <= TRADE_SPLIT else (None, 'AMBIGUOUS_CONFLICT')
    return None, 'AMBIGUOUS_FINAL_REF_%.2f' % r


def main():
    root = sys.argv[sys.argv.index('--dir') + 1] if '--dir' in sys.argv else 'data/pmdata'
    for slug, _l2, tr, _ in HB.pmdata_windows(root):
        _TRADES[E.window_start_ns(slug)] = last_trades_vwap(tr, E.window_start_ns(slug))
    HB.infer_settlement = infer_settlement_a1
    E.main()


if __name__ == '__main__':
    main()
