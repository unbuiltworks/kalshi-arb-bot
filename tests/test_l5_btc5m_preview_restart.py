"""Same Session over a reloaded disk ledger, with repeated order event hints.
These are simulated venue checks, including injected partial or zero IOC arrivals.
"""
from decimal import Decimal as D
import pytest
from tests import l5_btc5m_admission_check as A
from tests.test_l5_btc5m_first_check import first_check_env
from src import l5_btc5m_execution as X
from tests.test_l5_btc5m_winwin_live_fix2 import T0

@pytest.mark.parametrize("depth", ["0",".25",".50"])
@pytest.mark.parametrize("direction", ["UP","DOWN"])
def test_restart_after_first_attempt(tmp_path,depth,direction):
    calls=[]
    result={}
    def path(t):
        bid,ask=(D(".49"),D(".51")) if t<5 else (D(".47"),D(".49"))
        if direction=="DOWN":
            bid,ask=1-ask,1-bid
        return dict(bid=bid, ask=ask, age_s=.05)
    def setup(s):
        v=s.venue
        read,step=v.order,s.ex.step
        def order(oid):
            row=read(oid)
            if not v.by_oid[oid]["post_only"]:
                row["commissionNotionalTotalCollected"]={"value":{"0":"0",".25":".01",".50":".02"}[depth]}
            return row
        def observe(**k):
            nonlocal step
            if calls and not result:
                old=s.ex
                new=X.Btc5mExecutor(v,old.ledger_path,old.params,old._now_fn,
                    old.max_live_orders,old._ev_waiver_fn,old._accum_arm_fn)
                for field in ("presend_quote","open_redecide_take","open_redecide_book","book_reread_fn"):
                    if hasattr(old,field):
                        setattr(new,field,getattr(old,field))
                s.ex=s.session.ex=new
                v.cancel_owner_oracle=new.owns_venue_order_id
                step,new.step=new.step,observe
                attempts=[r for r in new.orders().values() if r.get("reason")==X.TAKER_OPEN_COMPLETE_REASON]
                result["n"]=len(attempts)
                result["time"]=s.clock()-T0.timestamp()
                for oid in list(v.by_oid):
                    for hint in ("ACK","FILL","FILL","ACK"):
                        s.session.note_order_event(oid,hint)
            return step(**k)
        v.order,s.ex.step=order,observe
    def arrival(s,oid,o):
        if o["post_only"]:return
        calls.append((s.clock()-T0.timestamp(),o["side"]))
        if D(depth):
            s.venue.fill(oid,D(depth))
        if oid not in s.venue.full:
            s.venue.retired.add(oid)
    def check(s,r):
        result["unresolved"]=len(s.ex.live_orders())
        result["halt"]=s.ex.halted_reason
    out=A.run_scenario(first_check_env(),"restart",path,workdir=str(tmp_path),
        conservative=D(1),venue=D(10),prepare=setup,post_submit=arrival,inspect=check)
    assert not out.get("error"),out.get("error")
    assert out["preflight"]=="PASSED" and out["reconcile"]["qty_match"]
    other="UP" if direction=="DOWN" else "DOWN"
    assert len(calls)==1 and calls[0][1]==other, (calls,result)
    assert result["n"]==1 and calls[0][0]<result["time"]<120
    assert result["unresolved"]==0 and not result["halt"]
    assert D(out["reconcile"]["ledger_qty"][other])==D(depth)
    assert D(out["reconcile"]["ledger_qty"][direction])==D(".5")
    assert D(out["peak_reserved_gross_usd"])<=1
    assert D(out["reconcile"]["fees_usd"])==D({"0":"0",".25":".01",".50":".02"}[depth])


def test_quote_debt_belongs_only_to_refused_market():
    x=X.Btc5mExecutor.__new__(X.Btc5mExecutor)
    book={'bid':D('.49'),'ask':D('.51')}
    row=dict(market='m',reason=X.TAKER_OPEN_COMPLETE_REASON,state=X.CANCELLED,
             venue_order_id=None,filled_qty='0',filled_cost='0',
             presend_abort={'why':'FIRST_CHECK_IOC_PREVIEW_REFUSED'})
    assert not x._inventory_first_quote('other',book,[row])['need']
    first=x._inventory_first_quote('m',book,[row])
    assert first['need'] and not any(first['stable'].values())
    moved={'bid':D('.39'),'ask':D('.41')}
    second=x._inventory_first_quote('m',moved,[row])
    assert second['need'] and not any(second['stable'].values())
    assert all(x._inventory_first_quote('m',moved,[row])['stable'].values())
