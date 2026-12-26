"""In-memory order transport. Context isolation and post-boundary negative controls."""
from concurrent.futures import ThreadPoolExecutor
import contextvars
import threading
from types import SimpleNamespace as NS
import pytest
from src import l5_btc5m_hard_expiry as HX
from src import l5_pmus_transport as T, l5_preview_gate as PG
from tests.test_l5_btc5m_first_check_wire import BASE,M

def transport(send):
    v=NS(series='BTC5M',market_slug=M,_require_armed=lambda:None,
         limiter=NS(before=lambda **k:None,on_success=lambda:None,on_429=lambda:None),
         http=NS(request=send))
    v._request=lambda *a,**k:T.PmusTransport._request(v,*a,**k)
    return v

def gate(slug,market):
    assert slug==market==M

def invoke(v,req):
    a=HX.PreviewAttempt(v,req)
    old=HX.IOC_PREVIEW.set(a)
    ck=HX.ORDER_CHECK.set(gate)
    try:
        with pytest.raises(PG.PreviewRefused) as exc:T.PmusTransport.submit(v,req)
        return a,exc.value
    finally:
        HX.ORDER_CHECK.reset(ck)
        HX.IOC_PREVIEW.reset(old)

@pytest.mark.parametrize('bad',['UP','DOWN'])
@pytest.mark.parametrize('repeat',range(10))
def test_overlapping(bad,repeat):
    # Delay the invalid preview until the sibling is inside its POST. Both
    # exceptions have the same class and text. Shared flags are unusable.
    sync=threading.Barrier(2,timeout=10)
    inside=threading.Event()
    posted=[]
    def send(m,path,body,base):
        if path=='/v1/order/preview':
            doc=dict(body['request'])
            sync.wait()
            if (doc['outcomeSide']=='OUTCOME_SIDE_YES')==(bad=='UP'):
                assert inside.wait(10)
                doc['quantity']=12
            return {'order':doc}
        assert path=='/v1/orders'
        posted.append(body['outcomeSide'])
        inside.set()
        raise PG.PreviewRefused('BTC5m IOC preview refused')
    v=transport(send)
    with ThreadPoolExecutor(max_workers=2) as workers:
        def work(side):
            a,exc=invoke(v,dict(BASE,side=side))
            assert HX.IOC_PREVIEW.get() is None
            assert HX.ORDER_CHECK.get() is None
            assert not a.proved(PG.PreviewRefused(str(exc)))
            return a.proved(exc)
        res=list(workers.map(work,['UP','DOWN']))
    assert res==[bad=='UP',bad=='DOWN']
    assert posted==['OUTCOME_SIDE_NO' if bad=='UP' else 'OUTCOME_SIDE_YES']

def test_cross_thread_copy_is_not_local():
    def send(m,p,b,base):
        assert p=='/v1/order/preview'
        return {'order':dict(b['request'],quantity=9)}
    v=transport(send)
    req=dict(BASE)
    a=HX.PreviewAttempt(v,req)
    tok=HX.IOC_PREVIEW.set(a)
    try:
        ctx=contextvars.copy_context()
        with ThreadPoolExecutor(max_workers=1) as worker:
            with pytest.raises(PG.PreviewRefused) as exc:
                worker.submit(ctx.run,T.PmusTransport.submit,v,req).result()
        assert not a.proved(exc.value)
    finally:
        HX.IOC_PREVIEW.reset(tok)

def test_lost_or_mismatched_transport_never_proves():
    v=transport(lambda *a:None)
    req=dict(BASE)
    p=HX.PreviewAttempt(v,req)
    p.begin(transport(None),req)
    p.refusal=PG.PreviewRefused('old')
    assert not p.proved(p.refusal)

def test_order_route_invalidates_even_nested_preview_error():
    def send(m,path,body,base):
        if path=='/v1/order/preview':
            return v._request(m,'/v1/orders',body['request'],base)
        raise PG.PreviewRefused('unexpected error from order boundary')
    v=transport(send)
    a,exc=invoke(v,dict(BASE))
    assert v.order_post_attempted and not a.proved(exc)
