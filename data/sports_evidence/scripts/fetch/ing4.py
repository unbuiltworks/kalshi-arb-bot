import json,sys,os,glob,gzip
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
from win import POST
D=os.path.dirname(os.path.abspath(__file__))
TR=''+__import__('os').environ['TOOL_RESULTS_DIR']+'/'
for f in sorted(glob.glob(TR+'mcp-Railway-get-logs-*.txt'),key=os.path.getmtime):
    L=json.load(open(f)).get('deploy',[])
    if not L: print('EMPTY');os.remove(f);continue
    t1=L[-1]['timestamp'][:19]+'Z'; cid='misc'
    for k,(a,b) in POST.items():
        if a<=t1<=b: cid=k
    o=gzip.open(D+'/raw/'+cid+'_post.jsonl.gz','at');n=0
    for e in L:
        if 'L5_LIVE_HB' in e['message']: continue
        o.write(json.dumps({'ts':e['timestamp'],'m':e['message']})+'\n');n+=1
    o.close();os.remove(f);print(cid,n,L[0]['timestamp'][:19],L[-1]['timestamp'][:19])
