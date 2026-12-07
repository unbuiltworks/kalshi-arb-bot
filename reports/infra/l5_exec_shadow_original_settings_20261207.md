# l5-exec-shadow: original Railway settings (before the storage check, 2026-12-07)

Service `5dced43a-b6b2-4ba9-8126-c9918072ac73`, env production `f3642d27-26dc-4e21-9170-bc76290c076f`.
Volume `ff0d0f00-5073-4eb4-be9e-c3e3441f994a` (`l5-research-state`, 256 GB) at `/state/l5-research`. Unchanged.

| setting | original | storage check |
|---|---|---|
| source | last deploy `1fa8f641bd3f8317c7b953f794a8c425b3a61e8e` (branch `claude/l5-execution-instrumentation-io6nzi`, status SKIPPED 2026-09-21; no running deployment) | `dev/l5-research-storage-check` @ `7f39246640c74fabbe34e5d00b2a6e89bd63e87b` |
| build.dockerfilePath | `deploy/l5_exec_shadow/Dockerfile` | `deploy/l5_research_storage_check/Dockerfile` |
| deploy.startCommand | `python3 -m src.l5_research_supervisor --state-root /state/l5-research` | `python3 -I /app/storage_check.py` |
| deploy.restartPolicyType | `NEVER` | `NEVER` (rewritten, same value) |
| build.watchPatterns | `["deploy/_promote/l5-exec-shadow"]` | `["deploy/l5_research_storage_check/**"]` |
| var RAILWAY_CONFIG_PATH | value redacted to this session (existed) | `deploy/l5_research_storage_check/railway.json` |
| var RAILWAY_DOCKERFILE_PATH | value redacted to this session (existed) | `deploy/l5_research_storage_check/Dockerfile` |

The two variables' original values could not be read (OAuth redaction). Restore them from the Railway dashboard history if
needed. The original Dockerfile path suggests `deploy/l5_exec_shadow/Dockerfile`. That path is absent from current branches,
which is why the first build failed.

The service variables contain no venue/trading credentials (names only: PYTHONUNBUFFERED, RAILWAY_*), so the service
cannot submit orders under either configuration.
