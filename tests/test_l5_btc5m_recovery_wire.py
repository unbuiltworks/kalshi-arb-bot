"""Adversarial replay on the same session and book feed as the frame tests.
No venue, keys or real sleeps. The optional wake schedule exists here only.
"""
import datetime as dt
import json
from types import SimpleNamespace as NS
from decimal import Decimal as D
import pytest
from tests import test_l5_btc5m_recovery_frame as F
from src import l5_btc5m_hard_expiry as HX

CASES = ('fresh','same','same_offset','missing','second_missing','wrong_shape',
         'pre_refusal','backlog','future_venue','resume','preview_delay',
         'limiter_delay','combined','boundary','expiry')

def utc(t):
    return dt.datetime.fromtimestamp(t,dt.timezone.utc).isoformat(timespec='microseconds').replace('+00:00','Z')

@pytest.mark.parametrize('side',['UP','DOWN'])
@pytest.mark.parametrize('early',[False,True])
@pytest.mark.parametrize('case',CASES)
def test_after_preview(tmp_path,monkeypatch,side,early,case):
    origin=F.R.T0.timestamp()
    ingest=F.AB.AuthBook.ingest
    scheduled=[5.5,6.25] if early else [10.,15.]
    seen=[]
    # The new test deliberately replaces the timestamp even on the revised fixture.
    def feed(book,msg,now):
        msg=dict(msg)
        if 'bids' in msg:
            msg.pop('transactTime',None)
            stamp=utc(now)
            if now>origin+5:
                i=len(seen)
                if case in ('same','same_offset') or (case=='resume' and i==1):
                    stamp=utc(origin+scheduled[0])
                    if case=='same_offset' and i:stamp=stamp.replace('Z','+00:00')
                if case=='missing' or (case=='second_missing' and i>0):stamp=None
                if case=='wrong_shape':stamp='2026-12-12T18:20:06.000000000001Z'
                if case=='pre_refusal':stamp=utc(origin+4+i*.001)
                if case=='backlog':stamp=utc(now-3)
                if case=='future_venue':stamp=utc(now+1)
                seen.append([round(now-origin,4),stamp])
            if stamp is not None:msg['transactTime']=stamp
        ingest(book,msg,now)
    monkeypatch.setattr(F.AB.AuthBook,'ingest',feed)
    run=F.R.A.run_scenario
    log={'side':side,'early':early,'case':case,'preview':[],'wire':[],
         'risk':[],'poll':[],'abort':[],'ioc':0,'wakes':[]}
    def scenario(*a,**k):
        setup=k['prepare']
        def prepare(s):
            setup(s)
            v=s.venue
            now=lambda:round(s.clock()-origin,4)
            old=v.submit
            risk=s.session.risk_fn
            read=v.order
            def record(fn,key):
                def inner(*args,**kwargs):
                    log[key].append(now())
                    return fn(*args,**kwargs)
                return inner
            s.session.risk_fn=record(risk,'risk')
            v.order=record(read,'poll')
            if early:
                wait=F.RUN.step_wait_s
                def event_wait(sess):
                    due=wait(sess)
                    if log['ioc'] and len(log['wakes'])<2:
                        event=scheduled[len(log['wakes'])]
                        if now()<event<now()+due:
                            log['wakes'].append(event)
                            return event-now()
                    return due
                monkeypatch.setattr(F.RUN,'step_wait_s',event_wait)
            def place(intent):
                if intent.get('btc5m_first_check_ioc'):
                    log['ioc']+=1
                    return old(intent)
                if not log['ioc']:return old(intent)
                assert intent['post_only'] and intent['side']!=side
                assert HX.ORDER_CHECK.get() is not None
                times=[0]
                def before(**kw):
                    times[0]+=1
                    if times[0]==2:
                        delay={'limiter_delay':2.01,'combined':1.1,
                               'boundary':2.0,'expiry':266}.get(case)
                        if delay:s.clock.sleep(delay)
                def request(m,path,body,base):
                    assert m=='POST'
                    if path=='/v1/order/preview':
                        log['preview'].append(now())
                        delay={'preview_delay':2.01,'combined':1.0}.get(case)
                        if delay:s.clock.sleep(delay)
                        return {'order':dict(body['request'])}
                    assert path=='/v1/orders'
                    log['wire'].append(now())
                    return old(intent)
                v.limiter=NS(before=before,on_success=lambda:None,on_429=lambda:None)
                v.http=NS(request=request)
                return F.T.PmusTransport.submit(v,intent)
            v.submit=place
            log['s']=s
        k['prepare']=prepare
        return run(*a,**k)
    monkeypatch.setattr(F.R.A,'run_scenario',scenario)
    row=F.replay(tmp_path,monkeypatch,side,'fresh',False)
    sim=log.pop('s')
    log['abort']=[r.get('presend_abort',{}).get('why') for r in sim.ex.orders().values()
                  if r.get('presend_abort')]
    log['samples']=seen[:4]
    log['risk_total']=len(log['risk'])
    log['poll_total']=len(log['poll'])
    for key in ('risk','poll'):log[key]=[t for t in log[key] if 5<t<=15]
    for key in ('gross','net','unmatched','risk','fees'):
        log['peak_loss' if key=='risk' else key]=row[key]
    print('@wire',json.dumps(log),flush=True)
    assert log['ioc']==1 and log['wakes']==(scheduled if early else [])
    assert seen[0][0]==scheduled[0] and seen[1][0]==scheduled[1]
    assert log['abort'][0]=='FIRST_CHECK_IOC_PREVIEW_REFUSED'
    if case in ('fresh','boundary'):
        assert log['wire']==[scheduled[1]+(2 if case=='boundary' else 0)]
    elif case=='resume':
        assert len(log['wire'])==1 and log['wire'][0]>scheduled[1]
    elif case in ('preview_delay','limiter_delay','combined','expiry'):
        assert log['preview'] and not log['wire']
        if case!='expiry':assert 'POST_REFUSAL_BOOK_STALE' in log['abort']
    else:
        assert not log['wire'] and not log['preview']

@pytest.mark.parametrize('stamp', [None,False,1,{},'2026-12-26T12:34:56','2026-12-26 12:34:56Z',
    '2026-12-26T12:34:56.Z','2026-12-26T12:34:56.1234567890Z','2026-12-26T12:34:56.١Z',
    '2026-12-26T12:34:56+01:00','2026-02-29T12:34:56Z','2026-12-26T23:59:60Z'])
def test_unusable_time(stamp):
    assert F.R.X._btc5m_frame_epoch(stamp) is None

def test_precise_time():
    parse=F.R.X._btc5m_frame_epoch
    anchor=parse('2026-12-26T12:34:56Z')
    assert anchor == parse('2026-12-26T12:34:56.000000000+00:00')
    assert parse('2026-12-26T12:34:56.000000001Z')-anchor==D('1e-9')
    assert parse('2026-12-26T12:34:57Z')-parse('2026-12-26T12:34:56.999999999Z')==D('1e-9')
