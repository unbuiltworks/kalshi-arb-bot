"""One-shot, non-trading storage validation for the l5-research-state volume.

Safety scope:
- stdlib only; imports no repo trading/venue code;
- makes no network connections (it never opens a socket);
- reads only volume metadata (statvfs, top-level entry names and sizes);
- writes ONLY under <root>/pmdata/_storage_check/;
- deletes nothing outside its own fixture directory, and inside it keeps every run marker;
- reports only whether PMDATA_API_KEY is set, never its value;
- prints one JSON line `L5_RESEARCH_STORAGE_CHECK {...}` and exits.

Persistence is proven when a second run reports earlier run markers with matching sha256.
"""
import hashlib, json, os, socket, sys, time, uuid

ROOT = os.environ.get('L5_RESEARCH_ROOT', '/state/l5-research')
FIX_MB = 8


def _block_network():
    def deny(*a, **k):
        raise RuntimeError('network disabled in storage check')
    socket.socket.connect = deny
    socket.create_connection = deny


def _du(path, limit=200000):
    total, n = 0, 0
    for dp, dn, fn in os.walk(path):
        for f in fn:
            n += 1
            if n > limit:
                return total, n, True
            try:
                total += os.lstat(os.path.join(dp, f)).st_size
            except OSError:
                pass
    return total, n, False


def run(root=ROOT):
    _block_network()
    out = dict(root=root, utc=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), ok=False)
    if not os.path.isdir(root):
        out['error'] = 'root_missing'
        return out
    st = os.statvfs(root)
    out['disk'] = dict(total_gb=round(st.f_blocks * st.f_frsize / 1e9, 2),
                       free_gb=round(st.f_bavail * st.f_frsize / 1e9, 2),
                       mount_is_separate=os.stat(root).st_dev != os.stat('/').st_dev)
    entries = {}
    for e in sorted(os.listdir(root))[:100]:
        p = os.path.join(root, e)
        if e == 'pmdata':
            continue
        b, n, trunc = _du(p) if os.path.isdir(p) else (os.lstat(p).st_size, 1, False)
        entries[e] = dict(bytes=b, files=n, truncated=trunc)
    out['existing_entries'] = entries
    fx = os.path.join(root, 'pmdata', '_storage_check')
    os.makedirs(fx, exist_ok=True)
    prior = []
    for f in sorted(os.listdir(fx)):
        if f.endswith('.json'):
            try:
                m = json.load(open(os.path.join(fx, f)))
                blob = os.path.join(fx, m['blob'])
                h = hashlib.sha256(open(blob, 'rb').read()).hexdigest() if os.path.exists(blob) else None
                prior.append(dict(run=m['run'], utc=m['utc'], sha_ok=h == m['sha256']))
            except Exception as e:  # noqa: BLE001
                prior.append(dict(file=f, error=type(e).__name__))
    run_id = uuid.uuid4().hex[:12]
    data = os.urandom(FIX_MB * 1024 * 1024)
    sha = hashlib.sha256(data).hexdigest()
    blob = f'fixture_{run_id}.bin'
    t0 = time.monotonic()
    with open(os.path.join(fx, blob), 'wb') as fh:
        fh.write(data); fh.flush(); os.fsync(fh.fileno())
    w_s = time.monotonic() - t0
    rb = hashlib.sha256(open(os.path.join(fx, blob), 'rb').read()).hexdigest()
    with open(os.path.join(fx, f'run_{out["utc"]}_{run_id}.json'), 'w') as fh:
        json.dump(dict(run=run_id, utc=out['utc'], blob=blob, sha256=sha,
                       deployment=os.environ.get('RAILWAY_DEPLOYMENT_ID')), fh)
        fh.flush(); os.fsync(fh.fileno())
    out.update(run=run_id, write_mb_s=round(FIX_MB / max(w_s, 1e-6), 1), readback_ok=rb == sha,
               prior_runs=prior, persistence_proven=bool(prior) and all(p.get('sha_ok') for p in prior),
               pmdata_key_present=bool(os.environ.get('PMDATA_API_KEY')))
    out['ok'] = out['readback_ok'] and (not prior or out['persistence_proven'])
    return out


if __name__ == '__main__':
    r = run()
    print('L5_RESEARCH_STORAGE_CHECK ' + json.dumps(r, separators=(',', ':')), flush=True)
    sys.exit(0 if r['ok'] else 1)
