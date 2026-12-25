"""The scripted lane the inventory-first tests run on (offline test double).

`env()` is the harness arm set of tests/test_l5_btc5m_winwin_live_fix2 with
exactly what the mode requires: the selector, the pre-send re-read, the
window order cap (the mode does not run without one from 1 to 4), a
standing envelope that grants NO taker, and the harness set's three
controls of other deciders (dynamic accumulation, adaptive completion and
its loss budget) switched off, because the mode refuses them by name.
Nothing else is changed, masked or stubbed: readiness, the production arm
and every `_place` gate run."""
import json

from src import l5_btc5m_inventory_first as IF
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_winwin_live_fix2 as F

ENVELOPE = "L5_PERSISTENT_ENVELOPE"


def maker_only_envelope(raw):
    doc = json.loads(raw)
    doc["taker_allowed"] = False
    return json.dumps(doc)


def env(**over):
    _pkg, arm = F.package()
    out = {IF.ENV: "ON",
           WW.PARAMS_ENV: json.dumps({"phased": 2, "swing": .05}),
           "L5_BTC5M_PRESEND_BOOK_REFRESH": "ON",
           "L5_BTC5M_MAX_ORDERS_PER_WINDOW": "4",
           "L5_BTC5M_DYNAMIC_ACCUM": "",
           "L5_BTC5M_ADAPTIVE_COMPLETION": "",
           "L5_BTC5M_AC_LOSS_BUDGET_USD": "",
           ENVELOPE: maker_only_envelope(arm[ENVELOPE])}
    out.update(over)
    return out
