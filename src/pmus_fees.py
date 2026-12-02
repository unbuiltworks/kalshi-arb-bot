"""The PMUS fee schedule, once, with provenance and an effective date.

WHY A MODULE AND NOT A CONSTANT. `0.06` was the taker coefficient, and it was
copied into eight places. PMUS republished the schedule effective 12 AM ET on
Thursday 2026-09-17 with the taker coefficient at **0.0695** -- 15.8% higher --
and every one of those copies kept the old number. On the execution path that
is not a cosmetic error: the fee-safe complement bound is derived from the
taker fee, so understating it LOOSENS a risk bound. A number that decides
whether an order is safe belongs in one place that says where it came from.

WHY IT IS EFFECTIVE-DATED RATHER THAN SIMPLY UPDATED. Analyses of fills from
before 2026-09-17 are CORRECT at 0.06, and silently re-rating them at 0.0695
would corrupt evidence that was right when it was recorded. So the schedule is
a function of time: ask it what applied at an instant, and the execution path
asks it about now.

PROVENANCE, and how strong it is. `docs.polymarket.us/fees` publishes both the
formula and a 99-row price table of what a 100-lot taker pays and a 100-lot
maker receives at every price from $0.01 to $0.99. All 99 rows reproduce
EXACTLY from theta = 0.0695 / 0.0125 with banker's rounding to the cent
(`tests/test_pmus_fees.py` checks every TAKER row against the page as
captured 2026-11-28 in data/pmus_crypto_rewards_20261128/venue_docs/fees.md;
that capture's maker column is the tiered 0.0104, see the 2026-12-02 note
below -- the JSON table this note once cited is not in the repository).
That is a far stronger
confirmation than reading a headline number, and it pins the rounding rule as
well as the coefficients.

THE MAKER REBATE IS A CREDIT, NOT A NEGATIVE FEE TO NET AGAINST EDGE. It is
returned here as a positive number by `maker_rebate`, and this module never
subtracts it from a cost. Strategy selection and pre-rebate P&L exclude it; an
accrual becomes income only when the venue credits it.

THE TAKER REBATE IS NOT OURS. Tiers start at $250,000 of prior-calendar-month
taker volume. `taker_rebate_pct` exists so the tier table is written down
rather than remembered, and it returns 0 for any volume below the first tier,
which is where this account is.

2026-12-02 UPDATE -- THE API TAKER SCHEDULE IS A TIMELINE, NOT A CONSTANT.
`docs.polymarket.us/fees` (captured 2026-11-28 in
`data/pmus_crypto_rewards_20261128/venue_docs/fees.md`) states that from
12:01 AM ET Saturday 2026-11-21 every taker trade placed through the API is
charged the flat coefficient 0.0695 "no matter your recent volume", with a 70%
API taker rebate (paid weekly, program through 2026-12-31). Between the
2026-11-14 republication and that date takers were tiered by trailing 30-day
taker volume; this account was at the bottom tier. The bot's own taker exits
of 2026-11-14/15 (184 venue-reported fills, 212.85 contracts) sum to $4.45 at
0.095 and $3.89 at 0.0695 under per-fill banker's rounding, against $4.36 the
venue actually charged (ACCOUNT_AUDIT `5_fees_charged_usd`): the account-level
total is consistent with a coefficient of roughly 0.085-0.095 and rules out
0.0695 and round-up for that window. See
`analysis/l5/sports/TAKER_FEES_AND_SHADOW_DECISION_20261202.md`.

ROUNDING, as the venue publishes it: every fill is charged its banker's-
rounded fee to the cent, adjusted so that an order's fills never total more
than the banker's rounding of the order's cumulative exact fee (the
adjustment only ever reduces a charge). Small fills can therefore be charged
$0.00. `taker_fee_charge` is the per-fill charge and `taker_fee_order` the
whole-order rule; `taker_fee(..., cents=False)` stays the unrounded
per-contract value for bounds.

MAKER REBATE, FLAGGED NOT CHANGED: the captured page tiers the maker rebate
by maker volume (Tier 1, below $10M: none; Tier 4: 0.0104) and the account
audit shows $0 credited on our fills. `maker_rebate` still uses 0.0125; no
decision nets it, and changing it is a separate decision.

THE 70% API TAKER REBATE IS PROGRAM TERMS, NOT INCOME. `api_taker_rebate_pct`
writes the published terms down; nothing in this module nets it against a
fee, and no decision may count it before the venue has credited it.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal as D, ROUND_HALF_EVEN
from typing import Optional, Tuple

SOURCE = "https://docs.polymarket.us/fees"

#: 12 AM ET, Thursday 2026-09-17. ET was UTC-4 (EDT) on that date.
THETA_CHANGE_UTC = dt.datetime(2026, 9, 17, 4, 0, tzinfo=dt.timezone.utc)

#: (taker theta, maker-rebate theta) before and from that instant. The maker
#: coefficient did not move; only the taker one did.
THETA_BEFORE: Tuple[D, D] = (D("0.06"), D("0.0125"))
THETA_FROM: Tuple[D, D] = (D("0.0695"), D("0.0125"))

#: The 2026-11-14 republication: taker coefficient tiered by trailing 30-day
#: taker volume, bottom tier 0.095 (the coefficient the bot was configured
#: with). DATE from the repository's own note of the change; the HOUR is
#: ASSUMED (12 AM ET = 05:00Z). Account evidence: see the module docstring.
TIERED_FROM_UTC = dt.datetime(2026, 11, 14, 5, 0, tzinfo=dt.timezone.utc)
TIERED_TAKER_THETA = D("0.095")

#: 12:01 AM ET Saturday 2026-11-21 (EST, UTC-5): flat API taker coefficient
#: and the API taker-rebate program (documented; captured 2026-11-28).
API_FLAT_FROM_UTC = dt.datetime(2026, 11, 21, 5, 1, tzinfo=dt.timezone.utc)
API_FLAT_TAKER_THETA = D("0.0695")
#: the program "runs through December 31, 2026" (ET)
API_REBATE_UNTIL_UTC = dt.datetime(2027, 1, 1, 5, 0, tzinfo=dt.timezone.utc)
API_TAKER_REBATE_PCT = D("0.70")

#: prices the venue will accept, and the published domain of the formula
MIN_PRICE, MAX_PRICE = D("0.01"), D("0.99")

#: prior-calendar-month TAKER notional -> share of the taker fee rebated
TAKER_REBATE_TIERS = ((D("10000000"), D("0.50")),
                      (D("1000000"), D("0.25")),
                      (D("250000"), D("0.10")))

CENT = D("0.01")


def _at(when: Optional[dt.datetime]) -> dt.datetime:
    if when is None:
        return dt.datetime.now(dt.timezone.utc)
    if when.tzinfo is None:
        return when.replace(tzinfo=dt.timezone.utc)
    return when


def thetas(when: Optional[dt.datetime] = None) -> Tuple[D, D]:
    """(taker, maker) coefficients in force at `when` for THIS account's API
    orders; now by default. The maker value is the module's historical
    rebate coefficient and is unchanged here (see the analysis note)."""
    t = _at(when)
    if t < THETA_CHANGE_UTC:
        return THETA_BEFORE
    if TIERED_FROM_UTC <= t < API_FLAT_FROM_UTC:
        return (TIERED_TAKER_THETA, THETA_FROM[1])
    return THETA_FROM


def taker_theta(when: Optional[dt.datetime] = None) -> D:
    return thetas(when)[0]


def maker_theta(when: Optional[dt.datetime] = None) -> D:
    return thetas(when)[1]


def _fee(theta: D, contracts: D, price: D, *, cents: bool) -> D:
    """theta * C * p * (1 - p).

    `cents=True` applies the venue's own presentation rule -- banker's
    rounding to the cent -- and is what reconciles against a statement.
    `cents=False` keeps four decimals and is what a per-contract bound wants,
    because rounding a one-contract fee to the cent would quantise a $0.0017
    charge to $0.00 and make a bound look safer than it is.
    """
    raw = theta * D(str(contracts)) * D(str(price)) * (D(1) - D(str(price)))
    if cents:
        return raw.quantize(CENT, rounding=ROUND_HALF_EVEN)
    return raw.quantize(D("0.0001"), rounding=ROUND_HALF_EVEN)


def taker_fee(price: D, contracts: D = D(1), *,
              when: Optional[dt.datetime] = None, cents: bool = False) -> D:
    """What a taker PAYS. Positive."""
    return _fee(taker_theta(when), contracts, price, cents=cents)


def taker_fee_charge(price: D, contracts: D, *,
                     when: Optional[dt.datetime] = None,
                     theta: Optional[D] = None) -> D:
    """What the venue CHARGES for ONE fill: theta * C * p * (1 - p),
    banker's-rounded to the cent. Can be $0.00 for a small fill.

    `theta` overrides the schedule (an explicit operator setting); by
    default the coefficient in force at `when` is used."""
    th = taker_theta(when) if theta is None else D(str(theta))
    return _fee(th, contracts, price, cents=True)


def taker_fee_order(fills, *, when: Optional[dt.datetime] = None,
                    theta: Optional[D] = None) -> list:
    """Per-fill charges for ONE aggressive order that filled as `fills`
    [(price, contracts), ...], in fill order, under the published rule:
    each fill is charged its banker's-rounded fee, reduced where needed so
    the running total never exceeds the banker's rounding of the
    cumulative exact fee. Returns the list of per-fill charges."""
    th = taker_theta(when) if theta is None else D(str(theta))
    out, paid, exact = [], D(0), D(0)
    for px, qty in fills:
        exact += th * D(str(qty)) * D(str(px)) * (D(1) - D(str(px)))
        cap = exact.quantize(CENT, rounding=ROUND_HALF_EVEN)
        own = _fee(th, qty, px, cents=True)
        charge = max(D(0), min(own, cap - paid)).quantize(CENT)
        out.append(charge)
        paid += charge
    return out


def taker_fee_order_total(price: D, contracts: D, *,
                          when: Optional[dt.datetime] = None,
                          theta: Optional[D] = None) -> D:
    """The most an order of `contracts` at one price can be charged in
    total, however it is split into fills: the banker's rounding of its
    exact fee (equal to the charge when it fills in one piece)."""
    return taker_fee_charge(price, contracts, when=when, theta=theta)


def api_taker_rebate_pct(when: Optional[dt.datetime] = None) -> D:
    """PUBLISHED TERMS of the API taker-rebate program (70% of API taker
    fees on straight trades, paid weekly, 2026-11-21 .. 2026-12-31 ET).
    Never subtract this from a fee in a decision: a rebate is income only
    once the venue has credited it to this account."""
    t = _at(when)
    if API_FLAT_FROM_UTC <= t < API_REBATE_UNTIL_UTC:
        return API_TAKER_REBATE_PCT
    return D("0")


def maker_rebate(price: D, contracts: D = D(1), *,
                 when: Optional[dt.datetime] = None,
                 cents: bool = False) -> D:
    """What a maker RECEIVES, credited at the point of trade. Positive.

    NEVER net this against a cost to make an action look affordable. It is
    reported on its own line and it is income only once credited.
    """
    return _fee(maker_theta(when), contracts, price, cents=cents)


def taker_rebate_pct(prior_month_taker_notional_usd: D) -> D:
    """Share of the taker fee rebated, from the published tier table.

    Returns 0 below the first tier. This account is below the first tier, so
    every economics figure in this programme carries 0 here.
    """
    v = D(str(prior_month_taker_notional_usd))
    for floor, pct in TAKER_REBATE_TIERS:
        if v >= floor:
            return pct
    return D("0")


def provenance(when: Optional[dt.datetime] = None) -> dict:
    t, m = thetas(when)
    return {
        "source": SOURCE,
        "formula": "fee = theta * C * p * (1 - p)",
        "taker_theta": str(t),
        "maker_rebate_theta": str(m),
        "maker_rebate_timing": "applied at the point of trade",
        "rounding": "banker's rounding to the cent, as published",
        "effective_change_utc": THETA_CHANGE_UTC.isoformat(),
        "effective_change_label": "12 AM ET, Thursday September 17, 2026",
        "taker_rebate_available_to_this_account": False,
        "taker_rebate_reason": ("tiers start at $250,000 of prior-calendar-"
                                "month taker notional; this account is below "
                                "the first tier, so it is counted at zero"),
        "verified_against": ("all 99 published price rows reproduce exactly; "
                             "see tests/test_pmus_fees.py"),
        "per_fill_rule": ("each fill banker's-rounded; an order's fills "
                          "never total more than the banker's rounding of "
                          "its cumulative exact fee; small fills can be "
                          "$0.00"),
        "api_taker_rebate_terms_pct": str(api_taker_rebate_pct(when)),
        "api_taker_rebate_counted": False,
    }
