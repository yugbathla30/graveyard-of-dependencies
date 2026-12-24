# Graveyard of Dependencies

**Your dependencies have a lifecycle. Know when it's ending.**

![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)

Graveyard of Dependencies is dependency maintenance-health intelligence for npm and PyPI. Point it at a public GitHub repository, upload a manifest
(`package.json`, `requirements*.txt` or `pyproject.toml`, with its lock file), or run the CLI on a local folder. It reads registry metadata, repository activity and known
vulnerabilities, then gives each direct dependency a 0 to 100 Dependency Vitality Index (DVI) with the evidence behind the number, a confidence
figure, and separate deterioration findings. It runs as one small Python process with a built-in web app, a CLI, and a GitHub Action that can fail a build.

<table>
  <tr>
    <td><img src="docs/images/overview.png" alt="Overview page: totals, classification counts, recent scans and the DVI trend"></td>
    <td><img src="docs/images/project.png" alt="Project page: overall DVI, risk summary and the dependency table"></td>
  </tr>
  <tr>
    <td><img src="docs/images/package.png" alt="Package page: DVI, component score breakdown with evidence, history and alternatives"></td>
    <td><img src="docs/images/package-express.png" alt="A healthy package: every score component explained with concrete evidence"></td>
  </tr>
</table>

## Why

- **Inactivity is not abandonment.** A small library that has been quiet for years may be finished, not dead. The scorer looks at whether people are waiting for something:
  `once` is silent and has almost no open issues, `react-scripts` is silent and has over two thousand. Finished and mature packages get a lowest score for some components, and
  deterioration (release drought, commit decline, maintainer disappearance) is reported separately from the score instead of being folded in.
- **Evidence over labels.** Every score lists the numbers behind it: days since the last release against the package's usual cadence, commits in the last year,
  how many people made them, advisory ids and whether a fix exists. Nothing is shown as a bare grade.
- **Confidence over false precision.** Missing data is never treated as zero. A component with no data is left out and the confidence figure drops, so a flaky upstream
  response cannot quietly drag a package down. With too little data the package is classified `insufficient_data` rather than guessed at.

## Features

- Scans npm and PyPI manifests from an upload, a public GitHub repository, or the CLI.
- Reads the version you have installed from the lock file (npm, yarn, pnpm, Bun, Poetry, uv, PDM), then expands production dependencies a couple of levels deep.
  Without a lock file it assumes the newest version your constraint allows, and says so.
- Ignores bots. Commits by Dependabot or Renovate do not make an unmaintained package look alive.
- Notices packages that were left behind in a busy repository, such as `babel-core` after it became `@babel/core`.
- Scores each package on seven components: release freshness, commit activity, contributor diversity, responsiveness, maintainer continuity, security, and repository status.
- Reports deterioration findings (release drought, commit decline, maintainer disappearance, and similar), kept separate from the DVI.
- Shows a dependency table, a dependency graph with blast radius, and a per-package score history.
- Suggests alternatives from a curated list plus registry search, ranked by similarity and health. It does not claim API compatibility.
- Re-scans monitored projects on a schedule and records alerts when a package's classification drops, when it is deprecated or archived, when a new vulnerability appears, or when deterioration rises to high.
- Checks a single package on demand before you adopt it.
- Exports a Markdown or JSON report per project.
- Runs as a web app, as a CLI for local checks, and as a GitHub Action.

## Quick start

Requirements: Python 3.10 or newer. Node.js 22 is needed only to rebuild the web app.

```bash
python3 -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r backend/requirements.txt

export GITHUB_TOKEN=ghp_...          # strongly recommended, see below (no scopes needed)
cd backend && python run.py          # open http://127.0.0.1:8000
```

The web app ships pre-built in `backend/app/static`, so no Node.js step is needed to run it. Rebuild it only after changing the frontend:
`cd frontend && npm ci && npm run build`.

The interactive API docs are at `http://127.0.0.1:8000/api/docs` (disabled when `GRAVEYARD_API_TOKEN` is set). The database is created at
`backend/data/graveyard.db` on first start, and migrations run automatically.

### Why `GITHUB_TOKEN` matters

GitHub's unauthenticated REST API allows 60 requests per hour per IP. A repository scan makes several requests per repository, so without a token a scan runs out of
quota after a few repositories. The rest are then scored without repository signals, and the scan is marked partially completed.

With a token:

- GraphQL is used, with three repositories per query. Issue, pull request and contributor data also become available, which the REST path cannot provide.
- Transitive dependencies get repository signals too. Without a token, only direct dependencies do.

The token only reads public repositories. A classic token with no scopes, or a fine-grained token with no permissions granted, is enough. Do not give it write access.

## Docker

```bash
cp .env.example .env     # optional: edit to set GITHUB_TOKEN and other settings
docker compose up --build
```

Then open `http://localhost:8000`. Data is kept in the `graveyard-data` volume. The container has a 512 MB memory limit and restarts unless stopped. The image runs as a
non-root user and has a health check on `/api/v1/health`.

To use Postgres instead of SQLite, see the comments in `docker-compose.yml`. The `psycopg` driver is not in the image by default and must be added (see [Limitations](#limitations)).

## Configuration

Settings are read from environment variables. Empty values count as unset. In `backend/app/core/config.py` (`Settings.from_env`), a number that fails to parse, or is below its
minimum, is ignored and the default is used.

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./data/graveyard.db` | SQLAlchemy URL. SQLite runs in WAL mode. Postgres needs `psycopg`. |
| `GITHUB_TOKEN` | unset | GitHub token for repository signals. See above. |
| `GRAVEYARD_API_TOKEN` | unset | When set, `/api/v1` requires `Authorization: Bearer <token>` (except `GET /api/v1/health`) and the API docs are disabled. |
| `GRAVEYARD_CACHE_TTL_HOURS` | `24` | How long registry and repository data is reused before a fresh fetch. |
| `GRAVEYARD_MAX_UPLOAD_BYTES` | `1000000` | Maximum size of each uploaded manifest. |
| `GRAVEYARD_MAX_FILES` | `10` | Maximum number of manifests in one upload. |
| `GRAVEYARD_SCAN_CONCURRENCY` | `2` | Scans that run at the same time. |
| `GRAVEYARD_FETCH_CONCURRENCY` | `8` | Simultaneous upstream fetches per scan. |
| `GRAVEYARD_HTTP_TIMEOUT` | `15.0` | Timeout per upstream request, in seconds. |
| `GRAVEYARD_MAX_DEPENDENCIES` | `500` | Direct dependencies assessed per scan. Extras are dropped with a warning. |
| `GRAVEYARD_TRANSITIVE_DEPTH` | `2` | How many levels of production dependencies to expand. `0` disables expansion. |
| `GRAVEYARD_MAX_GRAPH_NODES` | `400` | Total packages in one dependency graph. |
| `GRAVEYARD_RATE_LIMIT_PER_MIN` | `10` | Requests per minute per client IP on scan, rescan and check routes. |
| `GRAVEYARD_MONITOR_POLL_SECONDS` | `300` | How often the scheduler checks for due re-scans. |
| `GRAVEYARD_OSV_ENABLED` | `true` | Set to `false` to skip vulnerability lookups. Values `1`, `true`, `yes`, `on` enable it; anything else disables it. |
| `GRAVEYARD_STATIC_DIR` | `backend/app/static` | Directory with the built web app. |
| `GRAVEYARD_LOG_LEVEL` | `INFO` | Python log level name. |
| `GRAVEYARD_HOST` | `127.0.0.1` | Read by `run.py` only. The Docker image sets `0.0.0.0`. |
| `GRAVEYARD_PORT` | `8000` | Read by `run.py` only. |

`GRAVEYARD_HOST` and `GRAVEYARD_PORT` are not in `Settings`. They only affect `python run.py`. Full list with comments: [`.env.example`](.env.example).

## CLI

The CLI runs the same pipeline without the web server. Run it from `backend/`:

```bash
cd backend
python -m app.cli scan ../my-project                       # a directory (scans manifests inside it)
python -m app.cli scan ../my-project/package.json          # a single manifest
python -m app.cli scan https://github.com/OWNER/REPO       # a public GitHub repository
python -m app.cli scan ../my-project --json                # machine-readable output
python -m app.cli scan ../my-project --fail-under 40       # exit 1 if any direct dependency is below 40
python -m app.cli scan ../my-project --ignore request      # report it, but never fail because of it
python -m app.cli scan ../my-project --summary report.md   # append a Markdown summary to a file
python -m app.cli scan ../my-project --db ./data/cli.db    # keep the results in a SQLite file
```

Lock files next to the manifests are used automatically. The output says which ones, or that none was found.

Without `--db` the CLI uses a temporary database and deletes it afterwards.

| Exit code | Meaning |
|---|---|
| `0` | Scan ran and no policy failed |
| `1` | Policy failure: a direct dependency has DVI below `--fail-under` (when given), is deprecated, or has a critical vulnerability, and is not listed in `--ignore` |
| `2` | Usage error, or the scan failed |

Policy failures are printed to stderr as `FAIL <package>: <reasons>`. Warnings from partial data go to stderr as `warning: ...` lines and do not change the exit code. A package with
insufficient data never fails because of its DVI, so an outage at GitHub or OSV cannot break your build. `limited data` in the notes marks a score that rests on less than three quarters
of the evidence.

## GitHub Action

[`action.yml`](action.yml) is a composite action named "Graveyard dependency check". It sets up Python 3.12, installs the backend requirements, and runs the CLI against the
checked-out workspace.

| Input | Default | Purpose |
|---|---|---|
| `path` | `.` | Path to scan, relative to the repository root |
| `fail-under` | `40` | Fail when any direct dependency has DVI below this value (0 to 100) |
| `ignore` | none | Packages that never fail the check, separated by commas, spaces or new lines. `npm:name` or `pypi:name` limits an entry to one ecosystem. They stay in the results |
| `github-token` | `${{ github.token }}` | Token used for GitHub lookups |

```yaml
name: dependency-health
on: pull_request

jobs:
  dvi:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: yugbathla30/graveyard-of-dependencies@v1
        with:
          path: .
          fail-under: "40"
          ignore: request, npm:tslint   # known, being replaced
```

The results are also shown as a table on the job's summary page.

The action must run after `actions/checkout`, because it scans files in the workspace. The job also fails on deprecated or critical-vulnerability packages, whatever
`fail-under` is set to.

## How scoring works

Summary only. See [docs/SCORING.md](docs/SCORING.md) for the exact components, interpolation points, caps, floors for quiet packages, confidence rules, deterioration findings and a worked example.

- The score describes the version you use, not just the package. Commits by bots are not counted.
- Seven components, weights `0.20` (release freshness), `0.15` (commit activity, contributor diversity, responsiveness, maintainer continuity, security) and `0.05` (repository status).
- Each component is 0 to 100, built from interpolated thresholds. A missing component is left out and the other weights are renormalised.
- Caps: deprecated at most 15; repository archived or disabled at most 25; malicious version at most 5; critical vulnerability at most 59; high-severity vulnerability at most 79; left behind in an active repository at most 49; repository gone and no release for two years at most 49.
- Classification: healthy (80 or more), stable (60 or more), at risk (40 or more), critical (20 or more), dormant (below 20), or insufficient data when less than 35% of the weight has data or nothing is known about activity in the repository.
- Deterioration is reported beside the DVI and does not change it.
- The project's overall DVI is a confidence-weighted mean over its direct dependencies.

## Architecture

One process serves the API and the web app, and runs scans as asyncio tasks. State lives in SQLite (WAL mode) or optionally Postgres.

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

- **No separate services.** No Redis, no Celery, no worker process. A restart puts unfinished scans back in the queue.
- **Single-flight.** Concurrent scans that need the same package share one request.
- **Bounded inputs.** Upload size and count, dependency count, graph size, response sizes and rate limits are all capped.
- **Fixed outbound hosts.** Five public endpoints only; users cannot choose a host.
- **Few runtime dependencies.** FastAPI, uvicorn, SQLAlchemy, Alembic, httpx, packaging, python-multipart, and tomli on Python 3.10. No pandas, numpy, networkx or requests.

Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [docs/DESIGN.md](docs/DESIGN.md).

### Postgres (optional)

Set `DATABASE_URL` to a SQLAlchemy URL such as `postgresql+psycopg://USER:PASSWORD@HOST:5432/DBNAME`, and install the driver first:

```bash
pip install "psycopg[binary]>=3.1"
```

The driver is not in `backend/requirements.txt`, so it is not installed by default. The test suite runs on SQLite only.

## Performance

Graveyard of Dependencies is a single process with no separate workers. Measured on one real scan: a project with 9 direct and 91 total packages took about 19 seconds and peaked
near 110 MB RSS. Scans of three projects with 370 to 500 direct dependencies peaked at 120 to 215 MB. The built web app's main JavaScript bundle is about 30 KB gzipped. These are single measurements, not benchmarks.
`docker-compose.yml` sets a 512 MB memory limit for the app container. Registry records are kept compressed and are reduced to the needed fields while they are read, because some of them (`vite`, `next`) have tens of megabytes.

## Project layout

```
backend/
  run.py                 start the server (python run.py)
  app/
    main.py              app factory, routes for the SPA and security headers
    cli.py               python -m app.cli scan ...
    core/                config (Settings), security (URL parsing), rate limit
    api/v1/              JSON routes
    workers/             job runner, scan pipeline, assessor, scheduler
    services/            providers (npm, PyPI, GitHub, OSV), parsers, versions,
                         scoring, detection, graph, monitoring, alternatives
    db/                  SQLAlchemy models and session helpers
    static/              built web app (generated)
  migrations/            Alembic migrations
  tests/                 unit and integration tests
frontend/                Preact + Vite web app (builds into backend/app/static)
docs/                    architecture, design, scoring, data sources, API, testing
action.yml               GitHub composite action
docker-compose.yml       app service, optional postgres profile
ci/github-actions-ci.yml  CI workflow (inactive copy; see docs/TESTING.md)
```

The Dockerfile is `backend/Dockerfile`; its build context is the repository root.

## Documentation

- [docs/README.md](docs/README.md): index of all documents
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): components, scan pipeline, caching, data model, security
- [docs/DESIGN.md](docs/DESIGN.md): module design and interfaces
- [docs/SCORING.md](docs/SCORING.md): the DVI, its components, and deterioration findings
- [docs/DATA_SOURCES.md](docs/DATA_SOURCES.md): each upstream service, its fields, limits and failure behavior
- [docs/API.md](docs/API.md): REST reference
- [docs/TESTING.md](docs/TESTING.md): test suites and how to add a test
- [docs/PRODUCT_BRIEF.md](docs/PRODUCT_BRIEF.md): original product brief and ideation
- [SECURITY.md](SECURITY.md): reporting a vulnerability and the security model

## Testing

```bash
pip install -r backend/requirements-dev.txt
cd backend && python -m pytest -q            # 2,500 tests

cd frontend && npm ci
npm test                                     # Vitest, 106 tests
npx tsc --noEmit                             # type check
```

All tests run without network access. See [docs/TESTING.md](docs/TESTING.md).

## Limitations

- **Scores are heuristics.** The DVI is a transparent combination of observed signals with fixed thresholds. It is not a calibrated probability of abandonment, and it makes no predictions about individual people.
- **GitHub is used only for repository signals.** Registry metadata comes from npm and PyPI. A package with no linked public repository gets no repository components.
- **Vulnerabilities need OSV.** With `GRAVEYARD_OSV_ENABLED=false`, or when OSV is unreachable, the security component is missing and the scan is partial.
- **PyPI transitive dependencies come from the latest release's `requires_dist`.** They are not taken from the version you resolved, so transitive results for PyPI can differ.
- **Transitive repository signals need `GITHUB_TOKEN`.** Without it, only direct dependencies get them.
- **GitHub scans are bounded.** At most 25 manifests and 500 direct dependencies per scan. When GitHub truncates the file tree of a very large repository, root-level manifests are still found, but deeper ones may be missed.
- **Public repositories only.** Private repositories and other hosts (GitLab, Bitbucket) are not supported.
- **Lock files are read, not resolved.** Without one, versions are the newest your constraints allow, which may not be what you have installed. `requirements.txt` has no lock file, so pin versions there. Nothing is installed.
- **Catalogs.** A `catalog:` version (pnpm, Bun, yarn) is only known when a lock file is present.
- **Auth is one optional bearer token.** There are no user accounts. The rate limit is in memory, per IP, and resets on restart. Put a reverse proxy with TLS in front of it if it is exposed.
- **Postgres is not covered by the test suite.** It needs `psycopg`, which is not in the default requirements.
