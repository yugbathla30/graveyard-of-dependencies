# Data sources

Graveyard of Dependencies reads from five public endpoints. Nothing else is contacted. The
host allowlist is enforced in code (`ALLOWED_HOSTS` in `backend/app/services/providers/http.py`):

```
registry.npmjs.org   pypi.org   api.github.com   raw.githubusercontent.com   api.osv.dev
```

Every outbound request must be HTTPS on port 443, with no userinfo. A redirect is followed only for `GET`, only
to the same host, and at most 3 times (this covers renamed GitHub repositories and non-canonical PyPI names). Any other
redirect is a provider error. Request bodies and responses are capped (see
section 6). The request `User-Agent` is `graveyard-of-dependencies/1.0`.

## 1. Summary

| Source | Endpoint used | Needed for | Auth | Missing when it fails |
|---|---|---|---|---|
| npm registry | `GET https://registry.npmjs.org/<name>` (full packument) | npm package metadata, releases, deprecation, dependencies | none | package not scored (registry error) |
| PyPI JSON API | `GET https://pypi.org/pypi/<name>/json` | PyPI package metadata, releases, deprecation, requirements | none | package not scored (registry error) |
| GitHub REST / GraphQL | `api.github.com` (`/repos`, `/commits`, `/git/trees`, `/graphql`) | repository status, commit and contributor activity, issues and PRs | optional `GITHUB_TOKEN` | repository components missing |
| raw.githubusercontent.com | `GET .../<owner>/<repo>/<branch>/<path>` | manifest and lock file contents | none (the token is never sent to this host) | that manifest is skipped, or the lock file is not used (warning) |
| OSV.dev | `POST /v1/querybatch`, `GET /v1/vulns/{id}` | known vulnerabilities for the resolved and the latest version | none | security component missing |

## 2. npm registry

Request: `GET https://registry.npmjs.org/<name>`. Scoped names are encoded with the slash escaped
(`@scope%2Fname`). The full packument is requested, which can be large.

Fields used (`npm_extract` in `backend/app/services/extract.py`):

- `dist-tags.latest` gives the latest version. If it is absent, the highest version that satisfies `*` is used.
- `versions` keys give the version list. Each version's date comes from `time[<version>]`.
  Release dates include only stable semver versions. Pre-releases are excluded.
- `time.unpublished` present, or no versions: the package is treated as unavailable.
- `deprecated` on the latest version gives the deprecation flag and message.
- `description`, `keywords`, `license`, `repository`, `homepage` (repository URL is extracted leniently;
  non-GitHub URLs are ignored).
- `dependencies` of the latest version, and of the version in use, give the transitive dependencies used by graph expansion
  (runtime dependencies only). An alias (`npm:real-name@^1`) leads to the real package.

Size: a record holds the manifest of every version ever published, so popular packages have records of 30 MB and more (`vite`,
`next`, `prisma`). It is transferred with gzip, stays compressed in memory, and is unpacked and decoded piece by piece while only the fields
above are kept (`backend/app/services/providers/bigjson.py`). A record over 120 MB (unpacked) is replaced with the `/latest` manifest for the
package (`_partial: true`). The scan is then flagged as partially completed, the warning says the document was too large, and the
version list is incomplete.

Rate limits: the code applies no npm-specific quota. Concurrency is limited by `GRAVEYARD_FETCH_CONCURRENCY`
(default 8). A 429 response is retried with backoff (section 4).

## 3. PyPI JSON API

Request: `GET https://pypi.org/pypi/<name>/json` (name percent-encoded). The response is the latest
release's metadata plus the `releases` map.

Fields used (`pypi_extract`):

- `info.version` gives the latest version.
- `releases` keys give the version list. A version's date is the earliest `upload_time_iso_8601` among its
  files. Yanked files are ignored. Pre-releases and dev releases are excluded from release dates.
- `info.classifiers` containing `Development Status :: 7 - Inactive` marks the package deprecated.
- `info.project_urls` (source, repository, code or GitHub links are preferred) and `info.home_page` give
  the repository URL. About one in ten of the most downloaded packages names no repository there. Then `info.description` (the README) is searched
  for a GitHub link whose repository is named like the package. It is used only when all such links have the same owner.
- `info.requires_dist` of the **latest release** gives the dependencies used for transitive expansion.
  Requirements whose marker mentions `extra` are skipped. This is not the requirement list of the
  resolved version, so transitive results for PyPI can differ from what the resolved version requires.
- `info.license_expression`, `info.license`, or a `License ::` classifier gives the license.

Large records are read as for npm. Rate limits: no PyPI-specific quota is applied in code. Concurrency and retries work as for npm.

## 4. GitHub

GitHub is used only for repository signals and for locating manifests. Only public repositories are
supported. A token is optional. Links to GitHub's own pages, such as `github.com/sponsors/<name>`, are not taken for repositories.

### 4.1 Without a token (REST)

- `GET /repos/{owner}/{repo}`: `full_name` (the current name, if the repository was renamed), `archived`, `disabled`, `stargazers_count`,
  `open_issues_count` (issues and pull requests together), `default_branch`. A 404 becomes `repo_status = not_found`.
- `GET /repos/{owner}/{repo}/commits` twice: `since` the last 365 days, and `since` 730 days ago with
  `until` 365 days ago. Each call requests one page of up to 100 commits. Commit counts are therefore
  capped at 100 per window (a full page is reported as "at least 100"), and author attribution uses those same newest
  100 commits.
- Not available in REST mode: separate counts of open issues and pull requests, closed issues, merged pull requests, issue
  response time, and contributor count. The responsiveness component is therefore missing. The sum of open issues and pull requests is enough to tell a
  finished library from an abandoned one ([SCORING.md](SCORING.md) section 3).

### 4.2 With `GITHUB_TOKEN` (GraphQL)

- Three repositories are asked for per request (`GRAPHQL_BATCH` in `backend/app/services/providers/github.py`), four requests
  at a time (`GH_PARALLEL` in `backend/app/workers/assess.py`). Three cost the same single point of GitHub's hourly budget as one.
- Fields requested per repository: `nameWithOwner`, `isArchived`, `isDisabled`, `stargazerCount`; open issues and open PRs
  totals; the 100 most recently updated issues among those closed and updated in the last 365 days, with their total
  (only the share really closed in that period is counted, because GitHub's `since` filter means "updated since"); the
  100 most recently updated merged PRs (see [SCORING.md](SCORING.md) 2.4 for how a longer list is estimated);
  `mentionableUsers` total; the date of the newest commit; the number of commits in the recent and the prior window
  and the newest 100 of each (for author names); and the 30 most recent issues, each with its first 5 comments
  (for the response-time median).
- **Cut answers.** GitHub stops a query that takes too much effort. The status is still 200, with
  `RESOURCE_LIMITS_EXCEEDED` errors next to null fields and empty lists
  ([documentation](https://docs.github.com/en/graphql/overview/rate-limits-and-query-limits-for-the-graphql-api)).
  Taken at face value, such gaps look like a project that nobody works on. So every answer is checked: each error is
  traced to its repository, and each list is compared with its total. The part that is incomplete (commits, or
  issues and pull requests) is asked for again on its own. Commits that are still incomplete are read through the
  REST API, as in 4.1. What remains missing is left out of the score, lowers its confidence, and marks the scan as
  partially completed with a warning.
- A `NOT_FOUND` error for one repository sets `repo_status = not_found` for that repository only. A
  `RATE_LIMITED` error aborts the batch. When GitHub cannot answer a batch at all, its repositories are asked for one
  by one, so a repository that is too big does not cost the others their signals. After three batches in a row
  without any answer, the rest of the scan goes on without GitHub.
- The query was validated against GitHub's published GraphQL schema (`@octokit/graphql-schema` 16.0.0).

### 4.3 Manifest discovery

- `GET /repos/{owner}/{repo}` gives the default branch.
- `GET /repos/{owner}/{repo}/git/trees/{branch}?recursive=1` gives the blob paths. When the response's
  `truncated` flag is set, the non-recursive root listing is also read and merged in, so root-level manifests are still found.
  Manifests deeper in a very large repository may still be missed.
- Supported manifests are chosen with `is_supported_manifest` and `_path_allowed`: directory depth up to 6,
  and not under `node_modules`, `vendor`, `.venv`, `venv`, `site-packages`, `dist`, `build`, `__pycache__`, or a test data
  directory (`fixtures`, `__fixtures__`, `testdata`): its manifests are input for tests, not dependencies of the project. The same goes for
  project templates (folders named `{{ ... }}`).
  They are sorted shallowest first and capped at 25 (`MAX_MANIFESTS`). A warning is added when there are more.

### 4.4 Raw file fetch

`GET https://raw.githubusercontent.com/<owner>/<repo>/<branch>/<path>` for each selected manifest and for files that requirements
files name with `-r` or `-c` (at most 25), capped at 1 MB each, and for at most 10 lock files that belong to them, capped at 5 MB each. No `Authorization` header is sent to this host, even when a token is set.

### 4.5 GitHub rate limits

- Unauthenticated REST: GitHub's documented limit is 60 requests per hour per IP. A repository scan needs
  two commit requests plus repository and tree requests, so a few repositories exhaust it quickly.
- With a token the REST limit is higher, and GraphQL uses a separate points budget. Either way,
  `GITHUB_TOKEN` is the difference between a usable scan and a rate-limited one.
- GitHub also limits bursts of heavy requests. It then answers 403 with `Retry-After`. Up to 60 seconds are waited
  for; anything longer counts as a rate-limit response.
- Once a repository-signal request gets a rate-limit response, the rest of that scan makes no further
  repository-signal requests to GitHub. Repository components are then missing for the affected packages,
  and the scan is marked partially completed. Raw manifest fetches are not affected by this flag.

## 5. OSV.dev

- `POST /v1/querybatch` is sent for each version in use and for the latest version. Queries are sent in chunks of 500 (`BATCH_SIZE`)
  with `{package: {name, ecosystem}, version}`. Ecosystem names are `npm` and `PyPI`.
- For each returned vulnerability ID, `GET /v1/vulns/{id}` fetches the advisory. Up to 8 detail requests
  run at once. An in-process LRU keeps the last 2,000 advisories.
- From each advisory the code takes: severity from `database_specific.severity` (critical, high,
  moderate or medium, low), else from the CVSS v3 vector, otherwise unknown; the first fixed version above the one in
  use, from the `affected` ranges that match the package name (`GIT` ranges are skipped); and the ADVISORY reference URL.
- `MAL-` records (malicious packages) are critical. Withdrawn advisories are dropped. Records that share an id or
  alias, such as the GHSA and PYSEC entries for one CVE, are merged.
- Results for a version are remembered inside the package's stored signals, so an unchanged package is
  not queried again until its cache entry is refreshed.
- `GRAVEYARD_OSV_ENABLED=false` skips OSV entirely. Then the security component is missing for every
  package. There is no API key.

## 6. Size limits

| Response | Cap | On overflow |
|---|---|---|
| npm packument | 120 MB | falls back to `/latest` (partial) |
| PyPI JSON | 120 MB | registry error for that package |
| npm `/latest` fallback | 2 MB | registry error |
| GitHub tree | 20 MB | tree read fails (scan error) |
| GitHub JSON and GraphQL | 30 MB default | provider error |
| Raw manifest | 1 MB | manifest skipped (warning, partial) |
| Raw lock file | 5 MB | lock file not used (warning) |
| OSV advisory detail | 2 MB | advisory kept with unknown severity |

Any response over its cap raises `ResponseTooLarge`. Bodies are unpacked as a stream, so the cap applies to the size after
decompression.

## 7. Retries and failure handling

Implemented in `HttpClient._request` (`backend/app/services/providers/http.py`):

- Up to 3 attempts. The delay is exponential from 0.5 s, capped at 30 s. A `Retry-After` header, if
  present, replaces the computed delay.
- Retried: timeouts, connection and read errors, and HTTP 429, 500, 502, 503 and 504.
- A 403 or 429 with `x-ratelimit-remaining: 0` is not retried. It raises `RateLimited` immediately, with
  the reset time when GitHub provides it.
- HTTP 404 raises `NotFound`. Any other 4xx raises a provider error without retry.
- Request timeout is `GRAVEYARD_HTTP_TIMEOUT` (default 15 s).

Effects on a scan:

| Failure | Effect |
|---|---|
| Repository 404, or private, or no default branch | Scan fails: "Repository not found, or it is private." |
| GitHub rate limit while reading the repository | Scan fails: "GitHub rate limit reached while reading the repository. Try again later." |
| GitHub rejects the token (HTTP 401) | Reading a repository: the scan fails with "GitHub rejected the token in GITHUB_TOKEN. Check that it is correct and has not expired." Repository signals: missing, and the warning says the same. |
| Other GitHub error while reading the repository | Scan fails: "Could not read the repository from GitHub. Try again later." |
| One manifest cannot be fetched | That manifest is skipped. Warning added, scan partially completed. If none can be read, the scan fails. |
| A lock file cannot be fetched or read | Versions are resolved from the manifest's constraints. Warning, not marked partial. |
| npm or PyPI 404 for a dependency | Package recorded as not found on the registry (warning). Not marked partial. |
| npm or PyPI other error for a dependency | Package unusable. Warning, scan partially completed. |
| GitHub rate limit or error for repository signals | Repository components missing for those packages. Warning, partially completed. |
| OSV error | Security component missing. Warning, partially completed. |
| OSV detail fetch fails for one advisory | Advisory kept with severity unknown (penalty 20, plus 10 if no fix known). |
| Manifest does not parse | That manifest is skipped (warning, partial). If none parse, the scan fails. |

A partially completed scan still produces scores. Missing components lower the confidence figure. They
do not lower the DVI. See `docs/SCORING.md`.

## 8. Caching

- Per-package cache: a registry fetch and its repository signals are stored with the package. They are
  reused for `GRAVEYARD_CACHE_TTL_HOURS` (default 24). An entry that is stale, that has a fetch error, that was
  marked partial, that lacks version data, or that was scored by another model version is fetched again.
- Concurrent scans share in-flight fetches (single-flight). Successful results are kept while any scan is
  running, for up to 300 seconds. Failures are never kept.
- Batching: 3 repositories per GraphQL request, 500 queries per OSV batch.
