"""Replay the real executor's cancel-fill fixture with in-memory raw IOC responses."""
import datetime as dt
import json
from decimal import Decimal as D
from types import SimpleNamespace
import pytest
from src import l5_pmus_transport as T, l5_preview_gate as PG
from tests import test_l5_btc5m_first_check_race as R
from tests.test_l5_btc5m_ioc_raw import reply

@pytest.mark.parametrize('side',['UP','DOWN'])
@pytest.mark.parametrize('case',['original','ledger_fail','different_tif','tif_conflict','higher_qty','post_timeout','post_refused','preview_timeout','misleading','copy','changed','retry','wrapped','row_changed','maker_full','maker_partial','maker_late','reload'])
def test_post_cancel(tmp_path,monkeypatch,side,case):
    original_run=R.A.run_scenario
    calls=[];seen={}
    monkeypatch.setattr(T.Q1,'signed_headers',lambda *a,**kw:{})
    def pool(m,url,payload,headers,*args,**kw):
        assert m=='POST' and url.endswith('/v1/order/preview')
        return reply(json.loads(payload),'higher_qty' if case.startswith('maker_') or case in ('reload','copy','changed','retry','ledger_fail','wrapped','row_changed') else case)
    monkeypatch.setattr(T.Q1,'keepalive_request',pool)
    def scenario(*args,**kw):
        install=kw['prepare']
        def prepare(sim):
            install(sim)
            venue=sim.venue
            # MirrorAuthBook models a distinct fresh frame on each call.
            # Supply the corresponding receipt time from the virtual clock.
            snapshot=venue.ws_book.snapshot
            def timed(market):
                b=snapshot(market)
                when=sim.clock()-float(b['stream_age_s'])
                stamp=dt.datetime.fromtimestamp(when,dt.timezone.utc).isoformat()
                return dict(b,last_update_t=when,btc5m_frame_time=stamp)
            venue.ws_book.snapshot=timed
            submit=venue.submit
            seen['sim']=sim
            def start(intent):
                if intent.get('btc5m_first_check_ioc') is not True:
                    ack=submit(intent)
                    if case.startswith('maker_') and calls and not seen.get('injected'):
                        assert intent['post_only'] is True and intent['side']!=side
                        seen['injected']=True
                        oid=ack['order_id']
                        if case=='maker_late':
                            venue.fill_on_cancel.add(oid)
                        else:
                            venue.fill(oid,D('.25') if case=='maker_partial' else D('.50'))
                    return ack
                seen['working']=[o for o in venue.by_oid if o not in venue.retired and o not in venue.full]
                assert not seen['working']
                assert intent['side']!=side
                def send(m,path,body,base):
                    calls.append(path)
                    if path=='/v1/order/preview':
                        if case=='preview_timeout':raise TimeoutError('preview timeout')
                        return T._SignedHTTP().request(m,path,body,base)
                    assert path=='/v1/orders'
                    if case=='post_refused':raise PG.PreviewRefused('BTC5m IOC preview refused')
                    if case=='post_timeout':raise TimeoutError('synthetic acknowledgment timeout')
                    return submit(intent)
                venue.series='BTC5M'
                venue.market_slug=intent['market']
                venue._require_armed=lambda:None
                venue.limiter=SimpleNamespace(before=lambda **kw:None,on_success=lambda:None,on_429=lambda:None)
                venue.http=SimpleNamespace(request=send)
                venue._request=lambda *a,**k:T.PmusTransport._request(venue,*a,**k)
                if case=='misleading':
                    venue.order_post_attempted=False
                    venue.submit_stage='PREVIEW_ECHO_VALIDATION'
                    raise PG.PreviewRefused('BTC5m IOC preview refused')
                if case=='ledger_fail':
                    save=sim.ex._save
                    def fault():
                        if any(r.get("presend_abort",{}).get("why")=="FIRST_CHECK_IOC_PREVIEW_REFUSED"
                               for r in sim.ex._ledger["orders"].values()):
                            seen['save_error']=True
                            raise OSError('synthetic atomic save failure')
                        return save()
                    sim.ex._save=fault
                try:
                    return T.PmusTransport.submit(venue,dict(intent) if case=='copy' else intent)
                except PG.PreviewRefused:
                    if case=='wrapped':raise PG.PreviewRefused('BTC5m IOC preview refused')
                    if case=='row_changed':
                        sim.ex._ledger['orders'][intent['client_order_id']]['extra_observation']=True
                    if case=='changed':intent['qty']='0.49'
                    if case=='retry':
                        return T.PmusTransport.submit(venue,intent)
                    raise
            venue.submit=start
            if case=='reload':
                step=sim.ex.step
                def reload_after_refusal(**k):
                    report=step(**k)
                    if k['t_in_window_s']==5:
                        old=sim.ex
                        new=R.X.Btc5mExecutor(venue,old.ledger_path,old.params,old._now_fn,
                            old.max_live_orders,old._ev_waiver_fn,old._accum_arm_fn)
                        for key in ('presend_quote','open_redecide_take','open_redecide_book','book_reread_fn'):
                            if hasattr(old,key):
                                setattr(new,key,getattr(old,key))
                        sim.ex=sim.session.ex=new
                        venue.cancel_owner_oracle=new.owns_venue_order_id
                        seen['reloaded']=[r['state'] for r in new.orders().values() if r.get('post_only') is False]
                    return report
                sim.ex.step=reload_after_refusal
        kw['prepare']=prepare
        return original_run(*args,**kw)
    monkeypatch.setattr(R.A,'run_scenario',scenario)
    result,trace=R._race(tmp_path,side)
    sim=seen['sim']
    rec=result['reconcile']
    rows=list(sim.ex._ledger['orders'].values())
    stages=[r.get('state') for r in rows if r.get('post_only') is False]
    w=dict(case=case,side=side,attempts=calls.count('/v1/order/preview'),
           mock_orders=calls.count('/v1/orders'),working=len(seen['working']),
           unmatched=str(abs(D(rec['rows_qty']['UP'])-D(rec['rows_qty']['DOWN']))),
           payoff=[rec['payoff_if_up_usd'],rec['payoff_if_down_usd']],
           fees=rec['fees_usd'],states=stages,
           halt=str(getattr(sim.ex,'halted_reason',None)).split(':',1)[0],
           outcome=trace['report']['opening_cancel_fill']['outcome'])
    iocs=[r for r in rows if r.get('post_only') is False]
    w.update(reloaded=seen.get('reloaded'),injected=seen.get('injected',False),follow_up=[{k:o[k] for k in ('t','side','post_only','qty','price')} for o in result['orders'][2:]],
             loss_peak=str(result['peak_worst_case_loss_usd']),
             aborts=sum(R.X._confirmed_abort(r) for r in iocs),
             ioc_rows=len(iocs),sends=result['sent'],save_error=seen.get('save_error',False),
             reserve=str(result['peak_reserved_gross_usd']),
             attempts_spent=R.X._opening_attempts(list(enumerate(iocs)),{'fallback_retries':0}))
    reboot=R.X.Btc5mExecutor(sim.venue,sim.ex.ledger_path,sim.ex.params,sim.ex._now_fn,
        sim.ex.max_live_orders,sim.ex._ev_waiver_fn,sim.ex._accum_arm_fn)
    recovered=[r for r in reboot.orders().values() if r.get('post_only') is False]
    w.update(after_restart=[r['state'] for r in recovered],
             after_restart_attempts=R.X._opening_attempts(list(enumerate(recovered)),{'fallback_retries':0}))
    print('@race',json.dumps(w,sort_keys=True))
    assert w['working']==0 and w['attempts']==(0 if case=='misleading' else 2 if case=='retry' else 1)
    assert w['attempts_spent']==w['after_restart_attempts']==w['ioc_rows']==1
    assert D(w['reserve'])<=1
    if case=='original':
        assert w['mock_orders']==1 and D(w['unmatched'])==0 and D(w['fees'])==D('.02')
    elif case.startswith('maker_'):
        assert w['mock_orders']==0 and w['aborts']==1 and w['states']==w['after_restart']==[R.X.CANCELLED]
        assert w['halt']=='None' and w['injected']
        assert w['follow_up'][0]['side']!=side and w['follow_up'][0]['t']==15
        assert D(w['unmatched'])==(D('.25') if case=='maker_partial' else D(0))
        expected=['-0.115','0.135'] if case=='maker_partial' else ['0.01','0.01']
        assert sorted(map(D,w['payoff']))==list(map(D,expected))
        assert D(w['loss_peak'])<=D('.50') and all(o['post_only'] for o in w['follow_up'])
    elif case in ('different_tif','higher_qty','tif_conflict','reload'):
        if case=='reload':
            assert w['reloaded']==[R.X.CANCELLED]
        assert [o['t'] for o in w['follow_up']]==[15]
        assert D(w['unmatched'])==D('.50')
        assert w['mock_orders']==0 and w['aborts']==1 and w['states']==w['after_restart']==[R.X.CANCELLED]
        assert w['halt']=='None'
        assert D(w['loss_peak'])<=D('.50')
        assert all(o['post_only'] and o['side']!=side and D(o['qty'])<=D('.50') for o in w['follow_up'])
    elif case=='ledger_fail':
        assert w['save_error'] and w['aborts']==0 and w['states']==w['after_restart']==[R.X.UNCERTAIN] and w['halt']=='ORDER_UNCERTAIN'
    else:
        assert w['mock_orders']==int(case in ('post_timeout','post_refused'))
        assert w['states']==w['after_restart']==[R.X.UNCERTAIN] and w['halt']=='ORDER_UNCERTAIN'
