"""Pins analysis/l5/btc5m/winwin_inventory/COMPLETION_TARGET.md (DESCRIPTIVE / SIMULATED, analysis only) and checks
the census mechanics and that the replay varies only an existing, admitted parameter. Regenerate: L5_WWC_WRITE=1."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent / "analysis" / "l5" / "btc5m" / "winwin_inventory"
sys.path.insert(0, str(HERE))
DOC = HERE / "COMPLETION_TARGET.md"


def test_taker_fee_rounds_up_to_the_cent_per_order():
    import completion_target as CT
    #: 0.11 x 0.25 x 0.50 x 0.50 = 0.6875c -> 1c an order -> 4c a share
    assert CT.fee_per_share(50, 0.25) == 4.0
    #: 0.11 x 0.50 x 0.50 x 0.50 = 1.375c -> 2c an order -> 4c a share
    assert CT.fee_per_share(50, 0.50) == 4.0
    assert CT.fee_per_share(10, 0.25) == 4.0 and CT.fee_per_share(50, 1.0) == 3.0


def test_schedule_segments():
    import completion_target as CT
    assert CT.steps(None, 98, 50.0) == [(50.0, 300.0, 98)]
    assert CT.steps("S_30_60", 96, 50.0) == [(50.0, 80.0, 96), (80.0, 110.0, 98), (110.0, 300.0, 100)]
    assert CT.steps("S_CLOSE", 96, 200.0) == [(200.0, 240.0, 98), (240.0, 300.0, 100)]
    assert CT.steps("S_10", 96, 295.0) == [(295.0, 300.0, 96)]


def test_replay_variants_are_admitted_values_of_an_existing_parameter():
    from src import l5_btc5m_maker_hybrid as MH
    lo, hi = MH._DECS["completion_ceiling"][:2]
    import completion_replay as CR
    for v in CR.CEILINGS.values():
        assert lo <= MH.D(v) <= hi
        assert json.loads(CR.mh_params(v))["pair_ceiling"] == "0.96"
    assert MH.CYCLE_TAKER_HARD_CEILING == MH.D("0.98") == hi


def test_completion_document_is_pinned():
    import completion_tables as T
    doc = T.render()
    if os.environ.get("L5_WWC_WRITE") == "1":
        DOC.write_text(doc)
    assert DOC.read_text() == doc
    assert "DESCRIPTIVE" in doc and "cannot be run without changing code bounds" in doc
