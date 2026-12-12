# Full-suite regression against the 43-id baseline (97ada50a5, REGRESSION_BASELINE_e8fe8226.txt)

One full run at 749f362f0 (worktree with data/, unique basetemp, retention none):
31 failed, 14 errors, 26537 passed, 34 skipped, 1 xfailed (19 min 38 s).

* All 43 baseline ids still fail (none fixed, none missing).
* 2 new failures, both from the new module not being copied into the lane image:
  tests/test_l5_btc5m_dockerfile_import_closure.py::test_every_transitive_src_import_is_copied and
  tests/test_l5_btc5m_image_deps.py::test_lazy_src_imports_on_the_live_path_are_shipped.
  Fixed at 5619fd818d20c3a7f22180fb9ac29f39fe0ef196 (one COPY line in deploy/l5_btc5m_live/Dockerfile); both files plus the mode's tests then
  pass (91 passed). Net: **0 new failures** against the baseline at 5619fd818d20c3a7f22180fb9ac29f39fe0ef196. The other changes since 749f362f0
  touch only analysis/ and this Dockerfile line, so the full suite was not re-run.
