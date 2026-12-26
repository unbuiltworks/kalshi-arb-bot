"""Synthetic PMUS boundary only. No venue client, credential or network."""
from copy import deepcopy
from types import SimpleNamespace
import pytest
from src import l5_pmus_transport as T, l5_preview_gate as PG
from tests.test_l5_btc5m_first_check_wire import BASE, M

BAD = ['amount_object','amount_object_usd','underscored_qty','underscored_price',
       'unicode_qty','partial_excess','partial_short','wrapped_cum','pending_over',
       'signaling_nan','unknown_response','unknown_order','unbounded_scale']
GOOD = ['exact','fixed_string','fractional','canceled','scientific']

@pytest.mark.parametrize('side', ['UP', 'DOWN'])
@pytest.mark.parametrize('case', BAD+GOOD)
def test_ioc_preview_shape_and_sum(side,case):
    calls=[]
    before=[]
    def transmit(method,path,body,api):
        assert method=='POST'
        calls.append(path)
        if path=='/v1/orders':
            assert body==before[0]
            return {'order_id':'fixture'}
        assert path=='/v1/order/preview'
        before.append(deepcopy(body['request']))
        o=deepcopy(before[0])
        if case=='unknown_response':return ['unknown']
        if case=='unknown_order':return {'order':['unknown']}
        if case in ('amount_object','amount_object_usd'):
            o['quantity']={'currency':'USD' if case.endswith('usd') else 'EUR','value':'.50'}
        if case=='underscored_qty':o['quantity']='.5_0'
        if case=='unicode_qty':o['quantity']='０.５０'
        if case=='underscored_price':o['price']['value']=('.4_7' if side=='UP' else '.5_3')
        if case=='signaling_nan':o['quantity']='sNaN'
        if case=='wrapped_cum':o['cumQuantity']={'value':'.25'}
        if case=='pending_over':o.update(state='ORDER_STATE_NEW',leavesQuantity='.51')
        if case in ('partial_excess','partial_short','fractional'):
            rem={'partial_excess':'.2500000000000000000000000000001',
                 'partial_short':'.2499999999999999999999999999999',
                 'fractional':'.2500000000000000000000000000000'}[case]
            o.update(state='ORDER_STATE_PARTIALLY_FILLED',cumQuantity='.25',leavesQuantity=rem)
        if case=='unbounded_scale':o['cumQuantity']='1e-900000'
        if case=='fixed_string':o['quantity']='0.5000'
        if case=='scientific':o['quantity']='5e-1'
        if case=='canceled':o.update(state='ORDER_STATE_CANCELED',cumQuantity='.1',leavesQuantity=0)
        return {'order':o}
    stub=SimpleNamespace(series='BTC5M',market_slug=M,_request=transmit,_require_armed=lambda:None)
    if case in GOOD:
        assert T.PmusTransport.submit(stub,dict(BASE,side=side))=={'order_id':'fixture'}
        assert calls==['/v1/order/preview','/v1/orders']
    else:
        try:
            T.PmusTransport.submit(stub,dict(BASE,side=side))
        except PG.PreviewRefused:
            assert calls==['/v1/order/preview'] and not stub.order_post_attempted
            assert stub.submit_stage=='PREVIEW_ECHO_VALIDATION'
        else:
            pytest.fail('invalid preview passed through to '+calls[-1])
