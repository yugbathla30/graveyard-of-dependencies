# Testing

The project has two test suites: Python tests for the backend (pytest) and TypeScript tests for the web app (Vitest). Both run
without network access. A CI workflow that runs them on Python 3.10 and 3.12 is kept at `ci/github-actions-ci.yml`. It is stored outside `.github/workflows/` because GitHub Marketplace does not allow workflow files in an action's repository, so GitHub does not run it. To enable it in a fork, copy it to `.github/workflows/ci.yml`.

Counts at the time of writing, from the commands below:

| Suite | Command | Result |
|---|---|---|
| Backend | `cd backend && python -m pytest -q` | 2,500 passed in about 20 to 40 s (Python 3.10, 3.13 and 3.15) |
| Frontend | `cd frontend && npx vitest run` | 106 passed in 13 test files, about 2 s |

Counts change as tests are added, so treat these as a snapshot.

## 1. Running the tests

Backend:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements-dev.txt      # runtime requirements plus pytest, pytest-asyncio, respx
cd backend
python -m pytest -q                              # everything
python -m pytest tests/unit -q                   # pure logic only
python -m pytest tests/integration/test_api.py -q
python -m pytest -k "scoring and mature" -q      # by keyword
```

`backend/pytest.ini` sets `testpaths = tests` and `asyncio_mode = auto`, so `async def` tests and fixtures need no decorator.
CI runs the suite on Python 3.10 and 3.12.

Frontend:

```bash
cd frontend
npm ci
npm test                  # vitest run
npx vitest run            # the same
npx vitest                # watch mode
npx tsc --noEmit          # type check (CI runs this too; npm run typecheck is the same)
```

The frontend tests run in `happy-dom` (configured in `frontend/vite.config.ts`). `src/test-setup.ts` loads the jest-dom matchers and, after each test,
unmounts rendered components, restores stubbed globals and timers, clears `localStorage` and resets the URL to `/`.

## 2. Layout

```
backend/tests/
  conftest.py                  puts backend/ on sys.path; defines FIXTURES (path to tests/fixtures)
  fixtures/                    recorded upstream JSON (npm, PyPI, GitHub REST and GraphQL, OSV)
  unit/                        pure functions: no network, no database, no event loop needed
    _helpers.py                signal builders (sig, regular, releases, days_ago) with a fixed NOW
  integration/                 database, HTTP client, pipeline, API and CLI
    conftest.py                settings, temporary SQLite engine, session factory, clock, pipeline context, make_scan
    fakes.py                   fake providers and document builders
frontend/src/**/__tests__/     Vitest suites next to the code they cover
```

### 2.1 Fixtures

`backend/tests/fixtures/` holds JSON in the shape the upstream services return: `npm_packument_example.json`, `npm_packument_deprecated.json`,
`npm_packument_unpublished.json`, `pypi_example.json`, `github_graphql_repo.json`, `github_rest_repo.json`, `github_rest_commits_recent.json`,
`github_rest_commits_prior.json` and `osv_vuln.json`. They are used by `unit/test_extract.py` and by the provider tests.

`real_packages.json` is different: it holds what the registries, git histories and GitHub said about 399 real npm and PyPI packages on one day in December 2026 (release ages, commits per
person, open issues, repository status). Committers are anonymised as `p1`, `p2` and so on, and only the newest 60 releases are kept. Each package belongs to a group: active, finished, abandoned, replaced, or
declared dead. `unit/test_real_packages.py` checks that the score of each one is in the range of its group. The groups say what is generally known about a package. They must not be changed to fit the score.

### 2.2 Fakes and shared helpers

- `integration/fakes.py` provides `FakeNpm`, `FakePypi`, `FakeGithub` and `FakeOsv`, builders for registry documents (`npm_doc`, `pypi_doc`, `healthy_repo`), and `make_providers` and
  `standard_providers`, which bundle them into a `ProviderSet`. The fakes record their calls and can be told to fail, delay or rate limit, which is how tests assert "this package was fetched once"
  or "GitHub was not asked".
- `integration/conftest.py` fixtures: `settings` (temporary SQLite file, a dummy GitHub token, a high rate limit, no static directory), `engine` (migrated with `init_db`), `session_factory`,
  `providers`, `clock` (a controllable `now`), `ctx` (a `PipelineContext`) and `make_scan` (creates a queued scan for an upload or GitHub project).
- `unit/_helpers.py` builds `PackageSignals` with a fixed `NOW` and release-date series, so scoring and detection tests are deterministic.

## 3. What each backend file covers

### 3.1 Unit tests (`backend/tests/unit/`)

| File | Tests | Covers |
|---|---|---|
| `test_normalize.py` | 35 | `normalize_name` for npm and PyPI, scoped names, errors |
| `test_parsers_package_json.py` | 96 | Sections, priority between sections, aliases, yarn patches, skip reasons (git, url, path, workspace), invalid input |
| `test_parsers_requirements.py` | 70 | Comments, continuations, hashes, options, nested files and constraints, editable installs, URLs, duplicates |
| `test_parsers_pyproject.py` | 33 | PEP 621, PEP 735 groups, Poetry tables and groups, uv and PDM settings, skip reasons, merging |
| `test_parse_manifest.py` | 33 | `parse_manifest` and `is_supported_manifest` dispatch, size limit |
| `test_dev_requirements.py` | 24 | `is_dev_requirements_path` word matching and directory names |
| `test_npm_semver.py` | 260 | Version parsing, comparison, every range form, prerelease rules, `max_satisfying` |
| `test_pep440.py` | 52 | Poetry to PEP 440 conversion, `max_satisfying`, prerelease handling |
| `test_resolve_version.py` | 62 | `resolve_version` and `is_outdated` for both ecosystems |
| `test_security_urls.py` | 190 | `parse_github_repo_url` accepted forms and rejections (hosts, userinfo, ports, schemes, characters), `extract_github_repo` |
| `test_extract.py` | 171 | npm, PyPI, GitHub GraphQL and REST, issue response time and OSV extraction, against the fixtures and edge cases |
| `test_scoring.py` | 227 | Every component's thresholds, floors for quiet packages, caps, confidence, classification, weights validation, determinism |
| `test_score_accuracy.py` | 65 | Regression tests for `dvi-1.1`: bots, dormant repositories, sampled commits, estimated counts, release bursts, finished and abandoned libraries, replaced packages, duplicate and malicious advisories, vulnerability caps |
| `test_real_packages.py` | 401 | The score of 399 real packages against what is generally known about them (section 2.1) |
| `test_bigjson.py` | 32 | Reading registry records piece by piece gives the same result as loading them whole; odd and broken records |
| `test_locks.py` | 63 | Every lock file format and version, workspaces, aliases, catalogs, overrides, out-of-date locks, unusable files, `allows` |
| `test_bots_cadence_cvss.py` | 40 | `is_bot`, `typical_gap`, CVSS v3 scores against published values |
| `test_detection.py` | 91 | Each deterioration finding and level, abandonment evidence, wording |
| `test_blast_radius.py` | 34 | Depths, blast radius, truncation, cycles, self-loops |
| `test_alternatives.py` | 90 | Tokenizing, similarity, ranking filters and thresholds, curated data |
| `test_alerts.py` | 38 | Each alert kind, ordering, `insufficient_data` handling |
| `test_domain_serialization.py` | 9 | Round trips of signals and health to and from dictionaries |

### 3.2 Integration tests (`backend/tests/integration/`)

| File | Tests | Covers |
|---|---|---|
| `test_api.py` | 93 | The REST API through `TestClient` with fake providers: health, auth, validation and error format, scan submission (JSON and upload, limits, status codes), rescan, projects, health, dependencies (filters, sorting, paging), graph, report, monitor, packages (detail, history, check, leaderboard, alternatives), notifications, overview, static files and the SPA fallback |
| `test_pipeline.py` | 41 | `run_scan` end to end: stages, discovery and caps, merging, transitive expansion and depth, graph cap, cache reuse and expiry, single-flight across scans, GitHub batching, partial and failed scans, OSV effects, notifications and snapshots |
| `test_project_files.py` | 19 | Which files and names of a project count: nested requirements files, templates, aliases, catalogs, and packages that are folders of the project itself, in GitHub scans and on the command line |
| `test_versions_and_locks.py` | 30 | Health per version, lock files in GitHub scans, uploads and the CLI, model changes without false alerts, migration `0002`, `--ignore` and `--summary` |
| `test_github_partial_answers.py` | 37 | GraphQL answers that GitHub cut short: every field missing in turn, once and twice, with and without an error; the REST fallback; oversized repositories, outages and rate limits; how a scan reports it |
| `test_http_client.py` | 35 | `HttpClient` with `respx`: retries and backoff, `Retry-After` (also with a 403), rate-limit headers, status mapping, size caps, redirects, host allowlist |
| `test_providers_github.py` | 21 | GraphQL batching and errors, REST fallback, default tree, raw file fetch |
| `test_providers_osv.py` | 11 | Batch queries, chunking, advisory caching, failures |
| `test_providers_npm.py`, `test_providers_pypi.py` | 10, 3 | Request URLs, compressed and very large records, size limits, broken answers, the fallback to the latest manifest |
| `test_hardening.py` | 18 | Truncated GitHub trees, token never sent to `raw.githubusercontent.com`, API docs hidden when a token is set, same-host redirects only, importing `app.main` creating no database |
| `test_runner.py` | 13 | `JobRunner` (idempotent submit, concurrency, restart behavior, cancellation) and `SingleFlight` |
| `test_scheduler.py` | 4 | Due projects, skipped periods, no duplicate scans, stored input for uploads |
| `test_db.py` | 15 | Migrations, SQLite pragmas, uniqueness, foreign keys, cascades, JSON and datetime round trips |
| `test_config.py` | 5 | `Settings.from_env` parsing, fallbacks to defaults, token masking |
| `test_ratelimit.py` | 5 | `TokenBucket` burst, refill, independent keys, pruning |
| `test_cli.py` | 18 | `python -m app.cli scan`: output, JSON, exit codes, `--fail-under`, `--db`, error cases |
| `test_summary_overall.py` | 5 | `overall_dvi` weighting rules |
| `test_run_py.py` | 1 | `run.py` reading the port |

## 4. What each frontend file covers

Vitest suites live next to the code in `__tests__` folders (the pattern is `src/**/__tests__/**/*.test.{ts,tsx}`).

| File | Tests | Covers |
|---|---|---|
| `src/api/__tests__/client.test.ts` | 11 | The API client: `/api/v1` base and query strings, JSON and multipart bodies, bearer token handling and storage, 401 notification, error parsing, 204, network failures |
| `src/lib/__tests__/format.test.ts` | 22 | Classification labels, dates, numbers, relative times, version display, repository links |
| `src/lib/__tests__/router.test.ts` | 12 | Path matching, query string handling, navigation and history |
| `src/lib/__tests__/validate.test.ts` | 11 | Client-side repository and file validation (host, shorthand, supported names, 1 MB and 10 file limits) |
| `src/lib/__tests__/px.test.tsx` | 3 | Numeric inline styles get a `px` unit, unitless properties do not |
| `src/lib/__tests__/polling.test.ts` | 6 | Polling interval (1 s, then 3 s after 30 s), terminal states, unmount, repeated failures |
| `src/lib/__tests__/graphLayout.test.ts` | 8 | Graph layering by depth, overlap, determinism, cycles, orphans, node sizing |
| `src/pages/__tests__/pages.test.tsx` | 7 | Manifest list on the scan page, package page for an older version, open issues and pull requests, model change notice, lock file without a manifest |
| `src/components/__tests__/DependencyTable.test.tsx` | 7 | Rows and links, sorting through the URL, paging, empty state, skipped dependencies |
| `src/components/__tests__/ModelChangeNote.test.tsx` | 1 | The note under a DVI chart that spans two scoring models |
| `src/components/__tests__/ScanForm.test.tsx` | 9 | Repository and file submission, drop zone, validation and server errors |
| `src/components/__tests__/ScanProgress.test.tsx` | 6 | Stage list, counts, failure state, warnings |
| `src/components/__tests__/ScoreBreakdown.test.tsx` | 3 | Component bars, missing data, caps notice |

`src/components/__tests__/fixtures.ts` holds shared sample data. `src/pages/__tests__/pages.test.tsx` covers the scan and package pages. The other pages and the charts have no component tests.

## 5. No-network policy

Tests must not contact the real npm, PyPI, GitHub or OSV services.

- **Unit tests** are pure: no network, no database, no event loop.
- **Pipeline, API and CLI tests** inject fake providers (`integration/fakes.py`) instead of `HttpClient`, so no upstream HTTP is involved. The API tests build the app with `create_app(settings, providers, start_background=False)` and a temporary SQLite file and call it in-process
  through `httpx.ASGITransport`, and the CLI tests set `app.cli.provider_factory`.
- **HTTP client and provider tests** exercise the real `HttpClient` against `respx` mocks, which intercept `httpx` requests. A request without a matching route fails the test. The tests inject the sleep function, so retry backoff does not slow the suite.
- **Time** is controlled by passing `now` or a clock fixture, not by waiting.
- **Frontend tests** stub `fetch` and `localStorage` rather than calling a server.

This is a convention that the fixtures enforce. There is no global socket blocker, so a new test that builds a real `HttpClient` without `respx` could reach the network. Review tests for that.

## 6. Adding a test

1. **Pick the layer.** Pure function or dataclass logic goes in `backend/tests/unit/`. Anything that needs the database, the HTTP client, the pipeline or the API goes in `backend/tests/integration/`.
2. **Name it.** Files are `test_<topic>.py` and functions `test_<behavior>`. Group by topic, not by author.
3. **Unit test pattern.**

   ```python
   from app.services.scoring.dvi import score

   from ._helpers import regular, sig

   def test_recent_release_scores_full_freshness():
       s = sig(release_dates=regular(12, every=30, gap=10))
       result = score(s)
       component = next(c for c in result.components if c.key == "release_freshness")
       assert component.score == 100
   ```

   Pass `now` through the signals (`NOW` in the helpers) instead of reading the clock.
4. **Pipeline or API test pattern.** Use the fixtures:

   ```python
   from app.workers.pipeline import run_scan

   async def test_upload_scan_completes(ctx, make_scan, session_factory):
       scan_id = make_scan(files={"package.json": '{"dependencies": {"left-pad": "^1.0.0"}}'})
       await run_scan(scan_id, ctx)
       ...
   ```

   Look at `test_pipeline.py` for how `standard_providers()` is customized (documents, repository data, vulnerabilities, failures) and for the assertions on the stored scan, dependency rows and notifications.
   For HTTP behavior, build the app with `create_app(settings, providers, start_background=False)` and call it through `httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")`, as the `client` fixture in `test_api.py` does.
5. **Provider or client test.** Decorate with `@respx.mock`, register routes for the exact upstream URLs, and construct `HttpClient(sleep=<async no-op>)` so retries do not sleep. Put new upstream JSON in
   `backend/tests/fixtures/` (real response shapes, trimmed) and load it with `FIXTURES` from `tests/conftest.py`.
6. **Frontend test.** Put it in an `__tests__` folder next to the code, import from `vitest` (`describe`, `it`, `expect`, `vi`) and render with `@testing-library/preact`. Stub the network with `vi.stubGlobal('fetch', ...)`;
   `test-setup.ts` restores globals after each test.
7. **Run it** with the commands in section 1, then run the whole suite before opening a pull request. CI also runs `npx tsc --noEmit` and the production build for the frontend.
