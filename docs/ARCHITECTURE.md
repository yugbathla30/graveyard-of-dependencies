# Architecture

Graveyard of Dependencies is one Python process. It serves a JSON API and a Preact single-page app
from the same FastAPI application, and it runs scans in the same process with asyncio. The database
is SQLite by default, and Postgres can be used through `DATABASE_URL`. There is no Redis, no Celery,
and no separate worker.

## 1. Components

| Component | Location | Role |
|---|---|---|
| App factory | `backend/app/main.py` (`create_app`) | Builds settings, engine, providers, runner, scheduler; registers routes, security headers, the SPA catch-all |
| Config | `backend/app/core/config.py` (`Settings`) | Reads environment variables; masks secrets in `repr` |
| API routers | `backend/app/api/v1/*.py` | `/api/v1` routes: system, projects, scans, packages, notifications |
| Shared API helpers | `backend/app/api/v1/common.py` | Auth check, per-IP rate limit, serializers, `summarize` |
| Job runner | `backend/app/workers/runner.py` (`JobRunner`, `SingleFlight`) | asyncio tasks for scans, bounded by a semaphore; single-flight for shared fetches |
| Scan pipeline | `backend/app/workers/pipeline.py` (`ScanRun`, `run_scan`) | Eight stages from discovery to report |
| Assessor | `backend/app/workers/assess.py` (`Assessor`) | Registry and repository fetch, cache, OSV, scoring, persistence of packages |
| Scheduler | `backend/app/workers/scheduler.py` | Queues re-scans for projects with monitoring enabled |
| Providers | `backend/app/services/providers/` | `HttpClient` (allowlist, retries, size caps) plus npm, PyPI, GitHub and OSV clients |
| Extraction | `backend/app/services/extract.py` | Pure transforms from provider JSON to signals |
| Parsers | `backend/app/services/parsers/` | `package.json`, `requirements*.txt`, `pyproject.toml`; lock files in `locks.py` |
| Versions | `backend/app/services/versions/` | Resolves constraints (npm semver, PEP 440 and Poetry syntax) |
| Scoring | `backend/app/services/scoring/dvi.py` | DVI and classification, pure functions |
| Detection | `backend/app/services/detection/deterioration.py` | Deterioration findings, pure functions |
| Graph | `backend/app/services/graph/blast_radius.py` | Depth from root, blast radius (ancestor count) |
| Monitoring | `backend/app/services/monitoring/alerts.py` | Alerts from differences between two scans |
| Alternatives | `backend/app/services/alternatives/` | Curated replacements plus similarity and health ranking |
| Persistence | `backend/app/db/models.py`, `session.py`, `backend/migrations/` | SQLAlchemy 2 models, Alembic migrations |
| CLI | `backend/app/cli.py` | `python -m app.cli scan ...` using the same pipeline on a temporary SQLite database |
| Frontend | `frontend/` (Preact, Vite) | Built into `backend/app/static` and served by FastAPI |

## 2. Diagram

```
                 +-----------------------------+
 browser ------> |  FastAPI app (one process)  |
 (Preact SPA)    |                             |
 API clients --> |  /api/v1/*   JSON routes    |      +------------------------+
                 |  /*          SPA files      |      | SQLite (WAL) or        |
                 |                             |<---->| Postgres (DATABASE_URL)|
                 |  +-----------------------+  |      | tables: projects,      |
                 |  | JobRunner (asyncio)   |  |      | scans, packages, ...   |
                 |  |  semaphore = scan     |  |      +------------------------+
                 |  |  concurrency (2)      |  |
                 |  |  SingleFlight cache   |  |
                 |  +----------+------------+  |
                 |             |               |
                 |  +----------v------------+  |
                 |  | Scan pipeline         |  |
                 |  | discover > parse >    |  |
                 |  | resolve > collect >   |  |
                 |  | vulns > score > report|  |
                 |  +----------+------------+  |
                 |             |               |
                 |  +----------v------------+  |
                 |  | HttpClient            |  |
                 |  | host allowlist,       |--+--> registry.npmjs.org
                 |  | retries, size caps    |  |--> pypi.org
                 |  +-----------------------+  |--> api.github.com
                 |                             |--> raw.githubusercontent.com
                 |  Scheduler (monitor loop)   |--> api.osv.dev
                 +-----------------------------+
```

The CLI (`python -m app.cli`) does not use HTTP. It calls the same `run_scan` pipeline in-process, against
a temporary SQLite file unless `--db` is given, and prints the result.

## 3. Scan pipeline

A scan is a row in `scans`. It moves through statuses `queued`, `running`, then one of `completed`,
`partially_completed` or `failed`. The `stage` column shows progress through these stages, in order:
`validating`, `discovering`, `parsing`, `resolving`, `collecting`, `vulnerabilities`, `scoring`,
`reporting`. The API returns the same list in `stages`.

1. **validating.** The request has already been checked when the scan was queued. This stage only
   records progress.
2. **discovering.** For a GitHub source: parse the repository URL, read the default branch and its
   recursive tree, choose manifests (depth up to 6, skipping vendor, build, test fixture and template directories, at most 25),
   and fetch each one (1 MB cap, `GRAVEYARD_FETCH_CONCURRENCY` in parallel), then the requirements files they name with `-r` or `-c`,
   and their lock files (5 MB cap, at most 10). For an upload: use the stored
   files and ignore unsupported names with a warning.
3. **parsing.** Parse each manifest. Skip dependencies that are folders of the project itself. Merge direct dependencies by (ecosystem, normalised name). When
   the same name appears in several sections, `prod` beats `optional`, then `peer`, then `dev`. Cap
   the list at `GRAVEYARD_MAX_DEPENDENCIES` (default 500).
4. **resolving.** Load each direct dependency from the registry (cache-aware) and resolve its constraint
   to a version: the locked one, or without a lock file the newest version the constraint allows. Then expand production dependencies transitively, up to `GRAVEYARD_TRANSITIVE_DEPTH`
   levels (default 2) and `GRAVEYARD_MAX_GRAPH_NODES` packages (default 400). For PyPI, the dependencies
   are those of the latest release.
5. **collecting.** Fetch GitHub repository signals. Direct dependencies always get them. Transitive ones
   get them only when a token is configured. Repositories are batched (3 per GraphQL query, 4 queries at a time).
   Whatever GitHub leaves out of an answer is asked for again (see [DATA_SOURCES.md](DATA_SOURCES.md) 4.2).
6. **vulnerabilities.** Query OSV for the resolved and the latest version of each package, in batches of 500. Skipped
   entirely when `GRAVEYARD_OSV_ENABLED` is false.
7. **scoring.** Compute the DVI (`score()`) of the version in use, which is stored with the project's dependency, and
   of the latest version, which is stored on the shared package row. Append a health
   snapshot when the result changed or the last snapshot is over an hour old.
8. **reporting.** Write `project_dependencies` rows (direct and transitive) and `dependency_edges`. Compute
   depth and blast radius. Compare with the previous completed scan of the project and write
   `notifications` for changes. Set the final status: `partially_completed` when any upstream call failed
   or was limited, otherwise `completed`.

Any unexpected exception marks the scan `failed` with a generic message. Details go to the log only.

On startup, `JobRunner.start()` resets scans left in `running` back to `queued` and submits every
queued scan. A restart therefore resumes work.

## 4. Caching, de-duplication and partial results

- **Package cache.** Each package row stores its registry fields and repository signals in `signals`,
  with its fetch time. A fresh row, with no error, not marked partial and scored by the current model, is reused for
  `GRAVEYARD_CACHE_TTL_HOURS` (default 24). Otherwise the package is fetched again.
- **Single-flight.** `SingleFlight` keys in-flight work by `("reg", ecosystem:name)`, `("gh", repo)`,
  `("osv", ...)`, and `("deps", ...)`. Concurrent scans that need the same item wait for one request.
  Successful results are kept while any scan is running, for up to 300 seconds. Failures are never kept.
- **Batching.** GitHub GraphQL: 3 repositories per request. OSV: 500 queries per `querybatch`, plus an
  in-process LRU of 2,000 advisory documents.
- **Vulnerability reuse.** OSV results for a version are stored in the package's signals. An unchanged
  package is not queried again until its cache entry is refreshed.
- **Partial flag.** `partial` is set on a package when a registry document was too large, a repository
  signal or an OSV result is missing, or a manifest could not be read. A scan is `partially_completed`
  when any of these happen. Each reason is recorded in the scan's `warnings`.
- **Missing is not zero.** A component with no data is left out of the average. Confidence falls
  instead, so the DVI is not pulled down by a temporary upstream failure.
- **Monitoring.** The scheduler polls every `GRAVEYARD_MONITOR_POLL_SECONDS` (default 300). It queues a
  scan for each enabled project whose `next_monitor_at` has passed and that has no queued or running scan.
  Missed periods are skipped rather than queued in a burst. Upload projects reuse the stored files, which move
  to the newest scan so that re-scans do not store them again.
- **Rate limit.** A token bucket per client IP (`GRAVEYARD_RATE_LIMIT_PER_MIN`, burst equal to the same
  number) guards `POST /projects/scan`, `POST /projects/{id}/rescan` and `POST /packages/check`.

## 5. Data model

Source: `backend/app/db/models.py`. Schema changes are Alembic migrations in `backend/migrations/versions/`.
`init_db()` runs `alembic upgrade head` each time the app or the CLI starts.

| Table | Key columns | Notes |
|---|---|---|
| `projects` | `id`, `name`, `source_type` (`github` or `upload`), `source_ref`, `created_at`, `monitor_enabled`, `monitor_interval_hours` (default 24; the API accepts 1 to 168), `next_monitor_at` | Unique (`source_type`, `source_ref`). `source_ref` is the canonical GitHub URL or `upload:<random id>`. |
| `scans` | `id`, `project_id`, `status`, `stage`, `progress_done`, `progress_total`, `created_at`, `started_at`, `finished_at`, `error`, `warnings` (JSON), `manifests` (JSON), `input` (JSON), `summary` (JSON) | `input` holds the uploaded manifest contents, and lock files reduced to names and versions; only the newest scan of an upload project has it. `summary` holds `overall_dvi` and a per-package snapshot used for diffs. |
| `packages` | `id`, `ecosystem` (`npm` or `pypi`), `normalized_name`, `display_name`, `latest_version`, `description`, `repo_url`, `signals` (JSON), `health` (JSON), `dvi`, `classification`, `confidence`, `deterioration_level`, `fetched_at`, `fetch_error` | Unique (`ecosystem`, `normalized_name`). `signals._registry` holds the cache metadata (versions, dependencies, OSV results per version). |
| `health_snapshots` | `package_id`, `observed_at`, `dvi`, `classification`, `confidence`, `deterioration_level`, `components` (JSON), `model_version` | Index on (`package_id`, `observed_at`). Used for the per-package history and the overview trend. |
| `project_dependencies` | `scan_id`, `project_id`, `package_id` (nullable), `name`, `ecosystem`, `constraint`, `resolved_version`, `dep_type`, `source_files` (JSON), `direct`, `depth`, `blast_radius`, `skipped_reason`, `dvi`, `classification`, `confidence`, `deterioration_level`, `vulns` (JSON), `locked` | One row per direct or transitive package per scan. Direct rows also cover skipped entries (git, path, url and similar). The health columns describe `resolved_version` and are null on scans made before migration `0002`. |
| `dependency_edges` | `scan_id`, `parent_package_id` (null for the root), `child_package_id` | Graph edges per scan. |
| `notifications` | `project_id`, `package_id`, `kind`, `message`, `created_at`, `read` | Kinds written by `diff_snapshots`: `classification_drop`, `deprecated`, `archived`, `new_vulnerability`, `deterioration`. |
| `alternative_cache` | `package_id` (unique), `items` (JSON), `computed_at` | Cached result of `/packages/{id}/alternatives`. |
| `vulnerabilities` | `osv_id` (unique), `data` (JSON), `fetched_at` | Defined in the models, but no code path writes to it. OSV results are stored in `packages.signals` instead. |

Deleting a project cascades to its scans, dependency rows and edges. Packages are shared across
projects, so they are not deleted with a project.

## 6. Failure handling

- Upstream failures become warnings and partial status, not scan failures, except where no usable
  input remains (no manifests found, or the repository cannot be read). Section 7 of
  `docs/DATA_SOURCES.md` lists each case.
- Every provider call has a timeout, up to three attempts with backoff, and a size cap.
- Exceptions inside a scan are caught at the top level. The stored error is a fixed, user-safe message.
- The API turns unhandled exceptions into HTTP 500 with the body `{"detail": "Internal server error."}`.
  Validation errors become 422 with a short message.
- A scoring failure for one package stores a warning and an error on that package. The rest of the scan
  continues.
- The health endpoint reports `db: error` when a trivial query fails, and it still returns HTTP 200.

## 7. Security

- **Outbound allowlist.** `HttpClient` refuses any host outside the five listed in `DATA_SOURCES.md`. It
  also refuses non-HTTPS URLs, explicit ports other than 443, and userinfo. A redirect is followed only for `GET`,
  only to the same host, and at most 3 times. Users cannot choose a host to fetch.
- **Repository URLs.** `parse_github_repo_url` accepts only `github.com` and `www.github.com`, with a
  strict owner and repository pattern. It rejects other schemes, userinfo, ports, IP literals, whitespace,
  control characters, and encoded characters in names. Inputs over 2,048 characters are rejected.
- **No code execution.** Manifests are read and parsed as text. Nothing is installed, imported or run. Lock
  files are only read for names and versions; no package manager runs.
- **Upload limits.** At most `GRAVEYARD_MAX_FILES` files (default 10), each at most
  `GRAVEYARD_MAX_UPLOAD_BYTES` (default 1,000,000 bytes; 5 MB for a lock file). The declared request size must fit within
  those limits plus 64 KB, or the request gets 413. Only supported manifest and lock file names are accepted (415
  otherwise), and content must be UTF-8. The multipart parser allows at most 1,000 files and 50 fields.
  Manifests larger than 2 MB are rejected by the parser.
- **Stored uploads.** Uploaded manifest contents are kept in `scans.input` so that a project can be
  re-scanned and monitored. Anyone who can read the database can read those files.
- **Token handling.** `Settings.__repr__` masks `github_token` and `api_token`. The health endpoint says
  only whether a GitHub token is set. The GitHub token is sent to `api.github.com` only, never to
  `raw.githubusercontent.com`.
- **Optional API token.** When `GRAVEYARD_API_TOKEN` is set, every `/api/v1` route except `GET /api/v1/health`
  requires `Authorization: Bearer <token>`. The comparison is constant time. The OpenAPI page at
  `/api/docs` and the schema at `/api/openapi.json` are disabled while the token is set.
- **Rate limiting.** Per client IP, on the three routes that trigger outbound work. The limit is in memory
  and resets on restart. Behind a reverse proxy, every client may appear as the proxy's address.
- **Response headers.** `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`,
  `X-Frame-Options: DENY`. Assets under `/assets` are sent with a one-year immutable cache header.
- **Static files.** The SPA catch-all resolves paths under the static directory only, and returns
  `index.html` for other paths. Paths beginning with `api/` return 404.
- **Not implemented.** No user accounts, no CORS policy (same-origin is assumed), no TLS termination
  (run behind a reverse proxy if exposed).
