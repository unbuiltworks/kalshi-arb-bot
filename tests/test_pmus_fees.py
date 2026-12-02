"""The one documented PMUS taker-fee function (src/pmus_fees.py).

Sources: the captured venue page
data/pmus_crypto_rewards_20261128/venue_docs/fees.md (formula, 99-row
100-lot table, banker's rounding, per-fill order cap, API flat 0.0695 and
the 70% API taker-rebate program from 2026-11-21).
"""
import datetime as dt
import re
from decimal import Decimal as D
from pathlib import Path

import pytest

from src import pmus_fees as F

DOC = Path("data/pmus_crypto_rewards_20261128/venue_docs/fees.md")
NOW = dt.datetime(2026, 12, 2, 12, 0, tzinfo=dt.timezone.utc)


def _standard_table():
    """The 'Standard Fee Schedule by Price' rows: (price, taker 100-lot)."""
    text = DOC.read_text()
    start = text.index("### Standard Fee Schedule by Price")
    end = text.index("### Standard Fee Rules")
    rows = re.findall(r"^\| \\\$(0\.\d\d?) \| \\\$\d+ \| \\\$(\d+\.\d\d) \|",
                      text[start:end], flags=re.M)
    return [(D(p), D(t)) for p, t in rows]


def test_all_99_published_taker_rows_reproduce():
    rows = _standard_table()
    assert len(rows) == 99
    for p, taker in rows:
        assert F.taker_fee_charge(p, D(100), when=NOW) == taker, p


@pytest.mark.parametrize("p,c,want", [
    ("0.10", "100", "0.63"),     # doc example 1
    ("0.65", "100", "1.58"),     # doc example 2
    ("0.30", "100", "1.46"),     # doc example 3
    ("0.90", "100", "0.63"),     # doc example 4
    ("0.50", "100", "1.74"),     # doc example 5
    ("0.50", "10", "0.17"),      # 0.17375
    ("0.40", "1", "0.02"),       # 0.01668
    ("0.20", "1", "0.01"),       # 0.01112
    ("0.05", "1", "0.00"),       # 0.0033 -> rounds to nothing
    ("0.50", "0.2", "0.00"),     # a 0.2 clip at the dearest price
    ("0.50", "0.28", "0.00"),    # 0.004865
    ("0.50", "0.29", "0.01"),    # 0.0050388
    ("0.99", "5", "0.00"),       # 0.00344
])
def test_per_fill_charge_values(p, c, want):
    assert F.taker_fee_charge(D(p), D(c), when=NOW) == D(want)


def test_rounding_is_half_to_even_never_up():
    th = D("0.08")                     # 0.08 * C * 0.25 is exact here
    assert F.taker_fee_charge(D("0.5"), D("0.25"), theta=th) == D("0.00")
    assert F.taker_fee_charge(D("0.5"), D("0.75"), theta=th) == D("0.02")
    assert F.taker_fee_charge(D("0.5"), D("1.25"), theta=th) == D("0.02")
    assert F.taker_fee_charge(D("0.5"), D("1.75"), theta=th) == D("0.04")
    # never rounded up: 0.0144 is charged 0.01
    assert F.taker_fee_charge(D("0.6"), D("1"), theta=D("0.06")) == D("0.01")


def test_unrounded_per_contract_value_is_kept_for_bounds():
    assert F.taker_fee(D("0.5"), D(1), when=NOW) == D("0.0174")
    assert F.taker_fee(D("0.5"), D(1), when=NOW, cents=True) == D("0.02")


def test_order_cap_reduces_never_increases():
    th = D("0.08")
    # two fills of 0.006 exact each: each rounds to 0.01, but the order's
    # cumulative exact 0.012 rounds to 0.01, so the second is charged 0
    q = D("0.3")                         # 0.08 * 0.3 * 0.25 = 0.006
    assert F.taker_fee_order([(D("0.5"), q), (D("0.5"), q)], theta=th) == \
        [D("0.01"), D("0.00")]
    # many tiny fills stay at zero even though their sum would not
    tiny = [(D("0.5"), D("0.2"))] * 5
    assert F.taker_fee_order(tiny, when=NOW) == [D(0)] * 5
    # one fill: identical to the per-fill charge and the order total
    one = F.taker_fee_order([(D("0.37"), D("7"))], when=NOW)
    assert one == [F.taker_fee_charge(D("0.37"), D("7"), when=NOW)]
    assert F.taker_fee_order_total(D("0.37"), D("7"), when=NOW) == one[0]
    # the order total bounds any split of the same order
    split = F.taker_fee_order([(D("0.37"), D("3")), (D("0.37"), D("4"))],
                              when=NOW)
    assert sum(split) <= F.taker_fee_order_total(D("0.37"), D("7"), when=NOW)


def test_coefficient_timeline():
    u = dt.timezone.utc
    assert F.taker_theta(dt.datetime(2026, 9, 1, tzinfo=u)) == D("0.06")
    assert F.taker_theta(dt.datetime(2026, 10, 1, tzinfo=u)) == D("0.0695")
    assert F.taker_theta(dt.datetime(2026, 11, 15, tzinfo=u)) == D("0.095")
    assert F.taker_theta(dt.datetime(2026, 11, 21, 5, 0, tzinfo=u)) == \
        D("0.095")
    assert F.taker_theta(F.API_FLAT_FROM_UTC) == D("0.0695")
    assert F.taker_theta(NOW) == D("0.0695")
    assert F.taker_theta(dt.datetime(2027, 2, 1, tzinfo=u)) == D("0.0695")


def test_api_taker_rebate_is_terms_only_and_never_netted():
    assert F.api_taker_rebate_pct(NOW) == D("0.70")
    assert F.api_taker_rebate_pct(dt.datetime(2026, 11, 20,
                                              tzinfo=dt.timezone.utc)) == 0
    assert F.api_taker_rebate_pct(dt.datetime(2027, 1, 2,
                                              tzinfo=dt.timezone.utc)) == 0
    # the charge is the gross charge whatever the program says
    assert F.taker_fee_charge(D("0.5"), D("100"), when=NOW) == D("1.74")
    prov = F.provenance(NOW)
    assert prov["api_taker_rebate_counted"] is False
