"""Offline cancel-fill regression. Feed the real authenticated book reader.
The virtual clock and both transport directions are synthetic. No live inputs.
"""
from decimal import Decimal as D
from types import SimpleNamespace as NS
import datetime as dt
import json
import pytest
from src import l5_btc5m_runner as RUN, l5_pmus_auth_book as AB, l5_pmus_transport as T
from tests import test_l5_btc5m_first_check_race as R
from tests.test_l5_btc5m_ioc_raw import reply

def replay(tmp_path, monkeypatch, side, scenario, fast=False):
    install_run=R.A.run_scenario
    calls=[]
    observations=[]
    state={}
    monkeypatch.setattr(T.Q1,'signed_headers',lambda *a,**k:{})
    def http(method,url,payload,*args,**kwargs):
        assert method=='POST' and url.endswith('/v1/order/preview')
        return reply(json.loads(payload),'higher_qty')
    monkeypatch.setattr(T.Q1,'keepalive_request',http)
    def run(*args,**kw):
        orig=kw['prepare']
        def prepare(s):
            orig(s)
            v=s.venue
            start=R.T0.timestamp()
            clock=lambda:round(s.clock()-start,3)
            book=AB.AuthBook(clock=s.clock,window_s=300)
            book.connected=True
            book.conn_t=s.clock()
            current=v.ws_book.snapshot
            submit=v.submit
            watched=set()
            steps=[6,7] if fast else [10,15]
            def snapshot(market):
                t=clock()
                raw=current(market)
                if t<=5:
                    book.ingest({'marketSlug':market,'bids':[{'px':raw['bid'],'qty':'1000'}],
                                 'offers':[{'px':raw['ask'],'qty':'1000'}]},s.clock())
                    return book.snapshot(market)
                if t not in watched:
                    watched.add(t)
                    frame={'marketSlug':market,'bids':[{'px':raw['bid'],'qty':'1000'}],
                           'offers':[{'px':raw['ask'],'qty':'1000'}]}
                    i=len(watched)
                    frame['transactTime']=dt.datetime.fromtimestamp(s.clock(),dt.timezone.utc).isoformat()
                    if scenario=='repeated' and i>=2:
                        frame['marketSlug']='different-btc5m-window'
                    if scenario=='heartbeat' and i>=2:
                        frame={'heartbeat':True}
                    if scenario=='resume' and i==2:
                        frame={'heartbeat':True}
                    if scenario=='late' and i==1:
                        book.ingest(frame,s.clock()-3)
                        frame={'heartbeat':True}
                    if scenario=='regress' and i==2:
                        frame['transactTime']='2000-01-01T00:00:00Z'
                    book.ingest(frame,s.clock())
                snap=book.snapshot(market)
                if scenario=='pre_abort' and len(watched)==1:
                    snap['last_update_t']=start+5
                if scenario=='frozen_count':
                    state.setdefault('fixed',snap['book_updates'])
                    snap['book_updates']=state['fixed']
                if scenario=='missing':
                    snap.pop('last_update_t',None)
                if scenario=='future':
                    snap['last_update_t']=s.clock()+1
                if scenario=='frozen_time':
                    snap['last_update_t']=start+steps[0]
                if len(observations)<5 and (not observations or observations[-1][0]!=t):
                    observations.append([t,snap['book_updates'],snap['stream_age_s'],
                        None if snap.get('last_update_t') is None else s.clock()-snap['last_update_t']])
                return snap
            v.ws_book=NS(snapshot=snapshot)
            if fast:
                original=RUN.step_period_s
                # Sensitivity only. Change two waits after the confirmed refusal.
                monkeypatch.setattr(RUN,'step_period_s',
                    lambda:1.0 if calls and clock() in (5,6) else original())
            def post(intent):
                if intent.get('btc5m_first_check_ioc') is not True:
                    return submit(intent)
                def send(m,path,body,base):
                    calls.append([clock(),path])
                    assert path=='/v1/order/preview'
                    return T._SignedHTTP().request(m,path,body,base)
                v.series='BTC5M'
                v.market_slug=intent['market']
                v._require_armed=lambda:None
                v.limiter=NS(before=lambda **kw:None,on_success=lambda:None,on_429=lambda:None)
                v.http=NS(request=send)
                v._request=lambda *a,**k:T.PmusTransport._request(v,*a,**k)
                return T.PmusTransport.submit(v,intent)
            v.submit=post
            if scenario=='restart':
                step=s.ex.step
                def reload(**k):
                    report=step(**k)
                    if k['t_in_window_s']==5:
                        old=s.ex
                        new=R.X.Btc5mExecutor(v,old.ledger_path,old.params,old._now_fn,
                            old.max_live_orders,old._ev_waiver_fn,old._accum_arm_fn)
                        for field in ('presend_quote','open_redecide_take','open_redecide_book','book_reread_fn'):
                            if hasattr(old,field):setattr(new,field,getattr(old,field))
                        s.ex=s.session.ex=new
                        v.cancel_owner_oracle=new.owns_venue_order_id
                    return report
                s.ex.step=reload
            state['sim']=s
        kw['prepare']=prepare
        return install_run(*args,**kw)
    monkeypatch.setattr(R.A,'run_scenario',run)
    result,trace=R._race(tmp_path,side)
    rows=state['sim'].ex.orders()
    ioc=[r for r in rows.values() if r.get('post_only') is False]
    assert len(ioc)==1 and R.X._confirmed_abort(ioc[0])
    assert calls==[[5,'/v1/order/preview']]
    rec=result['reconcile']
    orders=result['orders'][2:]
    assert all(o['post_only'] and o['side']!=side and D(o['qty'])<=D('.5') for o in orders)
    data=dict(side=side,case=scenario,fast=fast,seen=observations,
        posts=[o['t'] for o in orders],fees=rec['fees_usd'],risk=str(result['peak_worst_case_loss_usd']),
        gross=str(result['peak_reserved_gross_usd']),net=[rec['payoff_if_up_usd'],rec['payoff_if_down_usd']],
        unmatched=str(abs(D(rec['rows_qty']['UP'])-D(rec['rows_qty']['DOWN']))))
    print('@frame',json.dumps(data),flush=True)
    assert D(data['unmatched'])==D('.50')
    assert D(data['gross'])<=1 and D(data['risk'])<=D('.50')
    assert sorted(map(D,data['net']))==[D('-.24'),D('.26')]
    return data

@pytest.mark.parametrize('side',['UP','DOWN'])
@pytest.mark.parametrize('scenario',['fresh','repeated','heartbeat','resume','late','regress','missing','future','frozen_time','restart','pre_abort','frozen_count'])
@pytest.mark.parametrize('fast',[False,True])
def test_frame_proof(tmp_path, monkeypatch, side, scenario, fast):
    row=replay(tmp_path,monkeypatch,side,scenario,fast)
    assert [o[0] for o in row['seen'][:2]]==([6,7] if fast else [10,15])
    if scenario in ('fresh','restart'):
        assert row['posts']==[7 if fast else 15]
    elif scenario in ('resume','late','regress','pre_abort'):
        assert row['posts'] and row['posts'][0]>(7 if fast else 15)
    else:
        assert row['posts']==[]
