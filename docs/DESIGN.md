# Module design and interfaces

This document describes how the backend is built: the module map, the public functions of each module and their semantics, and the
rules that the parsers, resolvers, scorer, detector, graph code and alternatives ranker follow. It documents the system as
implemented in `backend/app/`. For the user-facing view see [ARCHITECTURE.md](ARCHITECTURE.md) (components, pipeline, data model),
[SCORING.md](SCORING.md) (the DVI with a worked example), [DATA_SOURCES.md](DATA_SOURCES.md) (upstream services) and
[API.md](API.md) (REST reference).

Contents

1. [Scope and conventions](#1-scope-and-conventions)
2. [Module map](#2-module-map)
3. [Domain types](#3-domain-types)
4. [Name normalization and manifest parsing](#4-name-normalization-and-manifest-parsing)
5. [Version resolution](#5-version-resolution)
6. [Repository URL validation and outbound safety](#6-repository-url-validation-and-outbound-safety)
7. [HTTP client and providers](#7-http-client-and-providers)
8. [Signal extraction](#8-signal-extraction)
9. [Scoring](#9-scoring)
10. [Deterioration detection](#10-deterioration-detection)
11. [Dependency graph](#11-dependency-graph)
12. [Alternatives](#12-alternatives)
13. [Monitoring alerts](#13-monitoring-alerts)
14. [Persistence](#14-persistence)
15. [Jobs: runner, assessor, pipeline, scheduler](#15-jobs-runner-assessor-pipeline-scheduler)
16. [HTTP layer](#16-http-layer)
17. [Command line](#17-command-line)

## 1. Scope and conventions

- **Python 3.10 or newer.** Every module uses `from __future__ import annotations`. `tomllib` is imported with a fallback to `tomli` on 3.10.
- **Time.** All datetimes are timezone-aware UTC. Scoring, detection and extraction are pure functions that take `now` as an input
  (`PackageSignals.now`) and never read the clock, so the same input always produces the same output. The pipeline reads the clock through
  `PipelineContext.clock`.
- **Missing data is `None`, never `0`.** A component with no data is excluded from the weighted mean and lowers confidence instead.
- **Few dependencies.** Runtime: `fastapi`, `uvicorn`, `sqlalchemy>=2`, `alembic`, `httpx`, `packaging`, `python-multipart`, and `tomli` on Python
  below 3.11. Tests add `pytest`, `pytest-asyncio` and `respx`. There is no pandas, numpy, networkx, requests, Celery or Redis.
- **No execution of user code.** Manifests are parsed as text. Nothing is installed, imported or run.
- **Fixed outbound hosts.** The service contacts `registry.npmjs.org`, `pypi.org`, `api.github.com`, `raw.githubusercontent.com` and
  `api.osv.dev` only. No user input selects a host (section 6).
- **Layering.** Pure logic (`domain`, `normalize`, `parsers`, `versions`, `scoring`, `detection`, `graph`, `alternatives`, `monitoring`,
  `extract`, `core/security`) imports no framework and does no I/O. Providers do network I/O. Workers combine them with the database. The API and
  CLI sit on top of the workers.
- **Database sessions are short.** Sync SQLAlchemy sessions are opened with `session_scope` for one unit of work and are never held across a
  network `await`.

## 2. Module map

```
backend/app/
  domain.py                       shared dataclasses and constants
  main.py                         create_app(); lazy module attribute `app`
  cli.py                          python -m app.cli scan ...
  core/
    config.py                     Settings, VERSION
    security.py                   parse_github_repo_url, extract_github_repo
    ratelimit.py                  TokenBucket
  api/v1/
    __init__.py                   api_router (prefix /api/v1)
    common.py                     auth, rate-limit dependencies, serializers, summarize
    system.py                     /health, /overview
    projects.py                   projects, scan submission, health, dependencies, graph, report, monitor
    scans.py                      /scans/{id}
    packages.py                   leaderboard, check, detail, history, alternatives
    notifications.py              /notifications
    report.py                     build_report, to_markdown
  services/
    normalize.py                  normalize_name
    bots.py                       is_bot
    cadence.py                    release_gaps, typical_gap (time-weighted median)
    cvss.py                       base_score, severity_from_vector (CVSS v3)
    parsers/__init__.py           parse_package_json, parse_requirements_txt, parse_pyproject, parse_manifest, is_supported_manifest
    parsers/locks.py              LockFile, parse_lock, lock_paths_for, locked_version, catalog_entry
    versions/                     npm_semver.py, pep440.py, __init__.py (resolve_version, allows, is_outdated)
    extract.py                    provider JSON to partial signals
    providers/                    http.py, bigjson.py, base.py, npm.py, pypi.py, github.py, osv.py
    scoring/dvi.py                score, classify, interp, is_finished, is_mature, quiet_floors, left_behind, is_malicious
    scoring/project.py            overall_dvi
    detection/deterioration.py    detect
    graph/blast_radius.py         compute_depths, compute_blast_radius, truncate_graph
    alternatives/                 ranker.py, curated.json
    monitoring/alerts.py          diff_snapshots
  workers/
    runner.py                     JobRunner, SingleFlight, fetch_many
    assess.py                     PipelineContext, Assessor, PkgState
    pipeline.py                   ScanRun, run_scan
    scheduler.py                  Scheduler, create_scan_for_project
  db/
    models.py                     SQLAlchemy 2 models
    session.py                    make_engine, make_session_factory, session_scope, init_db
backend/migrations/               Alembic environment and versions
backend/run.py                    uvicorn launcher
```

## 3. Domain types

`app/domain.py` holds the types that every module exchanges. It imports no framework.

Constants: `ECOSYSTEMS = ("npm", "pypi")`, `DEP_TYPES = ("prod", "dev", "optional", "peer")`, `SEVERITIES = ("critical", "high", "moderate", "low", "unknown")`,
`CLASSIFICATIONS = ("healthy", "stable", "at_risk", "critical", "dormant", "insufficient_data")`,
`DETERIORATION_LEVELS = ("none", "low", "moderate", "high", "unknown")`, `REPO_STATUSES = ("active", "archived", "disabled", "not_found")`,
`MODEL_VERSION = "dvi-1.1"`.

Exceptions: `ManifestError(ValueError)` for a manifest that cannot be parsed at all, and `InvalidRepoURL(ValueError)` for a rejected repository reference.

| Type | Role |
|---|---|
| `ParsedDependency` | Frozen. `name`, `normalized`, `ecosystem`, `constraint`, `dep_type`, `source_file`, `marker`, `skipped_reason` |
| `ParseResult` | `dependencies`, `warnings`, and the name and version of the package that the manifest itself describes (`project`, `project_version`) |
| `PackageSignals` | Everything observed about one package. Registry fields (`latest_version`, `release_dates`, `first_release`, `deprecated`, `deprecation_message`, `description`, `keywords`, `license`, `repo_url`), repository fields (`repo_status`, `repo_name`, its current name on GitHub, `stars`, `last_commit`, `commits_last_365d`, `commits_prev_365d`, `commit_authors_recent`, `commit_authors_prior`, `contributors_count`, `open_issues`, `open_prs`, `open_items` (both together, when only the sum is known), `closed_issues_last_365d`, `merged_prs_last_365d`, `median_issue_response_days`, `bot_commits_recent`, `bot_commits_prior`, `last_human_commit`, `recent_authors_sampled`, and `estimated`, the names of counts that are estimates), `vulnerabilities`, `vulns_checked`, `sources`, and `now` |
| `Vulnerability` | `id`, `summary`, `severity`, `aliases`, `fixed_in`, `url` |
| `ComponentScore` | `key`, normalized `weight`, `score` (`None` when missing), `explanation`, `evidence` |
| `Finding`, `DeteriorationResult` | `code`, `severity` 1 to 3, `message`; `level`, `findings`, `abandonment_evidence` |
| `HealthResult` | `dvi`, `classification`, `confidence`, `confidence_label`, `components`, `caps`, `deterioration`, `model_version` |
| `CandidateInfo`, `RankedAlternative` | Inputs and outputs of the alternatives ranker |
| `SnapshotSummary`, `Alert` | Inputs and outputs of snapshot diffing |

Helpers `signals_to_dict`, `signals_from_dict` and `health_to_dict` convert to and from JSON-safe dictionaries (datetimes become ISO strings). `signals_from_dict` ignores unknown keys.

## 4. Name normalization and manifest parsing

### 4.1 `normalize_name(ecosystem, name) -> str`

- `pypi`: PEP 503. Strip, replace runs of `-`, `_` and `.` with `-`, lower-case.
- `npm`: strip only. Legacy packages such as `JSONStream` are case sensitive. Scoped names (`@types/node`) are kept.
- Unknown ecosystem, non-string input or an empty name raises `ValueError`.

### 4.2 Parser contract

All parsers return a `ParseResult`. A whole-file failure raises `ManifestError`. A problem with one entry becomes either a `ParsedDependency` with a
`skipped_reason` (when the name is known) or a string in `warnings` (when it is not). A leading byte-order mark is removed.

### 4.3 `parse_package_json(content, source_file="package.json")`

- Sections map to dependency types: `dependencies` to `prod`, `optionalDependencies` to `optional`, `peerDependencies` to `peer`, `devDependencies` to `dev`.
  Output order is stable: sections in that order, keys in file order.
- A name that appears in several sections is kept once, with the first section in the order above winning (`prod` over `optional` over `peer` over `dev`).
- Invalid JSON or a top-level value that is not an object raises `ManifestError`. A section that is not an object adds a warning and is skipped.
- A value that is not a string is skipped with reason `invalid`.
- `npm:real-name@^1.0.0` is an alias: the dependency is `real-name` with constraint `^1.0.0`. Scoped targets (`npm:@scope/x@1`) work the same way. `npm:^1.0.0` (yarn) is just a range.
- `patch:react@npm%3A18.2.0#~/fix.patch` (yarn) is the published `react` 18.2.0 plus a local change, so it is assessed as `react` 18.2.0.
- Skip reasons: `git` for `git+`, `git://`, `github:`, `gitlab:`, `bitbucket:`, `gist:` and `ssh://` values and for bare `user/repo` shorthand; `url` for `http://` and
  `https://` tarballs and for `jsr:`, which is another registry; `path` for `file:`, `link:`, `portal:`, `exec:`, `./`, `../`, `/`, `~/`, `.` and `..`; `workspace` for `workspace:`.
- Empty strings, `*`, `latest`, dist-tag names and `catalog:` are kept verbatim as the constraint. Only the lock file says what a catalog entry stands for (section 4.7).
- `npm_spec(value)` does this for one value, and is also used for the dependencies of npm packages.

### 4.4 `parse_requirements_txt(content, source_file="requirements.txt", include=None)`

- Blank lines, full-line comments and inline ` #` comments are ignored. Lines ending in `\` are joined. `--hash=...` options are stripped.
- `include(path)` returns the parsed file that `-r` or `-c` names, or `None` when it is not available. The dependencies of an `-r` file are added. A `-c` file installs nothing: its version limits are added to the
  constraints of dependencies named elsewhere. Without the file, the warning is `nested requirement file not followed: <path>`. `included_requirements(content)` lists these paths.
- `-e` and `--editable` produce a dependency with skip reason `editable` when the target has `#egg=name`, otherwise a warning. Every other
  pip option line (`--index-url`, `--pre`, and so on) is ignored.
- Requirements are parsed with `packaging.requirements.Requirement`. The constraint is `str(req.specifier)` (`""` when none), the marker is `str(req.marker)`
  or `None`, and extras are ignored for identity. `name @ url` is skipped with reason `url`.
- Bare URLs, local paths and archive file names add a warning and no dependency. An unparseable line adds a warning that includes its line number.
- A repeated normalized name keeps the first occurrence and adds a warning. The dependency type is `prod`.

### 4.5 `parse_pyproject(content, source_file="pyproject.toml")`

- Invalid TOML raises `ManifestError`.
- PEP 621 `[project].dependencies` is `prod`. `[project].optional-dependencies.*` is `optional`.
- PEP 735 `[dependency-groups].*` is `dev`; `{include-group = ...}` entries are ignored.
- Poetry `[tool.poetry.dependencies]` is `prod` (the `python` key is skipped), `[tool.poetry.dev-dependencies]` and
  `[tool.poetry.group.<name>.dependencies]` are `dev`. A value can be a string (`"^1.2"`), a table (`version`, `optional = true`, `markers`) or a list of
  tables (the first is used). `optional = true` makes a `prod` entry `optional`. A table with `git`, `path` or `url` is skipped with that reason. Poetry constraints are
  kept verbatim and converted at resolution time (section 5).
- `[tool.uv].dev-dependencies` and `[tool.pdm.dev-dependencies].*` are `dev`.
- A dependency that `[tool.uv.sources]` takes from the workspace, a path, a git repository or a URL is skipped with that reason: it is not the package of that name on PyPI.
- PEP 508 strings are parsed as for requirements files.
- Duplicates are merged by normalized name, with `prod` over `optional` over `dev`.

### 4.6 Dispatch: `parse_manifest(path, content, include=None)` and `is_supported_manifest(path)`

A path is classified by its base name, case-insensitively: `package.json`; `pyproject.toml`; `requirements*.txt`; or any `*.txt` whose parent directory is named
`requirements`, unless its name contains `constraint`. Anything else raises `ManifestError("unsupported manifest")`. Lock files are not manifests; section 4.7 covers them. Content over 2 MB raises
`ManifestError`.

**Development requirements files.** After parsing a requirements file, `is_dev_requirements_path(path)` decides whether every dependency in it is
development-only, in which case each is changed to `dev`. The path is development-only when a whole word of the file stem (split on `-`, `_`, `.`) or any
parent directory name is one of `dev`, `develop`, `development`, `test`, `tests`, `testing`, `doc`, `docs`, `lint`, `linting`, `ci`, `typing`, `mypy`, `bench`,
`benchmark`, `benchmarks`. Whole-word matching means `requirements-devices.txt` and `latest/requirements.txt` are not treated as development files.

### 4.7 Lock files: `parsers/locks.py`

A manifest gives a range; the lock file gives the version that is installed. `parse_lock(path, content)` reads `package-lock.json` and `npm-shrinkwrap.json` (v1 to v3), `yarn.lock` (classic and berry), `pnpm-lock.yaml` (v5, v6, v9, and the JSON-like v13 that pnpm 12 can write), `bun.lock`, `poetry.lock`,
`uv.lock` and `pdm.lock`. It returns a `LockFile` that holds names and versions only, so it can be stored with the scan. Content over 5 MB, unreadable content, or a file that lists nothing usable raises `ManifestError`. Links and git, path and URL sources have no version, because they are not registry releases. Packages that are folders of the project
itself are listed in `local`.

- `lock_paths_for(manifests, available)` lists the lock files in a manifest's directory or in one of its parent directories.
- `locked_version(locks, manifest_path, ecosystem, name, constraint)` returns `(version, lock, out_of_date)`. The nearest lock file wins; two in one directory are tried in the order listed above, npm first. A parent directory's npm or pnpm lock applies only to workspace members, a yarn lock only to ranges it lists. Python locks apply to `pyproject.toml` only, not to requirements files, and only to the project beside the lock file or, for uv, to the workspace members it lists.
  When a package is locked at several versions (for different Python versions, or installed under other names as in `"redux-v4": "npm:redux@4"`), the one that fits the constraint is used.
  When none fits, the manifest was edited after locking: the version is not used, and if the lock file sits next to the manifest it is reported as out of date. A version that the project overrides (`overrides` in pnpm and bun, `resolutions` in yarn) is used all the same.
- `LockFile.any_version(name, constraint)` gives the version of a transitive dependency.
- `catalog_entry(locks, manifest_path, name, constraint)` returns the package and version behind `"typescript": "catalog:"` in pnpm and bun projects. A catalog can give a package another name (`npm:@typescript/typescript6@^6`).

pnpm and yarn files are read line by line, which needs no YAML dependency: both tools write one key per line with fixed indentation. `bun.lock` and pnpm v13 are JSON with trailing commas.

## 5. Version resolution

### 5.1 `versions/npm_semver.py`

- `parse_version(s)` returns `(major, minor, patch, prerelease_tuple)` or `None`. It accepts a leading `v` or `=`, ignores build metadata and rejects numeric
  identifiers with leading zeros.
- `compare_versions(a, b)` returns -1, 0 or 1 by semver precedence, or `None` if either is invalid.
- `satisfies(version, range)` supports the empty range, `*`, `x`, `X`, exact versions, the operators `=`, `>`, `>=`, `<`, `<=`, `~`, `~>` and `^`, x-ranges (`1.x`,
  `1.2.*`, `1`), hyphen ranges (`1.2.3 - 2.3.4`, including partial bounds), space-separated AND sets, `||` alternatives, and spaces after operators (`>= 1.2.3`).
  An unparseable range is `False`.
  - Caret follows node-semver: `^1.2` means `<2.0.0`, `^0.2.3` means `>=0.2.3 <0.3.0`, `^0.0.3` means `<0.0.4`.
  - Tilde: `~1.2.3` means `<1.3.0`, `~1` means `<2.0.0`.
  - A prerelease version satisfies a set only if some comparator in that same set has the same `major.minor.patch` and a prerelease tag.
- `max_satisfying(versions, range)` returns the highest satisfying original string, ignoring invalid versions. `max_version(versions)` returns the highest valid version with
  prereleases included.

### 5.2 `versions/pep440.py`

- `poetry_to_pep440(constraint)` converts Poetry syntax to PEP 440 part by part for comma lists: `^1.2.3` to `>=1.2.3,<2.0.0`, `^0.2.3` to `>=0.2.3,<0.3.0`,
  `^0.0.3` to `>=0.0.3,<0.0.4`, `~1.2.3` to `>=1.2.3,<1.3.0`, `~1.2` to `>=1.2,<1.3.0`, `~1` to `>=1,<2.0.0`, `*` to the empty string, and a bare version to an exact pin
  (`==1.2.3`). Values already in PEP 440 form are kept.
- `to_specifier(constraint)` calls the converter and prefixes bare numeric parts such as `1.2.*` with `==`.
- `max_satisfying(versions, specifier)` uses `packaging`. Invalid versions are ignored. Prereleases are excluded unless the specifier names one. An invalid
  specifier returns `None`.

### 5.3 `versions/__init__.py`

- `resolve_version(ecosystem, constraint, versions, dist_tags=None, latest=None)`:
  - `""`, `*` and `latest` resolve to `latest` if given, then to the npm `latest` dist-tag, then to the highest stable version (the highest version of any kind if only prereleases exist).
  - npm: a constraint equal to a dist-tag name resolves to that tag's version. Otherwise `npm_semver.max_satisfying`.
  - pypi: `pep440.max_satisfying(versions, to_specifier(constraint))`.
  - Returns `None` when nothing matches. Unknown ecosystems raise `ValueError`.
- `allows(ecosystem, constraint, version)` returns whether the constraint accepts the version, or `None` when that cannot be told (a dist-tag, an unreadable constraint).
- `is_outdated(ecosystem, resolved, latest)` returns `True` when `resolved` is older, `False` otherwise, and `None` when either value is missing or invalid.

When a scan cannot resolve a direct dependency's constraint it records a warning and assesses the latest release.

## 6. Repository URL validation and outbound safety

### 6.1 `parse_github_repo_url(url) -> (owner, repo)`

Raises `InvalidRepoURL` for anything not clearly a GitHub repository, before any network call.

Accepted: `https://github.com/o/r`; `http://` (treated as https); `www.github.com`; a trailing `/`; a `.git` suffix; extra path segments (`/tree/main/x`, `/issues`); a query or fragment (ignored);
scheme-less `github.com/o/r`; shorthand `o/r`; and `git@github.com:o/r.git`. The host is case-insensitive. Owner and repository case is preserved.

Rejected: an empty value; more than 2,048 characters; whitespace or control characters; any other host (`gitlab.com`, `github.com.evil.com`, `evil.com/github.com/o/r`,
`githubusercontent.com`); userinfo; explicit ports; IP literals; schemes other than `http` and `https` (`file:`, `ftp:`, `javascript:`, `ssh://`); an owner that does not match
`[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})`; a repository that does not match `[A-Za-z0-9._-]{1,100}` or is `.` or `..`; percent-encoded characters; a missing repository; GitHub's own
pages, which look like repositories (`github.com/sponsors/<name>`, `/orgs/<name>`, `/users/<name>` and similar).

### 6.2 `extract_github_repo(url) -> (owner, repo) | None`

A lenient variant for registry metadata. It never raises. It strips a `git+` prefix and rewrites `github:o/r`, `git://`, `ssh://` and `git@`-style forms to an https URL, then
applies the strict parser. A monorepo path (`https://github.com/o/r/tree/main/packages/x`) resolves to `o/r`. Non-GitHub values return `None`.

### 6.3 Outbound rules

- `HttpClient` allows only the five hosts, only `https`, only port 443 (or none) and no userinfo (section 7.1). Hosts in the allowlist are matched exactly.
- Canonical project identity for GitHub sources is `https://github.com/<owner>/<repo>`, lower-cased (the `source_ref`).
- The GitHub token is sent to `api.github.com` only. `GithubProvider.get_raw` sends no authorization header to `raw.githubusercontent.com`.
- Redirects are followed only within the same host (section 7.1).

## 7. HTTP client and providers

### 7.1 `HttpClient` (`providers/http.py`)

One shared `httpx.AsyncClient` with the timeout `GRAVEYARD_HTTP_TIMEOUT`, `follow_redirects=False`, HTTP/2 off and the user agent `graveyard-of-dependencies/1.0`.
Methods: `get_json(url, *, headers, params, max_bytes=30_000_000, slim=None)`, `post_json(url, json, *, headers, max_bytes)`, `get_text(url, *, headers, params, max_bytes=1_000_000)`, `aclose()`.

- **Allowlist.** `ALLOWED_HOSTS` is checked before any request, and again for each redirect target. Anything else raises `ProviderError`.
- **Retries.** Up to 3 attempts. Retried: timeouts, connect, read and remote-protocol errors, and HTTP 429, 500, 502, 503 and 504. The delay is `0.5 * 2^attempt` seconds, replaced by `Retry-After` when present and capped
  at 30 s. A 403 with `Retry-After` is how GitHub asks for a pause: it is retried as well, after up to 60 s, and raises `RateLimited` at once when GitHub asks for more. The sleep function is injectable for tests.
- **Redirects.** Handled manually. A redirect (301, 302, 303, 307, 308) is followed only for `GET`, only to the same host (checked against the allowlist again), and at most 3 times. A redirect does not
  count as a failed attempt. Anything else raises `ProviderError`. This covers renamed GitHub repositories and non-canonical PyPI names.
- **Status handling.** 404 raises `NotFound`. A 403 or 429 with `x-ratelimit-remaining: 0` raises `RateLimited(reset_at)` without retrying. A 401 raises `BadCredentials` (a rejected token). Other 4xx statuses raise `ProviderError`. Error bodies are never read.
- **Size caps.** The declared `Content-Length` is checked first, then the decoded stream is counted, so decompression bombs are capped too. Overflow raises `ResponseTooLarge`.
- **Big documents.** The full npm record of `vite` or `next` has tens of megabytes, almost all of it manifests of old versions, and takes several times that as Python objects. With `slim` (`slim_npm` or `slim_pypi` in `providers/bigjson.py`) the body therefore stays compressed as it was sent, is unpacked and decoded one piece at a time,
  and only what section 8 uses is kept. The size cap counts unpacked bytes. Bodies over 100 KB (compressed) are read in a worker thread, so other requests go on.
- **Exceptions** (`providers/base.py`): `ProviderError`, with subclasses `NotFound`, `RateLimited`, `BadCredentials` and `ResponseTooLarge`. Messages are safe to show to users.

`ProviderSet(npm, pypi, github, osv)` bundles the providers, and `build_providers(settings, http)` creates them.

### 7.2 Providers

- **`NpmProvider.fetch(name)`** returns the full packument (scoped names are encoded as `@scope%2Fname`), up to 120 MB. On `ResponseTooLarge` it fetches `/<name>/latest` (2 MB cap) and returns a packument-shaped dictionary
  with `"_partial": True`, only that version and no `time`. `search(keyword, size=10)` calls `/-/v1/search?text=keywords:<kw>` and returns the `package` objects.
- **`PypiProvider.fetch(name)`** calls `GET https://pypi.org/pypi/<name>/json`, up to 120 MB.
- **`GithubProvider`** exposes `has_token`, `fetch_repos`, `get_default_tree` and `get_raw`.
  - `fetch_repos(repos, now)` de-duplicates the input and maps each repository to its signals, or to the exception that explains why there are none. With a token it uses GraphQL, at most 3 repositories per query using the aliases `r0` to `r2`.
    The selection set is generated by `extract.github_repo_fields(now, parts)`; its two parts, `commits` and `issues` (issues and pull requests), can be requested separately. A `NOT_FOUND` error for one alias gives that repository `{"repo_status": "not_found"}` while the others are still returned;
    a null without that error does not. A `RATE_LIMITED` error or a "secondary rate limit" message raises `RateLimited`.
    GitHub cuts short queries that take too much effort. A part is incomplete when an error path points into it, when an error names no repository, or when `extract.github_missing(node, now)` finds a gap. Incomplete parts are asked for again, one repository and one part at a time. Commits that are
    still incomplete come from the REST calls below, and issue data from GraphQL is kept. What stays incomplete is `None`, and the part is named under `missing`; the scan then warns, is marked partial, and does not cache the package.
    When a batch gets no answer at all, the same steps isolate a repository that is too big. If two repositories in a row get nothing, or the token is rejected, it stops: that is an outage. A rate limit halfway keeps what there is and ends the questions.
    Without a token it makes three REST calls per repository (`/repos/o/r`, and commits for the last 365 days and the 365 days before that, 100 per page). One repository's failure is recorded for that repository only.
    If the first repository is rate limited the provider raises; if a later one is, that repository and the rest are returned as the exception.
  - `get_default_tree(owner, repo)` returns `(branch, paths)`: the default branch name and the blob paths from `/git/trees/<branch>?recursive=1` (20 MB cap). A missing or private
    repository raises `NotFound`. When GitHub reports the listing as `truncated`, the non-recursive root listing is merged in so root-level manifests are still found.
  - `get_raw(owner, repo, ref, path, max_bytes=1_000_000)` fetches from `raw.githubusercontent.com` with each path segment URL-quoted. Empty, `.` and `..` segments raise `ProviderError`.
- **`OsvProvider.query(items)`** takes `(ecosystem, name, version)` triples, skips those without a version, de-duplicates, and posts them to `/v1/querybatch` in chunks of 500 (ecosystems are `npm` and `PyPI`).
  Each distinct advisory id is then fetched from `/v1/vulns/<id>` (8 at a time, 2 MB cap), backed by an in-process LRU of 2,000 advisories. If a detail fetch fails, the finding is kept with severity `unknown`. Withdrawn advisories are dropped, and records of the same flaw are merged with `extract.merge_duplicate_vulns`. A malformed batch
  response raises `ProviderError`.

## 8. Signal extraction

`services/extract.py` holds pure transforms from provider JSON to partial signals. Every function tolerates missing or odd fields.

- **`npm_extract(doc, now)`** returns `latest_version` (the `latest` dist-tag, else the highest stable version), `versions`, `dist_tags`, `release_dates`, `first_release`, `deprecated`, `deprecation_message`, `description`,
  `keywords`, `license`, `repo` and `repo_url`. `release_dates` comes from the `time` map for stable (non-prerelease) versions that exist in `versions`, sorted. `first_release` is the earliest of all dated versions. Deprecation is read from the
  latest version only, and an empty string means not deprecated. The repository comes from `repository`, then `homepage`. An unpublished package or one with no versions raises `LookupError`.
- **`dependencies_of(doc, version)`** returns the runtime `dependencies` map of one npm version.
- **`pypi_extract(doc, now)`** returns the same registry fields plus `requires`. `release_dates` uses the earliest upload time of the non-yanked files of each non-prerelease version. `deprecated` is true when the classifiers
  include `Development Status :: 7 - Inactive`, and the message says so. The repository comes from `project_urls` (keys matching `source`, `repository`, `code` or `github` first), then the rest, then `home_page`. When none of them names one, a GitHub link in the README is used, but only if the repository is named like the package and all such links have the same owner. `requires`
  lists normalized names from `requires_dist`, skipping entries whose marker mentions `extra`.
- **`github_missing(node, now, parts)`** names the parts of a repository node that GitHub did not answer in full: a list that is null, has null entries, or is empty although its total is above zero. Commits are checked more strictly, because the REST API can confirm them: a list
  shorter than its total, a commit without any author, or an empty recent window although the newest commit falls into it.
- **`github_graphql_extract(node, now, missing)`** and **`github_rest_extract(repo, commits_recent, commits_prior, now)`** produce the repository fields. A null node gives `{"repo_status": "not_found"}`. Fields of the `missing` parts are `None`, and so is anything derived from an empty list whose total is above zero. An author key is the GitHub login, else
  the lower-cased author name, else `"unknown"`. Authors recognised by `is_bot` are left out of the author maps and counted in `bot_commits_recent` and `bot_commits_prior`. The GraphQL path reads the newest 100 commits per window for author counts and exact counts from `totalCount`;
  `recent_authors_sampled` is true when the window holds more. Merged pull requests and closed issues come from the 100 most recently updated ones, and are listed in `estimated` when they had to be extrapolated. The REST path leaves open issues, open pull requests, closed issues,
  merged pull requests, contributor count and response time as `None`, because REST `open_issues_count` mixes issues and pull requests and cannot be split without extra calls. That sum is kept as `open_items`. Its commit counts are capped by the page size of 100; a full page is listed in `estimated` and reported as "at least".
- **`compute_issue_response(issues, now)`** returns the median days to first response over recent issues. Issues older than two years and issues opened by bots are ignored. The first response is the earliest comment by a person other than the issue author, else the close time. An issue with no
  response counts as `now - created` only when it is older than 30 days, and is ignored otherwise. It returns `None` when no issue qualifies.
- **`osv_extract(vuln, ecosystem, name, version=None)`** builds a `Vulnerability`. Severity is `critical` for `MAL-` records, else `database_specific.severity` (`CRITICAL`, `HIGH`, `MODERATE` or `MEDIUM`, `LOW`, case-insensitive), else derived from a CVSS v3 vector, else `unknown`. `fixed_in` is the smallest `fixed` event above `version`
  (or the smallest of all when no version is given) among `affected` entries that match the package; `GIT` ranges are skipped because they hold commit hashes. The URL is the first `ADVISORY` reference, else `https://osv.dev/vulnerability/<id>`.

## 9. Scoring

`services/scoring/dvi.py` (pure; [SCORING.md](SCORING.md) has the same rules with a worked example).

### 9.1 Weights and helpers

`DEFAULT_WEIGHTS`: `release_freshness` 0.20, `commit_activity` 0.15, `contributor_diversity` 0.15, `responsiveness` 0.15, `maintainer_activity` 0.15, `security` 0.15, `repository_status` 0.05.
`score(signals, weights=None)` validates custom weights (an unknown key, a negative or non-finite value, or a sum of zero or less raises `ValueError`; missing keys count as 0) and normalizes them to sum to 1.
`interp(x, points)` is piecewise-linear interpolation clamped to the first and last values. `classify(dvi)` maps 80 and above to `healthy`, 60 to `stable`, 40 to `at_risk`, 20 to `critical`, below 20 to `dormant`.

`quiet_floors(signals)` returns the lowest score of each component for packages that are quiet, and the reason that goes into the evidence. There are three cases:

- `is_finished(signals)`, small libraries that are done: first release at least 2 years ago, repository `active`, not deprecated, no known vulnerability, 1 to `interp(age, [(2,10),(5,50)])` releases, and at most `interp(age, [(2,5),(5,30)])` open issues and pull requests (`age` in years). When `open_items(signals)` is not known, the age must be
  at least 5 years with at most 30 open issues. Floors: release_freshness 70, commit_activity 50, contributor_diversity 40, maintainer_activity 40. Below version 1.0 they are those of a mature package.
- `is_mature(signals)`: first release at least 3 years ago, at least 10 releases, not deprecated, repository not archived or disabled, and no critical or high vulnerability. Floors: 50, 40, 30 and 30. With at most 2 commits by people in 365 days and no release for 730 days, they are multiplied by `interp(open issues and pull requests, [(30,1),(150,0)])`.
- Otherwise there are no floors.

`left_behind(signals)` returns the days since the last release of a package whose repository is busy with other things, else `None`: repository `active`, at least 50 commits by people in 365 days, at least 10 releases, and the last one at least `max(limit, min(6 x typical gap, 1095))` days ago. The limit is 730 days, or 1,460 when the repository is named after
the package or is typeshed. DefinitelyTyped is excluded.

### 9.2 Components

A component whose `score` is `None` has no data. Every component carries a plain-sentence `explanation` and `evidence` strings with the concrete numbers.

1. **release_freshness.** `None` without release dates. With at least 3 releases: baseline is `typical_gap` (the time-weighted median gap between consecutive releases) in days, clamped to 30 to 365; `ratio = days since last release / baseline`;
   score is `interp(ratio, [(0,100),(1.5,100),(4,40),(10,10)])`. With fewer: `interp(days, [(0,100),(180,100),(365,75),(730,50),(1460,25),(2920,10)])`. Has a floor.
2. **commit_activity.** The mean of up to two sub-scores: `interp(commits by people in the last 365 days, [(0,0),(1,30),(12,70),(52,100)])` and `interp(days since the last commit by a person, [(0,100),(90,100),(365,60),(730,25),(1460,0)])`. `None` when neither is known. Has a floor.
3. **contributor_diversity.** With recent commit authors: `interp(n, [(0,0),(1,30),(2,55),(3,70),(5,90),(8,100)])`, minus 15 when there are at least 2 authors and one wrote more than 90 percent of commits, clamped to 0 to 100. Else, if the recent author map is empty: 0. Else, with `contributors_count`:
   `interp(count, [(0,0),(1,25),(3,50),(10,80),(30,100)])`. Otherwise `None`. Has a floor.
4. **responsiveness.** The weighted mean of the available sub-scores: median issue response days `interp(d, [(0,100),(2,100),(14,70),(60,35),(180,0)])`; issue closure ratio `closed/(closed+open)` and pull-request merge ratio `merged/(merged+open)`, each
   `interp(r, [(0,0),(0.5,60),(0.8,100)])` when its denominator is above 0. Each weighs `min(n / 10, 1)`, with `n` the number of issues (first two) or pull requests (third). `None` when none is available, or when there are fewer than 10 issues and pull requests together.
5. **maintainer_activity.** With recent authors R and prior authors P. Both `None`: `None`. If P is not empty: retention is the share of P's commits written by authors who are also in R, and the score is `interp(retention, [(0,10),(0.5,60),(1,100)])`, plus 10 (capped at 100) when retention is
   below 1 and R contains at least one author not in P. When R is a sample the score is at least `interp(|R|, [(1,60),(3,100)])`. Else, if R is not empty: `interp(|R|, [(1,60),(3,100)]) x interp(commits by R, [(1,0.3),(12,1)])`. Otherwise 5. Has a floor.
6. **security.** `None` unless vulnerabilities were checked. Per vulnerability the penalty is critical 50, high 35, moderate 20, low 10, unknown 20, plus 10 when no fixed version is known. The score is `max(0, 100 - total)`.
7. **repository_status.** `active` 100, `archived` 0, `disabled` 0, `not_found` 20, unknown `None`.

### 9.3 Combining

- `dvi_raw` is the weighted mean over components that have a score (0 if none do). `dvi = int(dvi_raw + 0.5)`, clamped to 0 to 100.
- Caps, applied in order, each recording a sentence in `caps`: deprecated limits the DVI to 15; an archived or disabled repository limits it to 25; a malicious version to 5, otherwise a critical vulnerability to 59, otherwise a high one to 79; a package that is `left_behind` to 49; a repository that was not found, with no release for 730 days, to 49.
- `confidence = int(available * 100 + 0.5)`, where `available` is the sum of the normalized weights of the components that have data. Labels: 75 and above `high`, 45 and above `medium`, otherwise `low`.
- `classification` is `insufficient_data` when `available < 0.35`, or when none of `commit_activity`, `contributor_diversity`, `responsiveness` and `maintainer_activity` has data (ignoring any with a custom weight of 0), unless the package is deprecated or malicious, its repository is archived or disabled, or the last cap applies. Otherwise it is `classify(dvi)`.
- `deterioration` is `detect(signals)`. `model_version` is `dvi-1.1`.

### 9.4 Overall project DVI

`overall_dvi(items)` in `services/scoring/project.py` is the single definition used by the API summaries, the pipeline's scan summary and the CLI. `items` are `(dvi, classification, confidence, explicit_end)` tuples for the direct dependencies,
where `explicit_end` means deprecated, archived or disabled. Each scored item has weight `max(confidence / 100, 0.1)`. A `critical` or `dormant` item with `explicit_end` has weight at least 0.5. The result is
`int(sum(w * dvi) / sum(w) + 0.5)`, or `None` when nothing is scored. `insufficient_data` packages are included but carry little weight. The project health classification is `classify(overall_dvi)`.

## 10. Deterioration detection

`detect(signals)` in `services/detection/deterioration.py` reports observed facts only (counts, gaps and dates). It does not predict abandonment, does not speculate about individuals, and does not use the word probability.

| Code | Severity | Condition |
|---|---|---|
| `release_drought` | 3 or 2 | Needs 5 or more release dates. Baseline is `max(typical_gap(all intervals except the last two), 14)`. Gap is the days since the last release. Severity 3 when `gap > 6 x baseline` and `gap > 365`; severity 2 when `max(mean of the last two intervals, gap) > 3 x baseline` and `gap > 180` |
| `commit_decline` | 3 or 2 | Commits by people. Previous-year commits at least 10. Severity 3 when this year is 0; severity 2 when this year is below 30 percent of the previous year |
| `maintainer_disappearance` | 2 | "Core" authors are those with at least 5 commits in the prior year. Fires when at least half of them have no commits in the last year, but never when recent authors are only a sample. The message reports counts only |
| `contributor_concentration` | 1 or 2 | Recent commits total at least 10 and the top author has at least 90 percent. Severity 2 if the prior period also had at least 10 commits and the top share rose by 0.2 or more |
| `community_backlog` | 1 | Open pull requests at least 10 and merged pull requests in the last year below 20 percent of open |
| `slow_response` | 1 | Median first response to issues above 60 days |

Abandonment evidence is listed separately: `deprecated` (severity 3, includes the registry message), `archived` (3), `disabled` (3) and `repo_unavailable` (1, for a repository that was not found; the message says it may have been renamed, made private or deleted).

**Level.** `unknown` when there are no release dates, no commit count and no last commit. Otherwise the total is the sum of finding severities **plus** the severities of abandonment evidence, so a deprecated package never reads as `none`.
0 is `none`, 1 to 2 `low`, 3 to 4 `moderate`, 5 or more `high`.

## 11. Dependency graph

`services/graph/blast_radius.py` is iterative (no recursion) and uses `ROOT = "__root__"`. Self-loops, duplicate edges and edges into the root are ignored.

- `compute_depths(edges)` gives each reachable node its shortest distance from the root (direct dependencies are 1). Unreachable nodes are absent.
- `compute_blast_radius(nodes, edges)` gives each node (not the root) its number of distinct ancestors, where the root counts as one. Cycles are safe.
- `truncate_graph(nodes, edges, max_nodes)` keeps at most `max_nodes` non-root nodes in breadth-first order from the root (each level sorted by id), then nodes unreachable from the root, sorted. The root is always kept and is not counted.
  Edges are limited to kept nodes, sorted and de-duplicated. Returns `(kept_nodes, kept_edges, truncated)`. `max_nodes <= 0` raises `ValueError`.

Expansion (section 15.3) only follows production dependencies of direct production dependencies, up to `GRAVEYARD_TRANSITIVE_DEPTH` levels and `GRAVEYARD_MAX_GRAPH_NODES` packages.

## 12. Alternatives

### 12.1 Curated data

`services/alternatives/curated.json` maps `ecosystem -> normalized name -> [{"name": ..., "note": ...}]`. It lists 16 npm and 11 PyPI packages with documented replacements (for example `request`, `moment`, `node-sass`, `tslint` and `enzyme` for npm,
and `nose`, `pycrypto`, `mock`, `sklearn` and `fuzzywuzzy` for PyPI). An entry with `name: null` carries only a note, for cases where the standard library covers the need. `curated_for(ecosystem, normalized_name)` returns the entries.

### 12.2 Ranker (`ranker.py`)

- `tokenize(text)`: lower-case `[a-z0-9]+` tokens of length 2 or more, minus a small stop-word list of common English and packaging words (`the`, `and`, `for`, `with`, `js`, `node`, `python`, `library`, `package`, `module`, `simple`, `small`, `fast`, `lightweight`, and similar).
- `similarity(a, b)`: cosine similarity of term-frequency vectors built from description plus keywords. Names are not used. Empty input gives 0.0.
- `rank_candidates(target, candidates, limit=5)` first excludes a candidate that:
  - has a different ecosystem or the same normalized name as the target;
  - is deprecated;
  - has a DVI below 60, or a DVI that is not higher than the target's DVI (when both are known);
  - is **not curated** and has a similarity below `NON_CURATED_MIN_SIMILARITY` (0.35), shares fewer than 2 description or keyword terms with the target, or has a known confidence below `NON_CURATED_MIN_CONFIDENCE` (45).
- `rank_score = 0.5 x similarity + 0.3 x (dvi / 100, or 0.5 when the DVI is unknown) + 0.2 if curated`. Results are sorted by score descending then name, de-duplicated by normalized name, and cut to `limit`.
- Evidence strings: `Curated replacement: <note>`, `Description similarity 0.42`, `DVI 86 vs 23`, `Shared keywords: http, client`. `migration_note` is the curated note. The ranker never claims API compatibility.

### 12.3 Endpoint behavior

`GET /packages/{id}/alternatives` builds the candidate set from the curated entries plus, for npm, registry search results for the first three keywords (search results stop being added once there are 14 candidates). It assesses each candidate with the normal assessment path, ranks them, and stores
the result in `alternative_cache` for 24 hours. PyPI uses the curated list only.

## 13. Monitoring alerts

`diff_snapshots(prev, curr, same_model=True)` in `services/monitoring/alerts.py` compares two `{ "<ecosystem>:<normalized>": SnapshotSummary }` maps for packages present in both, and returns alerts sorted by `(package, kind)`. The classification rank is healthy 0,
stable 1, at_risk 2, critical 3, dormant 4. `insufficient_data` never counts as a drop. With `same_model=False` (the previous scan used another `MODEL_VERSION`) `classification_drop` and `deterioration` are not raised.

| Kind | Raised when |
|---|---|
| `classification_drop` | The rank got worse. Message: `` `x` moved from Stable to At Risk (DVI 72 → 51) `` |
| `deprecated` | Deprecated went from false to true |
| `archived` | The repository went from not archived to archived |
| `new_vulnerability` | There are vulnerability ids that were not present before. One alert lists them, sorted |
| `deterioration` | The level became `high` from any other level |

## 14. Persistence

`db/models.py` defines the SQLAlchemy 2 models; `ARCHITECTURE.md` section 5 lists the columns. Notes on behavior:

- Timestamps use `UTCDateTime`, which stores naive UTC and returns timezone-aware values (SQLite drops timezone information).
- `Scan.input` stores uploaded manifest text and reduced lock files as `{"files": [{"path", "content"}], "locks": [...]}` so that re-scans and monitoring work. `Scan.summary` stores `{"overall_dvi", "model_version", "packages": {"<ecosystem>:<name>": SnapshotSummary}}` and is what the next scan diffs against and what
  health history reads.
- **Two kinds of health.** `Package` and `HealthSnapshot` describe the latest version. `ProjectDependency` (`dvi`, `classification`, `confidence`, `deterioration_level`, `vulns`) describes the version that project uses, as of that scan. Projects on different versions of one package therefore do not affect each other.
  Rows from before migration `0002` have no health of their own; `common.dep_health` falls back to the package.
- `Package.signals` holds the serialized `PackageSignals` plus a `_registry` entry with cache metadata: `versions`, `dist_tags`, `deps` (npm dependencies per version), `requires` (PyPI), `vulns` (OSV results per version), `partial`, `repo_collected` and `last_release`.
- `projects` is unique on (`source_type`, `source_ref`), `packages` on (`ecosystem`, `normalized_name`). `packages` is indexed on `classification` and `dvi`; `health_snapshots` on (`package_id`, `observed_at`).
- Deleting a project cascades to scans, dependency rows, edges and notifications. Packages are shared and stay. A `project_dependencies.package_id` or `notifications.package_id` is set to null if its package is deleted.
- The `vulnerabilities` table exists in the schema and the migration but no code writes to it. OSV results are stored in `packages.signals`.
- `make_engine(url)`: for SQLite, `check_same_thread=False`, the parent directory is created, and each connection sets `foreign_keys=ON`, `synchronous=NORMAL`, `busy_timeout=5000`, plus `journal_mode=WAL` for file databases. `:memory:` databases use a static pool.
  `init_db(engine)` runs Alembic `upgrade head` programmatically using `backend/alembic.ini` and `backend/migrations/`, on every start of the app or CLI. `session_scope(factory)` commits on success and rolls back on error.

## 15. Jobs: runner, assessor, pipeline, scheduler

### 15.1 `JobRunner` and `SingleFlight` (`workers/runner.py`)

- `JobRunner(settings, session_factory, providers)` runs scans as asyncio tasks bounded by a semaphore of `GRAVEYARD_SCAN_CONCURRENCY`. `submit(scan_id)` is idempotent: it returns `False` and does nothing if that scan is already queued or running. `start()` sets scans left `running` back to
  `queued` and submits every queued scan, so a restart resumes work. `stop()` cancels running tasks. `wait_idle()` waits for all tasks, and the CLI and tests use it.
- `SingleFlight.do(key, coro_factory)` lets concurrent callers with the same key share one execution. `hold()` and `release()` bracket a period (while any scan or check runs) during which completed successful results stay available, for at most 300 seconds each, so overlapping scans do not refetch
  what a sibling just fetched. Failures are never kept. `fetch_many(sf, namespace, keys, batch_fn)` does the same for batches: the batch function is called once for keys nobody else is fetching, and the result maps each key to a value or an exception.

### 15.2 `Assessor` (`workers/assess.py`)

The assessor is the engine shared by scans, `POST /packages/check` and alternatives. It keeps a `PkgState` per package key (`<ecosystem>:<normalized>`) and runs these steps:

- `load_many(states)`: for each package, reuse the stored row when it has signals and health, no fetch error, was scored by the current `MODEL_VERSION`, is younger than `GRAVEYARD_CACHE_TTL_HOURS` and is not marked partial. Otherwise fetch the registry document (through single-flight, bounded by
  `GRAVEYARD_FETCH_CONCURRENCY`) and extract it. Registry failures become warnings. A 404 is a warning that does not mark the scan partial. Other failures mark it partial.
- `resolve(state)` returns the locked version if there is one, else calls `resolve_version` with the constraint. `deps_for(state, version)` returns production dependencies of a version (npm from the stored per-version map, refetching once if needed; PyPI from the latest release's `requires`).
- `collect_repos(states)`: GitHub signals for packages that have a repository URL. Direct dependencies always qualify; transitive ones only when a token is set. Repositories are batched 10 at a time. After a rate-limit response, or when GitHub rejects the token, the rest of the scan stops asking GitHub.
- `collect_vulns(states)`: OSV for the resolved version and for the latest one. Versions already stored in the package's `_registry.vulns` are not queried again. If `GRAVEYARD_OSV_ENABLED` is false nothing is queried and the security component stays missing.
- `score_and_save(states)`: runs `score()` for the resolved version (kept in `PkgState.info` for the project) and for the latest version, updates the package row, and appends a `HealthSnapshot` unless the result is unchanged and the last snapshot is under an hour old. A scoring failure for one package is recorded as a warning and an error on that package.

### 15.3 Scan pipeline (`workers/pipeline.py`)

`run_scan(scan_id, ctx)` never raises. It records progress in `Scan.stage`, in this order: `validating`, `discovering`, `parsing`, `resolving`, `collecting`, `vulnerabilities`, `scoring`, `reporting`. The final status is `completed`, `partially_completed` (an upstream call failed or was
limited, or data was partial; warnings say why) or `failed` (nothing usable: invalid or unreadable repository, no manifests, all manifests unparseable, or an unexpected error with a fixed message).

- **discovering.** For GitHub sources: `get_default_tree`, keep supported manifests that are at most 6 directories deep and not under `node_modules`, `vendor`, `.venv`, `venv`, `site-packages`, `dist`, `build`, `__pycache__`, `fixtures`, `__fixtures__` or `testdata`, or in a folder whose name is a template placeholder (`{{ ... }}`), sort shallowest first, keep at most 25 (with a warning), and fetch each with `get_raw` (1 MB
  cap, `GRAVEYARD_FETCH_CONCURRENCY` at once). Then fetch the files that requirements files name with `-r` or `-c`, up to 4 levels deep and never outside the repository; a file that is scanned anyway is not read twice. Then fetch at most 10 lock files that apply to those manifests (5 MB cap each); one that cannot be used only adds a warning. For uploads: use the stored files and warn about unsupported names.
- **parsing.** Look up each dependency in the lock files, warning when one is out of date. A dependency that is a folder of the project itself is skipped as `workspace`, because the registry may have an unrelated package of that name: either a lock file says so, or a scanned manifest has that name, its version fits, and no lock file has a registry version. Merge across manifests by `(ecosystem, normalized name)`, keeping every source file. A usable entry beats a skipped one, and the dependency type follows `prod` over `optional` over `peer` over `dev`. Dependencies are ordered by that priority and capped at `GRAVEYARD_MAX_DEPENDENCIES` (with a warning).
- **resolving.** Load and resolve direct dependencies, then expand breadth-first. Expansion follows production dependencies of production direct dependencies only (npm aliases lead to the real package; git, URL and path dependencies are left out), for `GRAVEYARD_TRANSITIVE_DEPTH` levels, within a budget of `GRAVEYARD_MAX_GRAPH_NODES` packages in total; exceeding it adds a warning. Progress is registry documents fetched over documents expected.
- **collecting, vulnerabilities, scoring.** As in the assessor.
- **reporting.** In one transaction: delete and rewrite `project_dependencies` and `dependency_edges` for the scan (skipped direct entries get a row without a package), compute depth and blast radius, compare the new snapshot summary with the previous completed scan's, and add a `notification` for each alert. The scan
  summary stores the overall DVI (`overall_dvi`) and the per-package snapshot map.

### 15.4 `Scheduler` (`workers/scheduler.py`)

A background loop calls `tick()` every `GRAVEYARD_MONITOR_POLL_SECONDS`. For each project with monitoring enabled and `next_monitor_at` in the past, `tick()` advances `next_monitor_at` by whole intervals until it is in the future (missed periods are skipped, not queued in a burst) and, if the project has no queued or running scan,
creates a scan and submits it. `create_scan_for_project` moves the stored input of an upload project to the new scan.

## 16. HTTP layer

- **`create_app(settings=None, providers=None, start_background=True)`** builds the engine, runs `init_db`, creates the runner and scheduler, and registers the routes. Tests pass fake providers and can set `start_background=False`. On startup the lifespan starts the runner and scheduler; on shutdown it stops them, closes the HTTP client and disposes the engine.
- **Lazy `app`.** `app.main` exposes `app` through a module-level `__getattr__` (PEP 562). `uvicorn app.main:app` works, but importing the module alone, as tests, the CLI and tooling do, does not create the database.
- **API docs.** `/api/docs` and `/api/openapi.json` are served only when `GRAVEYARD_API_TOKEN` is not set. ReDoc is off.
- **Auth and rate limit** (`api/v1/common.py`). `require_auth` is a router-level dependency on every router except the public `/health`; it compares the bearer token with `hmac.compare_digest`. `rate_limit` is a route-level dependency that uses one `TokenBucket` for the process, keyed by client host. `TokenBucket(per_minute)`
  has capacity and refill rate equal to `per_minute`, prunes full buckets once more than 10,000 keys are held, and exposes `allow(key)` and `retry_after(key)`.
- **Errors.** Exception handlers turn HTTP errors, validation errors (first error only, 300 characters) and unhandled exceptions into `{"detail": ...}`. Unhandled exceptions are logged with their type and return a generic 500.
- **Security headers.** Every response gets `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer` and `X-Frame-Options: DENY`. GZip is applied from 1 KB.
- **Static files.** When `GRAVEYARD_STATIC_DIR` contains an `index.html`, `/assets` is mounted with `Cache-Control: public, max-age=31536000, immutable`, and a catch-all serves files inside the directory or falls back to `index.html` (`no-cache`). Paths starting with `api/` return 404 and path traversal is refused.
  If no static directory exists, only the API is served.
- **Upload handling.** `POST /projects/scan` accepts JSON or multipart. It checks the declared size before reading, limits the multipart parser to 1,000 files and 50 fields, strips directory parts from file names, validates the name with `is_supported_manifest` or `is_lock_file`, requires UTF-8, and rejects the request when no file parses.
- **Serialization.** `scan_out`, `project_out`, `dependency_row` and `package_row` in `common.py` define the response objects listed in [API.md](API.md). `summarize` computes the per-project summary with `overall_dvi`.
- **Reports.** `report.py` builds the JSON structure and the Markdown document for `GET /projects/{id}/report`.

## 17. Command line

`python -m app.cli scan <path-or-url> [--json] [--fail-under N] [--ignore NAME] [--summary FILE] [--db PATH]` (run from `backend/`) runs the same pipeline in-process.

- A target starting with `http://`, `https://`, `git@`, `github.com/` or `www.github.com/` is parsed as a GitHub repository. Otherwise it is a path: a single supported manifest, or a directory whose supported manifests are collected with the same depth, skip-directory and 25-file limits as the pipeline (each at most 1 MB). Lock files next to the manifests, or above them inside the scanned directory, are used too.
- A temporary SQLite database is used and deleted afterwards unless `--db` names a file.
- Output is a table (package, version, DVI, class, notes) preceded by a summary line, or JSON with `--json` (`target`, `status`, `overall_dvi`, `lock_files`, `warnings`, `dependencies`, `failing`, `passed`). Warnings and failures go to stderr.
- `--fail-under` must be 0 to 100. Exit codes: 0 when no policy failed, 1 when a direct dependency that is not ignored has a DVI below `--fail-under`, is deprecated, or has a critical vulnerability, 2 for usage errors, a missing path, no manifests, or a failed scan.
- A package classified `insufficient_data` never fails because of its DVI, so an outage upstream cannot break a build.
- `--ignore` takes names separated by commas or spaces and can be repeated. `npm:name` or `pypi:name` limits an entry to one ecosystem. Ignored packages stay in the output, marked `ignored`.
- `--summary FILE` appends a Markdown summary, which the GitHub Action writes to the job page.
- `app.cli.provider_factory` is a hook that tests set to substitute fake providers.
