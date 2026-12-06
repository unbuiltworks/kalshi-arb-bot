"""Tests for the event-driven execution simulator (research code; SIMULATED P&L only)."""
import os
import sys

import pytest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ec_sim as E  # noqa: E402
import ec_run as R  # noqa: E402

CTL_ROOT = os.environ.get('EC_CONTROLLER_ROOT', '')


def test_bucket_burst_and_refill():
    b = E.Bucket(0.0)
    assert b.pay_at(0.0, 3) == 0.0          # burst 4 covers it
    t = b.pay_at(0.0, 3)                    # 1 token left: the request goes now, the rest is debt
    assert t == 0.0 and b.tok == pytest.approx(-2.0)
    t2 = b.pay_at(0.0, 1)                   # must wait until one token is back: (1 - (-2)) / 1.5 = 2 s
    assert t2 == pytest.approx(2.0)
    assert b.wait_for(2.0, 4.0) == pytest.approx(2.0 + 4.0 / 1.5)     # bucket empty at t = 2 after that payment


def test_train_and_test_windows_disjoint():
    tr = {w[0] for w in R.windows('train', os.path.join(R.EVD, 'manifest_test.json'))}
    te = {m['market_slug'] for m in R.json.load(open(os.path.join(R.EVD, 'manifest_test.json')))}
    assert len(te) == 30 and not (tr & te)


@pytest.fixture(scope='module')
def win():
    if not CTL_ROOT or not os.path.isdir(CTL_ROOT):
        pytest.skip('set EC_CONTROLLER_ROOT to a checkout of 8f2cbe6f6')
    W = R.windows('train')
    if not W:
        pytest.skip('PMData parquet not on disk')
    import hbt_benchmark as B
    import pt_core as P
    C, Pm = B.load_policy('controller', CTL_ROOT)
    return P.prepare(W[0]), C, Pm


def test_control_takes_no_event_action(win):
    p, C, Pm = win
    r = E.run_window(p, C, Pm, dict(kind='C'), p_top=0.1244)
    assert r['ev_steps'] == 0 and r['ev_cancels'] == 0 and r['checks'] == 0 and r['sim_error'] == 0


def test_depletion_rule_that_never_fires_is_identical_to_control(win):
    p, C, Pm = win
    c = E.run_window(p, C, Pm, dict(kind='C'), p_top=0.1244)
    e = E.run_window(p, C, Pm, dict(kind='E1', theta=-1.0), p_top=0.1244)
    assert e['fires'] == 0 and e['checks'] > 0
    for k in ('net', 'fills', 'subs', 'cancels', 'requests', 'rejected'):
        assert e[k] == c[k], k


def test_event_steps_respect_debounce_and_limiter(win):
    p, C, Pm = win
    r = E.run_window(p, C, Pm, dict(kind='E3', debounce=1.0), p_top=0.1244)
    assert 0 < r['ev_steps'] <= (E.T_DECIDE_END - E.FIRST_STEP_S) / 1.0
    assert r['requests'] <= 4 + 1.5 * (E.T_END + 5) + 50      # the bucket cannot pay faster than 1.5/s (+ debt)
