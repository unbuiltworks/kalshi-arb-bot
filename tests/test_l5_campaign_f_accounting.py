"""Dec 20 UTC Railway SESSION_REPORT + MIDWINDOW_SETTLEMENT/SETTLEMENT_RECOVERY.
Recovery columns from MH_FALLBACK: time, held side, held average, opposite ask,
opposite displayed size, book age, move ticks, verdict, outcome, admitted charge.
Charges are modeled allowances, never payments. No identifiers or account data.
"""
import json
from decimal import Decimal as D
from pathlib import Path

DATA = json.loads((Path(__file__).parent / 'fixtures/l5_campaign_f_20261220_actual.json').read_text())
ACTUAL = {r['window']: D(r['settled']) for r in DATA}


def test_settlements():
    assert list(ACTUAL) == ['1500','1505','1510','1515','1520','1525']
    assert len(DATA) == 6
    assert sum(r['filled_orders'] for r in DATA) == 26
    assert sum(D(r['qty']) for r in DATA) == D('6.34')
    assert sum(D(r['fee']) for r in DATA) == D('.03')
    # Gross winning quantities. Costs exclude terminal fees.
    winners = ['.88', '.56', '.62', '0', '0', '.55']
    for r, win in zip(DATA, winners):
        assert D(win) - D(r['cost']) - D(r['fee']) == D(r['settled'])
    assert sum(ACTUAL.values()) == D('-.1636')


def test_strand_loss_sensitivity():
    other = sum(v for k,v in ACTUAL.items() if k not in ('1515','1520'))
    assert other == D('.1064')
    # Even removing either loss entirely would not save the campaign.
    assert max(other + ACTUAL[k] for k in ('1515','1520')) < 0
    # Hypothetical only. Each strand limited to 4c with all other trades unchanged.
    assert other - 2 * D('.04') == D('.0264')
    assert other - 2 * D('.04') - max(ACTUAL.values()) < 0


def test_cancel_race_and_patient_control():
    traces = {r['window']: r['recovery'] for r in DATA}
    assert traces['1515'][0][9] == '0.030000'
    assert traces['1515'][1][7] == 'NO_CROSS:LOSS_ABOVE_PER_CONTRACT'
    for w in ('1520', '1525'):
        row = traces[w][0]
        assert (row[2],row[3],row[6],row[8]) == ('0.2900','0.7200',19,'WAITING_MAKER')
    assert traces['1520'][1][8] == 'CANCEL_PENDING'
    assert traces['1520'][2][7] == 'NO_CROSS:LOSS_ABOVE_PER_CONTRACT'
    assert any(r[8] == 'FILLED' and r[3] == '0.6600' for r in traces['1525'])
