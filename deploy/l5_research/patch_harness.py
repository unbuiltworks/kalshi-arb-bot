"""Adapts the vendored C6 ablation entry point to the image (no git): _code_ref trees come from
<root>/refs/<sha>/ (byte-exact traced copies), copied to the temp dir with this harness file added."""
import sys
p = sys.argv[1]
s = open(p).read()
old_root = '''    wt = os.path.join(td, "ref_" + ref)
    subprocess.check_call(["git", "-C", str(ROOT), "worktree", "add", "-q", "--detach", wt, ref])
    shutil.copy'''
new_root = '''    wt = os.path.join(td, "ref_" + ref)
    # l5-research image: no git; vendored byte-exact tree of `ref` (see refs/PINS)
    src = ROOT / "refs" / ref
    if not (src / "src").is_dir():
        raise SystemExit("ABLATION_FAILED no vendored tree for _code_ref %s" % ref)
    shutil.copytree(src, wt)
    shutil.copy'''
old_rm = '''            import subprocess
            for ref in groups:
                if ref is not None:
                    subprocess.call(["git", "-C", str(ROOT), "worktree", "remove", "--force",
                                     os.path.join(td, "ref_" + ref)])'''
new_rm = '''            pass  # l5-research image: copied trees are removed with the temp dir'''
assert s.count(old_root) == 1 and s.count(old_rm) == 1
s = s.replace(old_root, new_root).replace(old_rm, new_rm)
open(p, "w").write(s)
