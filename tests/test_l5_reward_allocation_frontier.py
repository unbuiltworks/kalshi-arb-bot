from dataclasses import replace
from decimal import Decimal as D

import pytest

from src.l5_reward_allocation_frontier import (
    Candidate, frontier, payout_lower, portfolio_net, portfolio_reward,
    reward_lower)

A = Candidate("sports:1", D(2), D(1), D(10), D(2), D(8), D("-.5"), True,
              "sports", "2026-11-30")
B = replace(A, program_period="crypto:1", family="crypto")


def small(pp, fam, payout, date="2026-11-30", net="0", cap="1", loss="1"):
    # pool 10, own s, competing 10-s  ->  payout = s
    return Candidate(pp, D(cap), D(loss), D(10), D(payout),
                     D(10) - D(payout), D(net), True, fam, date)


def test_floor_alone():
    assert reward_lower(A) == D(2)
    assert reward_lower(replace(A, own_score_lower=D(1))) == 0
    assert reward_lower(replace(A, verified=False)) == 0
    assert reward_lower(replace(A, reward_date="")) == 0


def test_concurrent():
    cap, risk, net, chosen = frontier([A, B], D(4), D(2))
    assert (cap, risk, net) == (D(4), D(2), D(3))
    assert len(chosen) == 2


def test_shared_program():
    assert len(frontier([A, replace(A, capital=D(3))], D(10), D(10))[3]) == 1


def test_risk():
    assert len(frontier([A, B], D(10), D(1))[3]) == 1


def test_capital():
    assert len(frontier([A, B], D(2), D(10))[3]) == 1


def test_negative_net():
    assert not frontier([replace(A, trading_net_lower=D(-3))],
                        D(10), D(10))[3]


def test_two_sub_floor_rows_on_one_date_clear_together():
    x, y = small("s:1", "sports", "0.70"), small("s:2", "sports", "0.70")
    assert reward_lower(x) == 0 and reward_lower(y) == 0
    assert portfolio_reward((x, y)) == D("1.40")
    cap, risk, net, chosen = frontier([x, y], D(10), D(10))
    assert net == D("1.40") and len(chosen) == 2


def test_date_total_inside_the_buffer_does_not_count():
    x, y = small("s:1", "sports", "0.60"), small("s:2", "sports", "0.60")
    assert portfolio_reward((x, y)) == 0          # 1.20 < 1.25
    assert frontier([x, y], D(10), D(10))[3] == ()


def test_dates_do_not_pool():
    x = small("s:1", "sports", "0.70")
    y = small("s:2", "sports", "0.70", date="2026-12-01")
    assert portfolio_reward((x, y)) == 0


def test_sports_and_crypto_do_not_pool():
    x, y = small("s:1", "sports", "0.70"), small("c:1", "crypto", "0.70")
    assert portfolio_reward((x, y)) == 0
    assert frontier([x, y], D(10), D(10))[3] == ()


def test_families_are_summed_only_when_each_clears():
    s1, s2 = small("s:1", "sports", "0.70"), small("s:2", "sports", "0.70")
    c1 = small("c:1", "crypto", "0.42")           # shared-basis crypto row
    assert portfolio_reward((s1, s2, c1)) == D("1.40")
    c2 = small("c:2", "crypto", "1.27")
    assert portfolio_reward((s1, s2, c2)) == D("2.67")


def test_a_losing_leg_is_kept_only_if_the_pair_is_better():
    x = small("s:1", "sports", "0.70", net="-0.10")
    y = small("s:2", "sports", "0.70", net="-0.10")
    assert frontier([x], D(10), D(10))[3] == ()   # alone: 0 - 0.10
    cap, risk, net, chosen = frontier([x, y], D(10), D(10))
    assert net == D("1.20") and len(chosen) == 2
    z = replace(y, trading_net_lower=D("-1.50"))  # pair nets -0.20
    assert frontier([x, z], D(10), D(10))[3] == ()


def test_limits_bind_on_the_whole_combination():
    x, y = small("s:1", "sports", "0.70"), small("s:2", "sports", "0.70")
    assert frontier([x, y], D(10), D("1.5"))[3] == ()   # one alone earns 0
    assert frontier([x, y], D("1.5"), D(10))[3] == ()


def test_empty_set_and_ties_prefer_less_risk():
    assert frontier([], D(1), D(1)) == (D(0), D(0), D(0), ())
    hi = replace(A, program_period="s:9", worst_loss=D(3))
    assert frontier([hi, replace(A, capital=D(2))], D(2), D(10))[1] == D(1)


def test_brute_force_agreement():
    import itertools
    import random
    rng = random.Random(7)
    for _ in range(60):
        cands = []
        for g in range(4):
            for a in range(rng.randint(1, 2)):
                cands.append(small(
                    "p:%d" % g, rng.choice(["sports", "crypto"]),
                    rng.choice(["0.30", "0.70", "1.40"]),
                    date=rng.choice(["d1", "d2"]),
                    net=rng.choice(["-0.40", "-0.05", "0.10"]),
                    cap=rng.choice(["1", "2"]), loss=rng.choice(["1", "3"])))
        capl, lossl = D(rng.choice([3, 5, 9])), D(rng.choice([2, 4, 9]))
        best = D(0)
        for r in range(len(cands) + 1):
            for combo in itertools.combinations(cands, r):
                if len({c.program_period for c in combo}) != len(combo):
                    continue
                if (sum(c.capital for c in combo) > capl
                        or sum(c.worst_loss for c in combo) > lossl):
                    continue
                best = max(best, portfolio_net(combo))
        assert frontier(cands, capl, lossl)[2] == best


def test_invalid_inputs():
    with pytest.raises(ValueError):
        payout_lower(replace(A, pool=D("NaN")))
    with pytest.raises(ValueError):
        frontier([replace(A, capital=D(-1))], D(1), D(1))
    with pytest.raises(ValueError):
        frontier([A], D(-1), D(1))


def test_direct_portfolio_rejects_duplicate_pool():
    x = small("s:1", "sports", "0.70")
    with pytest.raises(ValueError, match="duplicate reward pool"):
        portfolio_reward((x, replace(x, capital=D(2))))
    with pytest.raises(ValueError, match="duplicate reward pool"):
        portfolio_net((x, x))
    assert frontier([x, x], D(10), D(10))[3] == ()
