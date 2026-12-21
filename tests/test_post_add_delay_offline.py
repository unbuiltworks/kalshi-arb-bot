"""Controls for research/post_add_delay.py (offline)."""
from research.post_add_delay import PostAddDelay

EQ, ADD, ADD2 = {"UP": "0.5", "DOWN": "0.5"}, {"UP": "0.62", "DOWN": "0.5"}, {"UP": "0.74", "DOWN": "0.5"}
DONE = {"UP": "0.62", "DOWN": "0.62"}


def test_no_wait_before_any_fill_and_no_wait_from_the_first_observation():
    d = PostAddDelay(4)
    assert d.observe(30, EQ) and d.observe(35, EQ)
    d = PostAddDelay(4)
    assert d.observe(30, ADD)          # holdings already unequal when first seen: no fill was observed


def test_first_eligible_decision_is_the_first_one_at_least_four_seconds_later():
    d = PostAddDelay(4)
    d.observe(40, EQ)
    assert not d.observe(41.3, ADD)
    assert not d.observe(45, ADD)      # 3.7 s
    assert d.observe(50, ADD)          # 8.7 s: the first decision at or after 4 s
    assert d.waits == [[41.3, 50.0]]
    assert d.observe(55, ADD)          # stays eligible


def test_duplicate_observation_of_the_same_holdings_does_not_restart_the_wait():
    d = PostAddDelay(4)
    d.observe(40, EQ)
    assert not d.observe(41, ADD) and not d.observe(41, ADD) and not d.observe(44.9, ADD)
    assert d.observe(45, ADD) and len(d.waits) == 1


def test_another_fill_during_the_wait_restarts_it_and_a_complement_fill_ends_it():
    d = PostAddDelay(4)
    d.observe(40, EQ)
    assert not d.observe(41, ADD)
    assert not d.observe(44, ADD2)     # second add fill during the wait
    assert not d.observe(47.9, ADD2)
    assert d.observe(48, ADD2)
    d = PostAddDelay(4)
    d.observe(40, EQ)
    assert not d.observe(41, ADD)
    assert d.observe(42, DONE)         # complement (a resting order) filled during the wait: equal again


def test_wait_that_outlives_the_window_never_becomes_eligible():
    d = PostAddDelay(4)
    d.observe(264, EQ)
    assert not d.observe(268, ADD)
    assert not d.observe(270, ADD)     # the caller's cutoffs still apply; the gate adds no permission
    assert d.waits == [[268.0, None]]
