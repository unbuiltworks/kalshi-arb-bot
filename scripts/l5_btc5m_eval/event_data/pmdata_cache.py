"""Durable, content-addressed PMData raw-parquet cache on a dedicated git orphan branch.

Branch `data/pmdata-raw` layout (see PMDATA_CACHE.md):
    polymarket_us/{type}/{YYYY}/{MM}/{DD}/{slug}.parquet
    MANIFEST.jsonl   one row per file: url, type, date, slug, bytes, sha256, fetched_utc, ledger_row_id [, refetch]

The local working copy is a sparse, blob-filtered clone: only MANIFEST.jsonl is checked out up front and
parquet blobs are materialized on lookup. Nothing in this module talks to api.pmdata.dev.

PUSH SAFETY: raw PMData files are licensed. `put()` commits locally always, but pushes only when the
environment variable PMDATA_CACHE_PUSH_PRIVATE_CONFIRMED=1 is set (the operator asserts the remote is a
private repository). Otherwise the result says pushed=False and the commit stays local.

API:
    ensure_local(root, remote=None) -> root          sparse fetch/checkout (creates the orphan branch if absent)
    lookup(type, date, slug, root=...) -> row|None   manifest row + 'local_path', sha256-verified
    put(file, type, date, slug, sha256, ...) -> row  verify sha, store, append manifest, commit, push with retry
"""
import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
BRANCH = 'data/pmdata-raw'
DEFAULT_ROOT = os.path.join(REPO_ROOT, 'data', 'pmdata-cache')
MANIFEST = 'MANIFEST.jsonl'
PREFIX = 'polymarket_us'
TYPES = ('l2', 'trades')
PUSH_ENV = 'PMDATA_CACHE_PUSH_PRIVATE_CONFIRMED'
REMOTE_ENV = 'PMDATA_CACHE_REMOTE'
TRAILER_ENV = 'PMDATA_CACHE_COMMIT_TRAILER'   # optional text appended to cache commit messages
MANIFEST_FIELDS = ('url', 'type', 'date', 'slug', 'bytes', 'sha256', 'fetched_utc', 'ledger_row_id')
README = """# data/pmdata-raw

Content-addressed PMData raw parquet cache. Written only by scripts/l5_btc5m_eval/event_data/pmdata_cache.py.
Layout: polymarket_us/{type}/{YYYY}/{MM}/{DD}/{slug}.parquet; MANIFEST.jsonl holds one row per file
(url, type, date, slug, bytes, sha256, fetched_utc, ledger_row_id). Licensed data: private remotes only.
"""


class CacheError(RuntimeError):
    pass


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def rel_path(kind, date, slug):
    if kind not in TYPES:
        raise CacheError('unknown type %r' % kind)
    y, m, d = date.split('-')
    if '/' in slug or '..' in slug:
        raise CacheError('bad slug %r' % slug)
    return '/'.join((PREFIX, kind, y, m, d, slug + '.parquet'))


def _git(root, *args, check=True, env=None):
    e = dict(os.environ)
    e.update({'GIT_TERMINAL_PROMPT': '0'})
    if env:
        e.update(env)
    r = subprocess.run(('git', '-C', root) + args, capture_output=True, text=True, env=e)
    if check and r.returncode != 0:
        raise CacheError('git %s failed: %s' % (' '.join(args[:2]), r.stderr.strip()[-400:]))
    return r


def default_remote():
    if os.environ.get(REMOTE_ENV):
        return os.environ[REMOTE_ENV]
    r = subprocess.run(('git', '-C', REPO_ROOT, 'remote', 'get-url', 'origin'), capture_output=True, text=True)
    return r.stdout.strip()


def _msg(subject):
    t = os.environ.get(TRAILER_ENV, '').strip()
    return subject + ('\n\n' + t if t else '')


def _ident(root):
    for k, v in (('user.name', 'pmdata-cache'), ('user.email', 'pmdata-cache@localhost')):
        if not _git(root, 'config', k, check=False).stdout.strip():
            _git(root, 'config', k, v)


def ensure_local(root=DEFAULT_ROOT, remote=None, fetch=True):
    """Sparse fetch/checkout of `data/pmdata-raw` into `root`. Creates the orphan branch locally if the remote
    has none (it is pushed by the first put() when pushing is confirmed). Idempotent."""
    remote = remote or default_remote()
    if not os.path.isdir(os.path.join(root, '.git')):
        os.makedirs(root, exist_ok=True)
        _git(root, 'init', '-q')
        _git(root, 'remote', 'add', 'origin', remote)
        _git(root, 'config', 'core.sparseCheckout', 'true')
        _git(root, 'config', 'extensions.partialClone', 'origin', check=False)
        _ident(root)
    _ident(root)
    _git(root, 'sparse-checkout', 'set', '--no-cone', '/' + MANIFEST, '/README.md')
    have_remote = False
    if fetch:
        r = _git(root, 'fetch', '-q', '--filter=blob:none', 'origin',
                 '+refs/heads/%s:refs/remotes/origin/%s' % (BRANCH, BRANCH), check=False)
        if r.returncode != 0:      # some local remotes refuse filters; retry plain
            r = _git(root, 'fetch', '-q', 'origin', '+refs/heads/%s:refs/remotes/origin/%s' % (BRANCH, BRANCH),
                     check=False)
        have_remote = r.returncode == 0
    head = _git(root, 'rev-parse', '--verify', '-q', 'refs/heads/' + BRANCH, check=False).returncode == 0
    if not head and have_remote:
        _git(root, 'checkout', '-q', '-B', BRANCH, 'refs/remotes/origin/' + BRANCH)
    elif not head:
        _git(root, 'checkout', '-q', '--orphan', BRANCH)
        with open(os.path.join(root, MANIFEST), 'w'):
            pass
        with open(os.path.join(root, 'README.md'), 'w') as fh:
            fh.write(README)
        _git(root, 'add', MANIFEST, 'README.md')
        _git(root, 'commit', '-q', '-m', _msg('Initialize PMData raw cache branch (empty manifest)'))
    else:
        _git(root, 'checkout', '-q', BRANCH)
        if have_remote:
            _git(root, 'rebase', '-q', 'refs/remotes/origin/' + BRANCH, check=False)
    return root


def read_manifest(root=DEFAULT_ROOT):
    p = os.path.join(root, MANIFEST)
    if not os.path.exists(p):
        return []
    with open(p) as fh:
        return [json.loads(x) for x in fh if x.strip()]


def _find(rows, kind, date, slug):
    for r in reversed(rows):
        if r['type'] == kind and r['date'] == date and r['slug'] == slug:
            return r
    return None


def local_hit(kind, date, slug, root=DEFAULT_ROOT):
    """Local-only check (no git operations): manifest row whose file is present with the right sha256."""
    r = _find(read_manifest(root), kind, date, slug)
    if not r:
        return None
    p = os.path.join(root, rel_path(kind, date, slug))
    if os.path.exists(p) and sha256_file(p) == r['sha256']:
        return dict(r, local_path=p)
    return None


def lookup(kind, date, slug, root=DEFAULT_ROOT):
    """Manifest lookup; materializes the parquet from the branch (sparse checkout add) if not yet local.
    -> manifest row + local_path, or None. Raises CacheError on a sha256 mismatch."""
    hit = local_hit(kind, date, slug, root)
    if hit:
        return hit
    r = _find(read_manifest(root), kind, date, slug)
    if not r:
        return None
    rp = rel_path(kind, date, slug)
    _git(root, 'sparse-checkout', 'add', '/' + rp)
    _git(root, 'checkout', '-q', '--', rp, check=False)
    p = os.path.join(root, rp)
    if not os.path.exists(p):
        raise CacheError('manifest lists %s but the blob could not be materialized' % rp)
    got = sha256_file(p)
    if got != r['sha256']:
        raise CacheError('sha256 mismatch for %s: manifest %s, file %s' % (rp, r['sha256'], got))
    return dict(r, local_path=p)


def push_allowed():
    return os.environ.get(PUSH_ENV) == '1'


def push(root=DEFAULT_ROOT, retries=4, sleep=time.sleep):
    """Push the branch with retry; on rejection fetch + rebase and try again. -> True on success."""
    for i in range(retries + 1):
        r = _git(root, 'push', '-q', 'origin', 'HEAD:refs/heads/' + BRANCH, check=False)
        if r.returncode == 0:
            return True
        if i < retries:
            sleep(2 ** (i + 1))
            if _git(root, 'fetch', '-q', 'origin', '+refs/heads/%s:refs/remotes/origin/%s' % (BRANCH, BRANCH),
                    check=False).returncode == 0:
                _git(root, 'rebase', '-q', 'refs/remotes/origin/' + BRANCH, check=False)
    return False


def put(file, kind, date, slug, sha256, url=None, fetched_utc=None, ledger_row_id=None, refetch=False,
        root=DEFAULT_ROOT, do_push=None, sleep=time.sleep):
    """Verify sha256, store at the canonical path, append MANIFEST.jsonl, commit, push (if confirmed private).
    An identical entry already present is a no-op (dedup); a different sha256 for the same key is refused."""
    got = sha256_file(file)
    if got != sha256:
        raise CacheError('sha256 mismatch: expected %s, file %s' % (sha256, got))
    rows = read_manifest(root)
    prev = _find(rows, kind, date, slug)
    if prev:
        if prev['sha256'] != sha256:
            raise CacheError('different content already cached for %s %s %s' % (kind, date, slug))
        return dict(prev, dedup=True, pushed=None)
    rp = rel_path(kind, date, slug)
    dst = os.path.join(root, rp)
    _git(root, 'sparse-checkout', 'add', '/' + rp)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.abspath(file) != os.path.abspath(dst):
        shutil.copyfile(file, dst + '.part')
        os.replace(dst + '.part', dst)
    row = dict(url=url or 'https://api.pmdata.dev/v1/' + rp, type=kind, date=date, slug=slug,
               bytes=os.path.getsize(dst), sha256=sha256,
               fetched_utc=fetched_utc or dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
               ledger_row_id=ledger_row_id)
    if refetch:
        row['refetch'] = True
    assert not any(k.lower() in ('api_key', 'headers', 'authorization') for k in row)
    with open(os.path.join(root, MANIFEST), 'a') as fh:
        fh.write(json.dumps(row, sort_keys=True) + '\n')
    _git(root, 'add', '--sparse', MANIFEST, rp)
    _git(root, 'commit', '-q', '-m', _msg('Cache %s %s %s (sha256 %s)' % (kind, date, slug, sha256[:12])))
    do_push = push_allowed() if do_push is None else do_push
    pushed = push(root, sleep=sleep) if do_push else False
    return dict(row, dedup=False, pushed=pushed, local_path=dst)


def link_legacy(root=DEFAULT_ROOT, out=os.path.join(REPO_ROOT, 'data', 'pmdata')):
    """Symlink locally materialized files into the legacy data/pmdata/{type}/{YYYY-MM-DD}/{slug}.parquet layout
    used by hbt_benchmark.pmdata_windows and the completion-gate scripts. -> number of links."""
    n = 0
    for r in read_manifest(root):
        src = os.path.join(root, rel_path(r['type'], r['date'], r['slug']))
        if not os.path.exists(src):
            continue
        dst = os.path.join(out, r['type'], r['date'], r['slug'] + '.parquet')
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if not os.path.lexists(dst):
            os.symlink(src, dst)
            n += 1
    return n


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('cmd', choices=('ensure', 'lookup', 'list', 'link-legacy', 'push'))
    ap.add_argument('--root', default=DEFAULT_ROOT)
    ap.add_argument('--type')
    ap.add_argument('--date')
    ap.add_argument('--slug')
    a = ap.parse_args()
    if a.cmd == 'ensure':
        print(ensure_local(a.root))
    elif a.cmd == 'lookup':
        print(json.dumps(lookup(a.type, a.date, a.slug, a.root)))
    elif a.cmd == 'list':
        for r in read_manifest(a.root):
            print(json.dumps(r, sort_keys=True))
    elif a.cmd == 'link-legacy':
        print(link_legacy(a.root))
    elif a.cmd == 'push':
        if not push_allowed():
            raise SystemExit('refused: set %s=1 only if the remote is private (licensed data)' % PUSH_ENV)
        print(push(a.root))
