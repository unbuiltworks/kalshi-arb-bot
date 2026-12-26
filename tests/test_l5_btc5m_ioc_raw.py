"""Raw preview bytes through both HTTP decoders. No socket, keys or venue."""
import io
import json
import ssl
import urllib.request
from types import SimpleNamespace
import pytest
from src import l5_pmus_transport as T, l5_preview_gate as PG, l5_order_body as OB
from tests.test_l5_btc5m_first_check_wire import BASE, M

# String substitution keeps numeric tokens intact until the real JSON loader.
NUMERIC = ['higher_price', 'lower_price', 'higher_qty', 'lower_qty',
           'partial_over', 'partial_short', 'tiny_negative', 'tiny_positive']
DUPLICATES = ['double_order', 'tif_conflict', 'quantity_conflict', 'escaped_price',
              'currency_conflict', 'post_only_conflict']
INVALID = ['malformed', 'not_finite']
VALID = ['original', 'decimal_qty', 'decimal_price', 'partial', 'canceled', 'exact_scientific']
CONTROL = ['different_price','different_qty','different_tif']

def reply(body, fault):
    order=dict(body['request'])
    price=order['price']['value']
    if fault in ('higher_price','lower_price','decimal_price','escaped_price','currency_conflict'):
        val={'0.47':('0.47000000000000001','0.46999999999999999'),
             '0.53':('0.53000000000000001','0.52999999999999999')}[price]
        p={'higher_price':val[0],'lower_price':val[1]}.get(fault,price+'0000')
        currency='"currency":"EUR",' if fault=='currency_conflict' else ''
        other='"va\\u006cue":0.99,' if fault=='escaped_price' else ''
        order['price']='PRICE_OBJECT'
    if fault in ('higher_qty','lower_qty','decimal_qty','exact_scientific'):
        order['quantity']='QTOKEN'
    if fault in ('partial_over','partial_short','partial'):
        order.update(state='ORDER_STATE_PARTIALLY_FILLED',cumQuantity=.25,leavesQuantity='LEFT')
    if fault in ('tiny_negative','tiny_positive'):
        order.update(state='ORDER_STATE_NEW',cumQuantity='TINY',leavesQuantity=.5)
    if fault=='canceled':order.update(state='ORDER_STATE_CANCELED',cumQuantity=.125,leavesQuantity=0)
    if fault=='not_finite':order['other']=float('nan')
    if fault=='different_price':order['price']={'currency':'USD','value':'0.71'}
    if fault=='different_qty':order['quantity']=.51
    if fault=='different_tif':order['tif']=OB.TIF_GTC
    s=json.dumps(order,separators=(',',':'))
    if '"PRICE_OBJECT"' in s:
        s=s.replace('"PRICE_OBJECT"','{'+other+currency+'"currency":"USD","value":'+p+'}')
    s=s.replace('"QTOKEN"',dict(higher_qty='0.50000000000000001',
                  lower_qty='0.49999999999999999',decimal_qty='0.500000',
                  exact_scientific='5e-1').get(fault,'0'))
    s=s.replace('"TINY"','-1e-900' if fault=='tiny_negative' else '1e-900')
    s=s.replace('"LEFT"',dict(partial_over='0.25000000000000001',
                  partial_short='0.24999999999999999').get(fault,'0.2500'))
    dup={'tif_conflict':'"tif":"TIME_IN_FORCE_GOOD_TILL_CANCEL",',
         'quantity_conflict':'"quantity":0.75,',
         'post_only_conflict':'"participateDontInitiate":true,'}.get(fault,'')
    prefix='"order":{"quantity":5},' if fault=='double_order' else ''
    return ('{'+prefix+'"order":{'+dup+s[1:]+('' if fault=='malformed' else '}')).encode()

@pytest.mark.parametrize('route',['pool','urllib'])
@pytest.mark.parametrize('side',['UP','DOWN'])
@pytest.mark.parametrize('fault',NUMERIC+DUPLICATES+INVALID+VALID+CONTROL)
def test_raw(monkeypatch,route,side,fault):
    calls=[]; receipts=[]; sent=[]
    monkeypatch.setattr(T.Q1,'signed_headers',lambda *a,**k:{})
    monkeypatch.setattr(ssl,'create_default_context',lambda:None)
    def pool(method,url,data,headers,timeout,**kw):
        assert method=='POST' and url.endswith('/v1/order/preview')
        assert json.loads(data)==sent[0]
        if route=='pool':
            receipts.append('pool')
            return reply(sent[0],fault)
        return None
    def urlopen(req,**kw):
        assert route=='urllib' and req.full_url.endswith('/v1/order/preview')
        assert json.loads(req.data)==sent[0]
        receipts.append('urllib')
        return io.BytesIO(reply(sent[0],fault))
    monkeypatch.setattr(T.Q1,'keepalive_request',pool)
    monkeypatch.setattr(urllib.request,'urlopen',urlopen)
    def capture(m,path,body,base):
        assert m=='POST'
        calls.append(path)
        if path=='/v1/order/preview':
            sent.append(body)
            return T._SignedHTTP().request(m,path,body,base)
        assert path=='/v1/orders' and body==sent[0]['request']
        return {'order_id':'fixture'}
    s=SimpleNamespace(series='BTC5M',market_slug=M,_require_armed=lambda:None,_request=capture)
    try:
        result=T.PmusTransport.submit(s,dict(BASE,side=side))
    except PG.PreviewRefused:
        outcome='refusal'
    except (ValueError,TypeError,ArithmeticError,UnicodeError):
        outcome='other_error'
    else:
        assert result=={'order_id':'fixture'}
        outcome='mock_order'
    assert receipts==[route] and calls[0]=='/v1/order/preview'
    assert calls[1:]==(['/v1/orders'] if outcome=='mock_order' else [])
    print('@raw',json.dumps([route,side,fault,outcome]))
    assert outcome==('mock_order' if fault in VALID else 'refusal')

@pytest.mark.parametrize('change',['get','orders','resting','different_series'])
def test_legacy_shape(monkeypatch,change):
    # Scope check on in-memory decoding alone. No submission or preview.
    body=OB.preview_envelope(OB.from_intent(BASE,M))
    if change=='resting':body['request']['tif']=OB.TIF_GTC
    if change=='different_series':body['request']['marketSlug']='unrelated'
    monkeypatch.setattr(T.Q1,'signed_headers',lambda *a,**k:{})
    monkeypatch.setattr(T.Q1,'keepalive_request',lambda *a,**k:b'{"a":0.25,"a":0.5}')
    obj=T._SignedHTTP().request('GET' if change=='get' else 'POST',
                                '/v1/orders' if change=='orders' else '/v1/order/preview',body)
    assert obj=={'a':.5} and isinstance(obj['a'],float)
