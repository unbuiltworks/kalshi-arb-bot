"""Controller loading and the live-equivalent configuration for the BTC5m opening-plan study.

The controller is imported read-only from a checkout (no bytecode written). LIVE is the configuration the
current-build campaigns ran with (R2 + payoff/unified sizing + stop-adding-below-cost + completion pair cost
0.96 + maker recovery + completion-only taker), reconstructed from the arming sets and the release tests'
`live_params`; `validate.py` measures how well it reproduces the logged STEP decisions.
"""
import importlib, os, sys
from decimal import Decimal as D

sys.dont_write_bytecode = True
_LOADED = {}


def load(root):
    """-> controller module of the checkout at root (cached per root)."""
    root = os.path.abspath(root)
    if root in _LOADED:
        return _LOADED[root]
    for k in [k for k in sys.modules if k == 'src' or k.startswith('src.')]:
        del sys.modules[k]
    sys.path.insert(0, root)
    try:
        os.environ['L5_BTC5M_CONTROLLER'] = 'ON'
        C = importlib.import_module('src.l5_btc5m_controller')
    finally:
        sys.path.remove(root)
    for k in [k for k in sys.modules if k == 'src' or k.startswith('src.')]:
        sys.modules['_cls_%d_%s' % (len(_LOADED), k)] = sys.modules.pop(k)
    _LOADED[root] = C
    return C


def live_kw(C):
    return dict(entry_mode=C.STRADDLE, straddle_price=D('0.08'), clip_usd=D('0.05'), hedge_enabled=False,
                reserve_mode='NONE', max_exposure_usd=D('0.40'), straddle_book_relative=True,
                straddle_fill_model_measured=True, straddle_pair_ceiling=D('0.99'),
                straddle_repeat_enabled=True, straddle_max_side_usd=D('0.30'),
                straddle_max_unmatched_usd=D('0.10'), straddle_requote_ticks=2,
                straddle_max_window_loss_usd=D('0.20'), straddle_leg_max_age_s=240.0,
                straddle_ev_waiver=C.EV_WAIVER_TOKEN,
                straddle_payoff_sizing=True, straddle_unified_sizing=True,
                straddle_trajectory_dip_usd=D('0.02'), straddle_trajectory_lock_preserve=True,
                straddle_trajectory_lock_min_usd=D('0.01'), straddle_max_completed_pair_cost=D('0.96'),
                straddle_completion_pair_cost=D('0.96'), straddle_stop_adding_below_cost=True,
                taker_fee_coef=D('0.11'), straddle_recovery_mode='MAKER',
                straddle_recovery_pair_cap_exempt=True)


#: the completion-only crossing grant every live campaign ran with (behaviour-probe PAYOFF_AWARE_BOUNDED,
#: L5_BTC5M_TAKER_COMPLETION=YES, max $0.10, fee floor 0.11, margin 0.01, slippage 1 tick). The executor's
#: own taker gate is emulated in cls.py. Not part of live_kw, so the pre-registered opening-plan runs are
#: unchanged; pass **TAKER_KW to include it.
TAKER_KW = dict(completion_cross_enabled=True, taker_completion_only=True,
                completion_cross_slippage_ticks=1, completion_cross_min_margin=D('0.01'))


def params(C, **over):
    kw = live_kw(C)
    kw.update(over)
    return C.Params(**kw)
