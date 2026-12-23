"""Read-only settled fills. Timestamps are terminal order events, not a
sequence of all partial fills. Session reports selected by UTC log date,
except Patient which uses only its 24 market starts. Different releases.
No future fill, reward, opening recovery or permission inferred.
"""
import json
from decimal import Decimal as D
from pathlib import Path

import pytest
from analysis.l5.btc5m.bosona.contribution import audit, contribution

DATA = Path(__file__).parent / "fixtures" / "l5_bosona_settled_subset_20261222.json"


def source():
    return json.loads(DATA.read_text())


@pytest.mark.parametrize("patient,n,skips,strands,orders,fee,opening,paired,residual,final,change", [
    (True, 24, 0, 0, 121, ".03", ".70", ".4526", "-.1284", "1.0242", ".3242"),
    (False, 161, 120, 8, 100, ".10", "1.0842", ".1166", "-.0341", "-.6433", "-.0375"),
])
def test_settled_attribution(patient, n, skips, strands, orders, fee, opening, paired, residual, final, change):
    rows = audit(r for r in source() if r["w"].startswith("2026-12-16") == patient)
    def total(key):
        return sum(x.get(key, 0) for x in rows.values())
    assert len(rows) == n
    assert sum(r["status"] == "NO_FILL" for r in rows.values()) == skips
    assert sum(r["status"] == "ONE_SIDE" for r in rows.values()) == strands
    assert sum(r["status"] == "BALANCED_ONCE" for r in rows.values()) == n-skips-strands
    assert total("fills") == (169 if patient else 176)
    assert total("fees") == D(fee)
    assert total("first") == D(opening)
    assert total("later_matched") == D(paired)
    assert total("later_residual") == D(residual)
    assert total("later") == D(paired) + D(residual)
    assert total("later_orders") == total("later_makers") == orders
    assert total("net") == D(final)
    assert total("floor_change") == D(change)
    assert total("observed") == (93 if patient else 81)
    assert total("below_half") == 0
    independent_of_best = total("later") - max(r.get("later", 0) for r in rows.values())
    assert independent_of_best == D(".1798" if patient else "-.0279")


def test_1450_one_residual_explains_most_of_the_gain():
    row = audit(source())["2026-12-22-1450z"]
    assert row["first"] == D(".055")
    assert row["later_matched"] == D(".0024")
    assert row["later_residual"] == D(".108")
    assert row["up"] == D(".0454")
    assert row["down"] == row["net"] == D(".1654")


def test_reject_duplicates_bad_fee_and_unsettled():
    row = next(r for r in source() if r["fills"])
    with pytest.raises(ValueError):
        audit([row, row])
    for key, value in [("fee", ".71"), ("v", None), ("c", ".22")]:
        with pytest.raises(ValueError):
            contribution(dict(row, **{key: value}))
    row["fills"][0][4] = None
    with pytest.raises(ValueError):
        contribution(row)


def test_same_time_fills_do_not_invent_a_balance_between_orders():
    row = dict(w="example", c=".65", fee=".01", v=["1", "1", ".5", ".66", ".34"],
               fills=[["2026-12-22T00:00:00Z","UP",".5",".40","0",True],
                      ["2026-12-22T00:00:01.00Z","DOWN",".5",".50",".01",False],
                      ["2026-12-22T00:00:01Z","UP",".5",".40","0",True]])
    assert contribution(row)["status"] == "NEVER_EQUAL"
