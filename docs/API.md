# REST API reference (v1)

All routes live under `/api/v1`, take and return JSON (except the report download and the 204 responses), and are
implemented in `backend/app/api/v1/`. When the API token is not set, an interactive OpenAPI page is served at
`/api/docs` and the schema at `/api/openapi.json`. Both are disabled when `GRAVEYARD_API_TOKEN` is set.

Contents: [Conventions](#1-conventions) | [Endpoint index](#2-endpoint-index) | [Typical flow](#3-typical-flow) |
[Shared objects](#4-shared-objects) | [System](#5-system) | [Projects and scans](#6-projects-and-scans) |
[Packages](#7-packages) | [Notifications](#8-notifications)

The examples assume the server is on `http://127.0.0.1:8000` and set a shell variable:

```bash
BASE=http://127.0.0.1:8000/api/v1
# Only needed when GRAVEYARD_API_TOKEN is set on the server:
AUTH=(-H "Authorization: Bearer $GRAVEYARD_API_TOKEN")
```

Without a token, drop `"${AUTH[@]}"` from the commands.

## 1. Conventions

### 1.1 Authentication

Authentication is off by default. When the server has `GRAVEYARD_API_TOKEN` set, every `/api/v1` route requires

```
Authorization: Bearer <token>
```

The comparison is constant time. A missing or wrong token returns `401` with `{"detail": "Missing or invalid API token."}` and a
`WWW-Authenticate: Bearer` header. The only exempt endpoint is `GET /api/v1/health`. There are no user accounts and no
scopes: the one token grants access to everything.

### 1.2 Rate limits

Three routes start outbound work and are rate limited with an in-memory token bucket per client IP:

- `POST /api/v1/projects/scan`
- `POST /api/v1/projects/{id}/rescan`
- `POST /api/v1/packages/check`

The bucket holds `GRAVEYARD_RATE_LIMIT_PER_MIN` tokens (default 10), starts full, and refills continuously at that many tokens per
minute. The limit is shared by the three routes. When it is exceeded the response is `429` with
`{"detail": "Too many requests. Please slow down."}` and a `Retry-After` header (whole seconds). The limiter runs
after the auth check, resets when the process restarts, and keys on the direct client address, so behind a reverse proxy
all clients may share one bucket. All other routes are not rate limited.

### 1.3 Errors

Every error body is `{"detail": "<string>"}`, including validation errors (a short single string, at most 300 characters, in the
form `Invalid request: <field>: <message>`) and unhandled exceptions (`500`, `"Internal server error."`). Unknown paths under
`/api` and wrong methods also return JSON.

| Status | Meaning |
|---|---|
| 400 | Invalid input that passed type validation (bad repository URL, bad ecosystem or package name, unreadable upload) |
| 401 | Missing or invalid bearer token |
| 404 | Project, scan, package or notification not found |
| 409 | `health` or `report` requested for a project with no completed scan |
| 413 | Upload too large or too many files |
| 415 | Upload with an unsupported file name |
| 422 | Missing or malformed parameters or body |
| 429 | Rate limit exceeded |
| 502 | `packages/check`: the registry is unavailable |
| 504 | `packages/check` or `alternatives`: the work took longer than 30 seconds |

### 1.4 Types

- Timestamps are ISO 8601 strings in UTC (for example `2026-06-01T12:00:00+00:00`). Fields shown as `string|null` are `null` when unknown.
- A missing measurement is `null`, never `0`.
- `classification` is one of `healthy`, `stable`, `at_risk`, `critical`, `dormant`, `insufficient_data`.
- `ecosystem` is `npm` or `pypi`. `dep_type` is `prod`, `dev`, `optional` or `peer`.
- Lists use `page` (from 1) and `page_size` (1 to 200, default 50) and return `{items, total, page, page_size}`.

## 2. Endpoint index

| Method | Path | Purpose | Success |
|---|---|---|---|
| GET | `/health` | Liveness and server flags (no auth) | 200 |
| GET | `/overview` | Totals, class counts, recent scans, unread alerts, trend | 200 |
| POST | `/projects/scan` | Start a scan from a GitHub URL or uploaded manifests | 202 |
| POST | `/projects/{id}/rescan` | Start another scan of a project | 202 |
| GET | `/projects` | List projects | 200 |
| GET | `/projects/{id}` | One project with its 20 latest scans | 200 |
| DELETE | `/projects/{id}` | Delete a project and its scans | 204 |
| GET | `/projects/{id}/health` | Aggregated health of the latest completed scan | 200 |
| GET | `/projects/{id}/dependencies` | Filterable, sortable dependency table | 200 |
| GET | `/projects/{id}/graph` | Dependency graph with blast radius | 200 |
| GET | `/projects/{id}/report` | Markdown or JSON report download | 200 |
| POST | `/projects/{id}/monitor` | Enable scheduled re-scans | 200 |
| DELETE | `/projects/{id}/monitor` | Disable scheduled re-scans | 200 |
| GET | `/scans/{id}` | Scan status and progress | 200 |
| GET | `/packages` | Leaderboard of every scored package | 200 |
| POST | `/packages/check` | Score one package on demand | 200 |
| GET | `/packages/{id}` | Package detail with full evidence | 200 |
| GET | `/packages/{id}/history` | Score history | 200 |
| GET | `/packages/{id}/alternatives` | Ranked alternatives | 200 |
| GET | `/notifications` | Alerts, newest first | 200 |
| POST | `/notifications/{id}/read` | Mark one alert read | 204 |
| POST | `/notifications/read-all` | Mark all alerts read | 204 |

## 3. Typical flow

Submit a scan, poll it, read the project health and dependency table, then open one package.

```bash
# 1. Submit a public GitHub repository. Returns 202 immediately.
curl -s "${AUTH[@]}" -X POST "$BASE/projects/scan" \
  -H "Content-Type: application/json" \
  -d '{"repo_url": "https://github.com/pallets/flask"}'
# {"scan_id": 1, "project_id": 1, "status": "queued"}

# 2. Poll until status is completed, partially_completed or failed.
#    progress.done / progress.total and `stage` show where it is.
until s=$(curl -s "${AUTH[@]}" "$BASE/scans/1" | python3 -c 'import sys,json; print(json.load(sys.stdin)["status"])'); \
      [ "$s" = completed ] || [ "$s" = partially_completed ] || [ "$s" = failed ]; do sleep 2; done
echo "$s"

# 3. Read the aggregated health and the lowest-scoring direct dependencies.
curl -s "${AUTH[@]}" "$BASE/projects/1/health"

# 4. List direct dependencies, lowest DVI first.
curl -s "${AUTH[@]}" "$BASE/projects/1/dependencies?direct=true&sort=dvi&page_size=20"

# 5. Open one package using `package_id` from a dependency row.
curl -s "${AUTH[@]}" "$BASE/packages/42"
curl -s "${AUTH[@]}" "$BASE/packages/42/alternatives"
```

Notes:

- A scan that finishes as `partially_completed` still has scores. Its `warnings` list says what was missing (for example GitHub rate
  limiting). A `failed` scan has an `error` message and no results.
- `health`, `report` and `graph` read the latest completed scan, so they keep returning the previous result while a re-scan runs.
  `dependencies` and `graph` return empty results if the project has never completed a scan; `health` and `report` return 409.
- Submitting the same GitHub repository again reuses the same project. If that project already has a queued or running scan, the
  response returns that scan instead of creating a new one.

## 4. Shared objects

### ScanOut

| Field | Type | Notes |
|---|---|---|
| `id` | integer | |
| `project_id` | integer | |
| `status` | string | `queued`, `running`, `completed`, `partially_completed` or `failed` |
| `stage` | string\|null | Current stage, or `null` before a scan starts |
| `stages` | string[] | The eight stage names in order: `validating`, `discovering`, `parsing`, `resolving`, `collecting`, `vulnerabilities`, `scoring`, `reporting` |
| `progress` | `{done, total}` | Registry fetches completed and expected; both `0` before fetching begins |
| `created_at`, `started_at`, `finished_at` | string\|null | |
| `error` | string\|null | A fixed, user-safe message when `status` is `failed` |
| `warnings` | string[] | Reasons a scan is partial, parse warnings, caps applied |
| `manifests` | object[] | `{path, ecosystem, dependencies, error}` for each manifest read; `error` is `null` when it parsed. `lock` is added when a lock file supplied versions |

### ProjectOut

| Field | Type | Notes |
|---|---|---|
| `id`, `name` | integer, string | |
| `source_type` | string | `github` or `upload` |
| `source_ref` | string | Lower-cased canonical repository URL, or `upload:<random id>` |
| `created_at` | string | |
| `monitor_enabled` | boolean | |
| `monitor_interval_hours` | integer | Default 24 |
| `next_monitor_at` | string\|null | |
| `last_scan` | ScanOut\|null | The newest scan of any status |
| `summary` | object | `{overall_dvi, total, counts}` from the latest completed scan. `overall_dvi` is `integer\|null`, `total` counts all rows (direct, transitive and skipped), `counts` has one integer per classification (counting packages that were scored, direct and transitive) |

`GET /projects/{id}` adds `scans`: up to 20 ScanOut objects, newest first.

### DependencyRow

| Field | Type | Notes |
|---|---|---|
| `package_id` | integer\|null | Use with `/packages/{id}`. `null` for skipped entries (git, path, URL, workspace) |
| `name`, `ecosystem` | string | |
| `constraint` | string | The manifest constraint, `""` if none |
| `resolved_version` | string\|null | The locked version, or the newest one the constraint allows |
| `locked` | boolean\|null | Whether `resolved_version` came from a lock file. `null` on scans made before this was recorded |
| `latest_version` | string\|null | |
| `outdated` | boolean\|null | `null` when either version is missing or unparseable |
| `dvi` | integer\|null | 0 to 100, for `resolved_version`. This and the next three fields can differ from the package's own page, which describes the latest version |
| `classification` | string\|null | |
| `confidence` | integer\|null | 0 to 100 |
| `deterioration_level` | string\|null | `none`, `low`, `moderate`, `high` or `unknown` |
| `last_release` | string\|null | Date of the newest stable release |
| `last_commit` | string\|null | |
| `vuln_count` | integer | Known vulnerabilities for the resolved version |
| `deprecated`, `archived` | boolean | |
| `direct` | boolean | |
| `depth` | integer | 1 for direct dependencies |
| `blast_radius` | integer\|null | Number of distinct packages that depend on it, directly or not, plus the project root |
| `dep_type` | string | |
| `source_files` | string[] | Manifests that declare it (empty for transitive rows) |
| `skipped_reason` | string\|null | `git`, `url`, `path`, `workspace`, `editable` or `invalid` |

### PackageRow

`{id, name, ecosystem, latest_version, dvi, classification, confidence, deterioration_level, deprecated, archived, last_release, vuln_count, fetched_at}`.
Types match DependencyRow; `id` is the package id and `fetched_at` is when the registry data was fetched.

### PackageDetail

| Field | Type | Notes |
|---|---|---|
| `id`, `ecosystem`, `name`, `description`, `latest_version`, `repo_url` | | `repo_url` is `null` when no GitHub repository was found |
| `registry_url` | string | npmjs.com or pypi.org page |
| `license` | string\|null | |
| `assessed_version` | string\|null | The version that `health` and `vulnerabilities` describe |
| `health` | HealthResult\|null | See below |
| `signals` | object | The observed inputs (see below) |
| `vulnerabilities` | object[] | `{id, summary, severity, aliases, fixed_in, url}`. `severity` is `critical`, `high`, `moderate`, `low` or `unknown` |
| `fetched_at` | string\|null | |
| `fetch_error` | string\|null | Set when the registry lookup failed |
| `partial` | boolean | True when some data could not be fetched |
| `used_by` | object[] | `{project_id, name, resolved_version, dvi}` for projects whose latest completed scan includes the package |

`signals` fields: `ecosystem`, `name`, `latest_version`, `release_dates`, `first_release`, `deprecated`, `deprecation_message`,
`description`, `keywords`, `license`, `repo_url`, `repo_name` (`owner/name` as GitHub calls it now), `repo_status` (`active`, `archived`, `disabled`, `not_found` or `null`), `stars`,
`last_commit`, `commits_last_365d`, `commits_prev_365d`, `commit_authors_recent`, `commit_authors_prior` (login to commit count),
`bot_commits_recent`, `bot_commits_prior`, `last_human_commit`, `recent_authors_sampled` (the author map covers only the newest
commits), `contributors_count`, `open_issues`, `open_prs`, `open_items` (both together, when GitHub gave only the sum), `closed_issues_last_365d`, `merged_prs_last_365d`,
`median_issue_response_days`, `estimated` (names of the counts above that are estimates),
`vulnerabilities`, `vulns_checked`, `sources`. Any of them can be `null` when not observed.

HealthResult:

```json
{
  "dvi": 72, "classification": "stable", "confidence": 85, "confidence_label": "high",
  "components": [
    {"key": "release_freshness", "weight": 0.2, "score": 100.0, "explanation": "...", "evidence": ["..."]}
  ],
  "caps": [],
  "deterioration": {
    "level": "low",
    "findings": [{"code": "slow_response", "severity": 1, "message": "..."}],
    "abandonment_evidence": []
  },
  "model_version": "dvi-1.1"
}
```

`score` is `null` for a component with no data; the `explanation` says what is missing. How the numbers are produced is in
[SCORING.md](SCORING.md).

## 5. System

### GET /health

No authentication. Always returns 200, including when the database check fails.

```bash
curl -s $BASE/health
```

```json
{"status": "ok", "version": "1.0.0", "db": "ok", "github_token": true, "osv_enabled": true}
```

`db` is `ok` or `error`. `github_token` and `osv_enabled` are booleans; the token itself is never returned.

### GET /overview

```bash
curl -s "${AUTH[@]}" $BASE/overview
```

| Field | Type | Notes |
|---|---|---|
| `projects`, `packages` | integer | Row counts |
| `counts` | object | Packages per classification |
| `avg_dvi` | number\|null | Mean DVI over scored packages, excluding `insufficient_data`, one decimal |
| `recent_scans` | ScanOut[] | Newest 5 |
| `alerts` | object[] | Up to 5 unread notifications (same shape as [section 8](#8-notifications)) |
| `trend` | `{date, avg_dvi}`[] | Daily mean DVI of health snapshots over the last 90 days, oldest first |

## 6. Projects and scans

### POST /projects/scan

Rate limited. Starts a scan and returns at once. Send either JSON or multipart form data. Any other content type returns 422.

**JSON body**

| Field | Type | Required | Notes |
|---|---|---|---|
| `repo_url` | string | yes | A public GitHub repository: `https://github.com/o/r`, `github.com/o/r`, `o/r` or `git@github.com:o/r.git`. Other hosts, ports, userinfo and odd characters are rejected |
| `name` | string | no | Project name, trimmed, at most 200 characters. Defaults to `owner/repo`. Sending it again renames the project |

```bash
curl -s "${AUTH[@]}" -X POST $BASE/projects/scan -H "Content-Type: application/json" \
  -d '{"repo_url": "github.com/pallets/flask", "name": "Flask"}'
```

**Multipart body**

| Field | Type | Required | Notes |
|---|---|---|---|
| `files` | file, repeatable | yes | `files[]` is also accepted. Allowed names: `package.json`, `pyproject.toml`, `requirements*.txt`, plus the lock files `package-lock.json`, `npm-shrinkwrap.json`, `yarn.lock`, `pnpm-lock.yaml`, `bun.lock`, `poetry.lock`, `uv.lock` and `pdm.lock` (up to 5 MB). A lock file needs its manifest in the same request. Any directory part of the file name is dropped |
| `name` | string | no | Defaults to the first file name |

Limits: at most `GRAVEYARD_MAX_FILES` files (default 10), each at most `GRAVEYARD_MAX_UPLOAD_BYTES` bytes (default 1,000,000; 5 MB for a lock file), UTF-8 text.
A request whose declared size exceeds `max_files x max_upload_bytes + 5 MB + 64 KB` is rejected before it is read. Each upload creates a
new project.

```bash
curl -s "${AUTH[@]}" -X POST $BASE/projects/scan \
  -F "files=@package.json" -F "files=@package-lock.json" -F "files=@requirements.txt" -F "name=my-app"
```

**Response 202**

```json
{"scan_id": 12, "project_id": 5, "status": "queued"}
```

`status` is the scan's current status, so it can be `running` when an existing active scan was reused.

| Status | Cause |
|---|---|
| 400 | Invalid GitHub URL; an upload file is not UTF-8; none of the uploaded manifests could be parsed; a lock file cannot be read, or was sent without its manifest |
| 413 | Too many files, a file over the size limit, or an oversized request |
| 415 | An uploaded file has an unsupported name |
| 422 | Neither `repo_url` nor files given, invalid JSON, `name` not a string, or an unsupported content type |
| 429 | Rate limit |

### POST /projects/{id}/rescan

Rate limited. No body. Queues a new scan of the project. Upload projects reuse the stored manifests. If the project already
has a queued or running scan, that scan is returned.

```bash
curl -s "${AUTH[@]}" -X POST $BASE/projects/5/rescan
```

Returns 202 with the same shape as `scan`. Errors: 404, 429.

### GET /projects

Returns `{"items": [ProjectOut, ...]}`, newest first. No parameters.

```bash
curl -s "${AUTH[@]}" $BASE/projects
```

### GET /projects/{id}

Returns ProjectOut plus `scans`. Errors: 404.

```bash
curl -s "${AUTH[@]}" $BASE/projects/5
```

### DELETE /projects/{id}

Deletes the project with its scans, dependency rows, edges and notifications. Packages and their history are kept because other projects may use
them. Returns 204 with no body. Errors: 404.

```bash
curl -s "${AUTH[@]}" -X DELETE $BASE/projects/5
```

### GET /projects/{id}/health

Aggregates the latest completed scan.

```bash
curl -s "${AUTH[@]}" $BASE/projects/5/health
```

| Field | Type | Notes |
|---|---|---|
| `project_id`, `scan_id` | integer | `scan_id` is the completed scan used |
| `overall_dvi` | integer\|null | Confidence-weighted mean over direct dependencies ([SCORING.md](SCORING.md), section 6) |
| `classification` | string\|null | The DVI band of `overall_dvi` |
| `counts` | object | Packages per classification |
| `total`, `direct`, `transitive` | integer | Rows in the scan; `transitive = total - direct` |
| `vulnerable`, `deprecated`, `archived` | integer | Rows with known vulnerabilities, a deprecation flag, or an archived repository |
| `confidence_avg` | integer\|null | Mean confidence of direct dependencies, rounded |
| `coverage` | object | `{registry, repository, vulnerabilities_checked}`: how many scored packages have registry data, a known repository status, and a completed vulnerability check. Compare with `total` to see how complete the evidence is |
| `top_risks` | DependencyRow[] | Up to 5 direct dependencies with the lowest DVI |
| `history` | object[] | Up to the last 30 completed scans, oldest first: `{scan_id, finished_at, overall_dvi, model_version}`. Values from different model versions are not comparable |

Errors: 404; 409 when the project has no completed scan.

### GET /projects/{id}/dependencies

Dependencies from the latest completed scan, or an empty list when there is none.

| Parameter | Type | Default | Notes |
|---|---|---|---|
| `q` | string | none | Case-insensitive substring of the name, at most 200 characters |
| `ecosystem` | string | none | `npm` or `pypi` |
| `classification` | string | none | One of the six classifications |
| `direct` | boolean | none | `true` for direct only, `false` for transitive only |
| `dep_type` | string | none | `prod`, `dev`, `optional` or `peer` |
| `sort` | string | `dvi` | `name`, `dvi`, `blast_radius`, `last_release`, `confidence`, each with an optional `-` prefix for descending. `dvi` is ascending, so the weakest packages come first. Rows with no value sort last |
| `page` | integer | 1 | At least 1 |
| `page_size` | integer | 50 | 1 to 200 |

```bash
curl -s "${AUTH[@]}" "$BASE/projects/5/dependencies?direct=true&classification=at_risk&sort=-blast_radius"
```

Returns `{items: DependencyRow[], total, page, page_size}`. `total` is the count after filtering. Errors: 404; 422 for an invalid parameter
(an unknown `sort` lists the allowed values).

### GET /projects/{id}/graph

The dependency graph of the latest completed scan, built for drawing.

| Parameter | Type | Default | Notes |
|---|---|---|---|
| `max_nodes` | integer | server `GRAVEYARD_MAX_GRAPH_NODES` (400) | 1 to 1000. The root does not count. Nodes are kept in breadth-first order from the root |
| `classification` | string | none | Keep only matching packages and their ancestors, so each stays connected to the root |

```bash
curl -s "${AUTH[@]}" "$BASE/projects/5/graph?classification=critical"
```

```json
{
  "nodes": [
    {"id": "root", "package_id": null, "label": "root", "ecosystem": null, "classification": null, "dvi": null,
     "direct": false, "depth": 0, "blast_radius": null},
    {"id": "42", "package_id": 42, "label": "requests", "ecosystem": "pypi", "classification": "healthy", "dvi": 91,
     "resolved_version": "2.32.3", "direct": true, "depth": 1, "blast_radius": 1}
  ],
  "edges": [{"source": "root", "target": "42"}],
  "truncated": false,
  "depth_limit": 3
}
```

| Field | Notes |
|---|---|
| `nodes[].id` | The root is `"root"`. Every other id is the package id as a string, and `package_id` is the same value as an integer |
| `nodes[].depth`, `blast_radius` | As in DependencyRow. The root has depth 0 and no blast radius |
| `edges` | `{source, target}` using node ids |
| `truncated` | True when `max_nodes` cut the graph |
| `depth_limit` | `GRAVEYARD_TRANSITIVE_DEPTH + 1`: the deepest level a scan can produce (direct dependencies are level 1) |

Skipped entries have no package and do not appear. A project with no completed scan returns only the root node. Errors: 404.

### GET /projects/{id}/report

Downloads a report for the latest completed scan.

| Parameter | Type | Default | Notes |
|---|---|---|---|
| `format` | string | `md` | `md` or `json` |

```bash
curl -s "${AUTH[@]}" -OJ "$BASE/projects/5/report?format=md"
```

The response is an attachment named `graveyard-<project-slug>-<YYYYMMDD>.<md|json>`. The JSON form has the keys `generated_at`,
`project` (`id`, `name`, `source_type`, `source_ref`), `scan` (ScanOut), `health` (the health object above), `dependencies`
(every DependencyRow, direct first, then lowest DVI first) and `notes`. The Markdown form contains the same information as
tables. Errors: 404; 409 when there is no completed scan; 422 for another `format`.

### POST /projects/{id}/monitor

Turns on scheduled re-scans. Not rate limited.

| Body field | Type | Default | Notes |
|---|---|---|---|
| `interval_hours` | integer | 24 | 1 to 168. The body itself is optional |

```bash
curl -s "${AUTH[@]}" -X POST $BASE/projects/5/monitor -H "Content-Type: application/json" -d '{"interval_hours": 12}'
```

Returns 200 `{"monitor_enabled": true, "interval_hours": 12, "next_run_at": "<timestamp>"}`. The first re-scan is one interval from now.
Errors: 404; 422 for an out-of-range value. See [ARCHITECTURE.md](ARCHITECTURE.md) for scheduler behavior.

### DELETE /projects/{id}/monitor

Turns monitoring off and clears `next_monitor_at`.

```bash
curl -s "${AUTH[@]}" -X DELETE $BASE/projects/5/monitor
```

Returns 200 `{"monitor_enabled": false}`. Errors: 404.

### GET /scans/{id}

Returns ScanOut. Poll this after submitting a scan. Errors: 404.

```bash
curl -s "${AUTH[@]}" $BASE/scans/12
```

## 7. Packages

### GET /packages

The leaderboard: every package that has a DVI, across all projects and ad hoc checks.

| Parameter | Type | Default | Notes |
|---|---|---|---|
| `q` | string | none | Case-insensitive substring of the name, at most 200 characters |
| `ecosystem` | string | none | `npm` or `pypi` |
| `classification` | string | none | |
| `deprecated` | boolean | none | |
| `sort` | string | `-dvi` | `dvi` (lowest first), `-dvi` (highest first), `name`, `-name`, `last_release`, `-last_release`. Both `last_release` forms order newest release first |
| `page`, `page_size` | integer | 1, 50 | `page_size` 1 to 200 |

```bash
curl -s "${AUTH[@]}" "$BASE/packages?sort=dvi&classification=dormant&page_size=10"
```

Returns `{items: PackageRow[], total, page, page_size}`. Errors: 422.

### POST /packages/check

Rate limited. Resolves, collects and scores one package synchronously (30 second limit) and stores the result, so it also appears in the
leaderboard.

| Body field | Type | Required | Notes |
|---|---|---|---|
| `ecosystem` | string | yes | `npm` or `pypi`, case-insensitive |
| `name` | string | yes | Up to 214 characters; scoped npm names such as `@types/node` are accepted |

```bash
curl -s "${AUTH[@]}" -X POST $BASE/packages/check -H "Content-Type: application/json" \
  -d '{"ecosystem": "npm", "name": "left-pad"}'
```

Returns PackageDetail plus `warnings` (string[]). Errors: 400 for an unknown ecosystem or invalid name, 404 when the registry has no such
package, 422 for a malformed body, 429, 502 when the registry is unavailable, 504 on timeout. The check uses the latest version.

### GET /packages/{id}

Returns PackageDetail. Errors: 404.

| Parameter | Type | Notes |
|---|---|---|
| `version` | string | Describe the package at this version. It must have been checked by a scan that uses it; otherwise the latest version is described. `assessed_version` in the response says which one it is |

```bash
curl -s "${AUTH[@]}" $BASE/packages/42
curl -s "${AUTH[@]}" "$BASE/packages/42?version=2.19.0"    # the version from a dependency row
```

### GET /packages/{id}/history

Score history for the package, oldest first. A snapshot is recorded when a scan changes the result or when the previous snapshot is more than
an hour old.

```bash
curl -s "${AUTH[@]}" $BASE/packages/42/history
```

Returns `{"items": [{observed_at, dvi, classification, confidence, deterioration_level, model_version}]}`. Errors: 404.

### GET /packages/{id}/alternatives

Candidate replacements: entries from a curated list, plus (for npm) registry search results for the package's first three keywords. Each
candidate is scored, filtered and ranked ([DESIGN.md](DESIGN.md), section 8). The result is cached for 24 hours.

```bash
curl -s "${AUTH[@]}" $BASE/packages/42/alternatives
```

```json
{
  "items": [
    {"name": "axios", "ecosystem": "npm", "similarity": 0.31, "rank_score": 0.62, "dvi": 88, "curated": true,
     "evidence": ["Curated replacement: ...", "Description similarity 0.31", "DVI 88 vs 12"],
     "migration_note": "...", "package_id": 77, "latest_version": "1.7.9", "classification": "healthy"}
  ],
  "computed_at": "2026-06-01T12:00:00+00:00",
  "note": "Suggestions combine curated replacements, registry search and maintenance health. API compatibility is not verified; review each candidate before migrating."
}
```

`items` is empty when nothing qualifies. `package_id`, `latest_version` and `classification` are `null` if the candidate could not be
scored. Errors: 404, 504.

## 8. Notifications

Alerts are created when a re-scan finds a change in a package against the project's previous completed scan.

```json
{"id": 3, "project_id": 5, "package_id": 42, "kind": "classification_drop",
 "message": "`left-pad` moved from Stable to At Risk (DVI 72 → 51)", "created_at": "2026-06-01T12:00:00+00:00", "read": false,
 "resolved_version": "1.1.0"}
```

`kind` is `classification_drop`, `deprecated`, `archived`, `new_vulnerability` or `deterioration`. `package_id` can be `null`.
`resolved_version` is the version the project uses according to its latest completed scan. Pass it as `version` to
`GET /packages/{id}`: the alert is about that version, and the latest one may not be affected.

### GET /notifications

| Parameter | Type | Default | Notes |
|---|---|---|---|
| `unread` | boolean | none | `true` for unread only, `false` for read only |

```bash
curl -s "${AUTH[@]}" "$BASE/notifications?unread=true"
```

Returns `{"items": [...]}`, newest first, at most 100.

### POST /notifications/{id}/read

Marks one alert read. Returns 204. Errors: 404.

```bash
curl -s "${AUTH[@]}" -X POST $BASE/notifications/3/read
```

### POST /notifications/read-all

Marks every alert read. Returns 204.

```bash
curl -s "${AUTH[@]}" -X POST $BASE/notifications/read-all
```
