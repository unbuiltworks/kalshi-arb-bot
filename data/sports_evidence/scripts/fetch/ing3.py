import json,sys,os,glob,gzip
from datetime import datetime,timedelta
D=os.path.dirname(os.path.abspath(__file__)); ST=D+'/state2.json'
TR=''+__import__('os').environ['TOOL_RESULTS_DIR']+'/'
g=json.load(open(ST))
def n(t): return t[:23]+'Z'
for f in sorted(glob.glob(TR+'mcp-Railway-get-logs-*.txt'),key=os.path.getmtime):
    L=json.load(open(f)).get('deploy',[])
    if not L: print('EMPTY'); os.remove(f); continue
    t0=n(L[0]['timestamp']); t1=n(L[-1]['timestamp'])
    c=[x for x in g if not x['done'] and x['cur']>=t1]
    if not c: print('NOMATCH',t0,t1); continue
    x=min(c,key=lambda x:x['cur'])
    o=gzip.open(D+'/raw/'+x['c']+'.jsonl.gz','at')
    for e in L:
        if 'L5_LIVE_HB' in e['message']: continue
        o.write(json.dumps({'ts':e['timestamp'],'m':e['message']})+'\n')
    o.close(); os.remove(f)
    x['cur']=t0
    if len(L)<500 or t0<=x['s']: x['done']=True
json.dump(g,open(ST,'w'),indent=0)
todo=[x for x in g if not x['done']]
print(len(todo),'groups todo')
N=int(sys.argv[1]) if len(sys.argv)>1 else 12
for x in todo[:N]:
    s=(datetime.fromisoformat(x['s'].replace('Z','+00:00'))-timedelta(hours=1)).strftime('%Y-%m-%dT%H:%M:%SZ')
    print(x['c'],s,x['cur'])
