import numpy as np
import pandas as pd
import pytest
import microprice_ofi as M


def test_microprice_formula_and_bounds():
    m = M.micro([0.40], [0.42], [30.0], [10.0])
    assert m[0] == pytest.approx((0.40 * 10 + 0.42 * 30) / 40)       # bid-heavy -> toward the ask
    assert 0.40 <= m[0] <= 0.42
    assert M.micro([0.4], [0.42], [0.0], [0.0])[0] == pytest.approx(0.41)


def test_ofi_increments_cks():
    # bid size up at same price (+5), ask size down at same price (+3), then bid price up (new qty 7)
    e = M.ofi_increments([0.40, 0.40, 0.40, 0.41], [10, 15, 15, 7], [0.42, 0.42, 0.42, 0.42], [8, 8, 5, 5])
    assert list(e) == [0, 5, 3, 7]
    t = np.array([0.0, 0.5, 1.0, 1.6])
    assert list(M.trailing_sum(t, e, 1.0)) == [0, 5, 8, 10]
    assert np.isnan(M.asof(t, [1, 2, 3, 4], np.array([-1.0]))[0]) and M.asof(t, [1, 2, 3, 4], np.array([1.2]))[0] == 3


def _planted(n_win, date, seed, signal):
    rng = np.random.default_rng(seed)
    out = []
    for w in range(n_win):
        t = np.arange(0, 300, 1.0)
        bq = rng.uniform(1, 100, len(t))
        aq = rng.uniform(1, 100, len(t))
        imb = bq / (bq + aq)
        mid = 0.5 + np.cumsum(rng.normal(0, 0.002, len(t)))
        mid[1:] += signal * (imb[:-1] - 0.5) * 0.01                     # imbalance leads the next mid
        f = pd.DataFrame(dict(t=t, bb=mid - 0.005, ba=mid + 0.005, bq=bq, aq=aq))
        f = M.add_features(f)
        f['slug'], f['date'], f['up_won'] = '%s-%d' % (date, w), date, bool(mid[-1] > 0.5)
        out.append(f)
    return out


def test_future_mid_oos_detects_planted_signal_and_not_noise():
    tr = M.future_targets(_planted(6, '2026-11-10', 1, 1.0), [1.0, 5.0])
    te = M.future_targets(_planted(6, '2026-11-11', 2, 1.0), [1.0, 5.0])
    r = M.eval_future_mid(tr, te, [1.0])
    assert r['fut_1']['r2_oos_fit'] > 0.05 and r['fut_1']['mae_micro'] < r['fut_1']['mae_mid']
    tr0 = M.future_targets(_planted(6, '2026-11-10', 3, 0.0), [1.0])
    te0 = M.future_targets(_planted(6, '2026-11-11', 4, 0.0), [1.0])
    assert M.eval_future_mid(tr0, te0, [1.0])['fut_1']['r2_oos_fit'] < 0.02
    s = M.eval_settlement(tr, te)
    assert all(v['brier_mid'] >= 0 for v in s.values())


def test_selection_against_random_same_count():
    rng = np.random.default_rng(0)
    n = 400
    sig = rng.normal(0, 1, n)
    won = rng.random(n) < 1 / (1 + np.exp(-2 * sig))
    att = pd.DataFrame(dict(date=np.where(np.arange(n) < 200, '2026-11-10', '2026-11-11'), sig_micro=sig,
                            filled=True, won_side=won, fill_px=0.5, filled_qty=0.1))
    att['pnl'] = att.filled_qty * (att.won_side.astype(float) - att.fill_px)
    att['usd'] = att.filled_qty * att.fill_px
    r = M.eval_selection(att, '2026-11-11', n_random=300)
    assert r['theta0']['net_per_usd'] > r['test_all']['net_per_usd'] and r['theta0']['pct_random_below'] > 0.95
    mk = M.eval_markout(att, '2026-11-11')
    assert mk['sig_micro']['mk_high'] > mk['sig_micro']['mk_low']
