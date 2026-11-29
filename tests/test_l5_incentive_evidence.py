from decimal import Decimal as D
import pytest
from src.l5_incentive_evidence import Credit, realized_net, required_maker_notional

def test_confirmed_only_and_no_double_count():
    a = Credit("a", "liquidity", D("2"), True)
    assert realized_net(D("-1"), [a, a, Credit("b", "volume", D("9"), False),
        Credit("c", "taker_refund", D("3"), True, True)]) == D("1")

def test_conflicting_payment():
    with pytest.raises(ValueError):
        realized_net(D("0"), [Credit("a", "fill", D("1"), True),
                              Credit("a", "fill", D("2"), True)])

def test_share_includes_own_volume():
    assert required_maker_notional(D("9500"), D(".05")) == D("500")

@pytest.mark.parametrize("share", ["0", "1", "NaN", "-.1"])
def test_invalid_share(share):
    with pytest.raises(ValueError):
        required_maker_notional(D("100"), D(share))
