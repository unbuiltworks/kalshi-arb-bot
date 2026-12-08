import sys,glob,json,pickle,os
sys.path.insert(0,'/home/user/kalshi-arb-bot/.claude/worktrees/exp40/analysis/l5/btc5m/exp40')
import analyze as A
S='/tmp/claude-0/s/528723647497/scratchpad/'
lane=sorted(glob.glob(S+'lanefix/*.json'))+sorted(glob.glob(S+'exp40raw/lane_*.json'))
rec=sorted(glob.glob(S+'exp40raw/rec_*.json'))
camps={'C1630':[f'{h:02d}{m:02d}' for h,m in [(16,30),(16,35),(16,40),(16,45),(16,50),(16,55),(17,0),(17,5),(17,10),(17,15),(17,20),(17,25)]],
 'C1845':['1845','1850','1855','1900','1905','1910','1915','1920','1925','1930','1935','1940'],
 'C2105':['2105','2110','2115','2120','2125','2130','2135','2140','2145','2150','2155','2200']}
if __name__=='__main__':
    rows,windows,tape=A.analyze(lane,rec,camps)
    steps,reports,ms=A.load_lane(lane,A._AnySlug())
    pickle.dump(dict(rows=rows,windows=windows,book=dict(tape.book),trades=dict(tape.trades),reports=reports,steps=dict(steps)),open('cache.pkl','wb'))
    print(len(rows),len(windows))
