# Scoring: the Dependency Vitality Index (DVI)

The DVI is a 0 to 100 maintenance-health score for one package. It is built from observed signals
(registry metadata, repository activity, known vulnerabilities). Every number below is taken from
`backend/app/services/scoring/dvi.py` and `backend/app/services/detection/deterioration.py`. The
model version is `dvi-1.0` (`MODEL_VERSION` in `backend/app/domain.py`) and is stored with every
health snapshot.

The score is a heuristic. It is not a calibrated probability that a package will be abandoned, and
it does not predict anything. It is deterministic: the same signals and the same evaluation time
`now` always produce the same result. `now` is injected, never read from the clock inside scoring.

Missing data is `None`, never zero. A component with no data is left out of the average, and the
remaining weights are renormalised. Missing data lowers the confidence figure. It does not lower the
DVI.

## 1. Components and weights

| Component | Weight | What it measures |
|---|---|---|
| `release_freshness` | 0.20 | How long since the latest release, relative to the package's own release rhythm |
| `commit_activity` | 0.15 | Commits in the last 365 days, and days since the last commit |
| `contributor_diversity` | 0.15 | How many people committed recently, and whether one person dominates |
| `responsiveness` | 0.15 | Median first response to issues, issue closure ratio, PR merge ratio |
| `maintainer_activity` | 0.15 | Whether recent committers were also active in the prior year |
| `security` | 0.15 | Known OSV vulnerabilities affecting the resolved version |
| `repository_status` | 0.05 | Whether the source repository is active, archived, disabled or not found |

The weights sum to 1.00. `score()` accepts an optional weight override for experiments. The API
always uses the defaults. An unknown key, a negative value, or a total of zero or less raises
`ValueError`.

Aggregation:

```
dvi_raw = sum(weight_i * score_i) / sum(weight_i)     over components with score_i != None
```

## 2. Component rules

Interpolation is piecewise linear between the listed points and clamped to the first and last `y`
values. The notation `interp(x, [(x0,y0), (x1,y1), ...])` means that table.

### 2.1 release_freshness

- No release dates: missing.
- `days` = days from the latest stable release to `now`.
- If there are at least 3 releases: `baseline` = median of the gaps between consecutive releases,
  clamped to [30, 365] days. `ratio = days / baseline`.
  `score = interp(ratio, [(0,100), (1.5,100), (4,40), (10,10)])`.
- Otherwise: `score = interp(days, [(0,100), (180,100), (365,75), (730,50), (1460,25), (2920,10)])`.
- Mature floor: 50.

Only stable releases count. Pre-releases and dev releases are excluded from `release_dates` on both
registries. Yanked PyPI files are excluded.

### 2.2 commit_activity

Two sub-scores are averaged with equal weight when they are available:

- Commits in the last 365 days: `interp(c, [(0,0), (1,30), (12,70), (52,100)])`.
- Days since the last commit: `interp(d, [(0,100), (90,100), (365,60), (730,25), (1460,0)])`.

If neither is available, the component is missing. Mature floor: 40.

### 2.3 contributor_diversity

1. If the recent author map (commits in the last 365 days, by author) is non-empty:
   `n` = number of distinct authors.
   `score = interp(n, [(0,0), (1,30), (2,55), (3,70), (5,90), (8,100)])`.
   If `n >= 2` and the top author wrote more than 90% of those commits, subtract 15.
   Clamp to 0 to 100.
2. Else, if a contributor count is known: `score = interp(count, [(0,0), (1,25), (3,50), (10,80), (30,100)])`.
   In token mode this count is GitHub's `mentionableUsers` total. It is a proxy, not a commit-author count.
3. Else, if the recent author map is an empty dict (no commits found in 12 months): 0.
4. Otherwise: missing.

Mature floor: 30.

### 2.4 responsiveness

Each available sub-score is averaged with equal weight:

- Median first response to issues, in days: `interp(d, [(0,100), (2,100), (14,70), (60,35), (180,0)])`.
- Closure ratio = closed issues in the last 365 days / (closed + currently open). When the total is
  greater than zero: `interp(r, [(0,0), (0.5,60), (0.8,100)])`.
- Merge ratio = PRs merged in the last 365 days / (merged + currently open). Same interpolation.

If none are available, the component is missing. There is no mature floor.

The median response time is computed from the 30 most recent issues. For each issue, the first
comment by someone other than the issue author is used. If there is none, the close time is used.
If the issue is still unanswered and open for more than 30 days, `now` is used. Otherwise the issue
is excluded.

These fields come only from GraphQL, so they are missing when no `GITHUB_TOKEN` is set.

### 2.5 maintainer_activity

`R` = recent commit authors (last 365 days). `P` = prior commit authors (365 to 730 days ago).

1. If both `R` and `P` are missing: missing.
2. If `P` is non-empty: `retention = |P intersect R| / |P|`.
   `score = interp(retention, [(0,10), (0.5,60), (1,100)])`.
   If `retention < 1` and at least one author is in `R` but not in `P`, add 10 (cap 100).
3. Else if `R` is non-empty: `score = interp(|R|, [(1,60), (3,100)])`.
4. Else: 5.

Mature floor: 30.

### 2.6 security

- `vulns_checked` is false (OSV disabled or unavailable): missing.
- No known vulnerabilities for the resolved version: 100.
- Otherwise `score = max(0, 100 - total)`, where each vulnerability costs:

| OSV severity | Penalty |
|---|---|
| critical | 50 |
| high | 35 |
| moderate | 20 |
| low | 10 |
| unknown (or no severity) | 20 |

An extra 10 is added to any vulnerability with no known fixed version. Severity comes from OSV
`database_specific.severity`. The values `medium` and `moderate` both map to `moderate`. Anything
else maps to `unknown`.

There is no mature floor.

### 2.7 repository_status

| Status | Score |
|---|---|
| active | 100 |
| archived | 0 |
| disabled | 0 |
| not_found | 20 |
| unknown (no source repository known) | missing |

## 3. Mature packages

A package is mature when all of the following hold:

- its first release is at least 3 years old (`first_release`, or the earliest release date);
- it has at least 10 release dates;
- it is not deprecated;
- its repository is neither archived nor disabled;
- it has no known critical or high severity vulnerability.

For a mature package, a component below its floor is raised to the floor, and the evidence says so.
The floors are: release_freshness 50, commit_activity 40, contributor_diversity 30, maintainer_activity 30.
The intent is that a long-lived, finished library is not scored as dead just because it stopped
changing. Responsiveness, security and repository_status have no floor.

## 4. From components to the DVI

1. `dvi = int(clamp(dvi_raw, 0, 100) + 0.5)` (round half up).
2. Caps are applied in this order, and each one adds a sentence to `caps`:
   - deprecated (registry marks it deprecated): `dvi = min(dvi, 15)`;
   - source repository archived or disabled: `dvi = min(dvi, 25)`.
   A `not_found` repository is not capped.

### Confidence

`available` = sum of the normalised weights of components that have a score.

- `confidence = int(available * 100 + 0.5)`.
- Label: `high` if confidence >= 75, `medium` if >= 45, otherwise `low`.

### Classification

- `insufficient_data` if `available < 0.35` and the package is neither deprecated nor has an
  archived or disabled repository.
- Otherwise `classify(dvi)`:

| DVI | Classification |
|---|---|
| 80 to 100 | healthy |
| 60 to 79 | stable |
| 40 to 59 | at_risk |
| 20 to 39 | critical |
| 0 to 19 | dormant |

The `critical` label here refers to the DVI band. It has nothing to do with vulnerability severity.

## 5. Deterioration (separate from the DVI)

Deterioration is reported beside the DVI and does not change it. Findings are observed facts (counts,
gaps and dates), not predictions and not claims about individuals.

### 5.1 Findings

| Code | Severity | Rule |
|---|---|---|
| `release_drought` | 3 or 2 | Needs at least 5 release dates. `baseline` = max(median of the gaps except the last two, 14 days). `gap` = days since the last release. `recent` = max(mean of the last two gaps, gap). Severity 3 if `gap > 6 * baseline` and `gap > 365`. Severity 2 if `recent > 3 * baseline` and `gap > 180`. |
| `commit_decline` | 3 or 2 | Needs at least 10 commits in the earlier 12 months. Severity 3 if the last 12 months have 0 commits. Severity 2 if they have fewer than 30% of the earlier count. |
| `maintainer_disappearance` | 2 | Core = prior-period authors with at least 5 commits. Finding if at least 50% of the core have no commits in the last 12 months. |
| `contributor_concentration` | 1 or 2 | Needs at least 10 sampled recent commits, and the top author wrote at least 90% of them. Severity 2 if the earlier period also had at least 10 commits and the top author's share rose by at least 20 points. |
| `community_backlog` | 1 | At least 10 PRs are open, and the number merged in the last 12 months is below 20% of that open count. |
| `slow_response` | 1 | Median first response to issues is over 60 days. |

Abandonment evidence is listed separately and counts toward the level as well:

| Code | Severity | When |
|---|---|---|
| `deprecated` | 3 | Registry marks the package deprecated |
| `archived` | 3 | Source repository is archived |
| `disabled` | 3 | Source repository is disabled on GitHub |
| `repo_unavailable` | 1 | Source repository not found |

### 5.2 Level

- `unknown` if there are no release dates, no `commits_last_365d`, and no `last_commit`.
- Otherwise, `total` = sum of finding severities + sum of abandonment severities:
  `none` if 0, `low` if 1 to 2, `moderate` if 3 to 4, `high` if 5 or more.

## 6. Project overall DVI

One definition, in `backend/app/services/scoring/project.py` (`overall_dvi`), used by the API
(project summary, overview, health), the scan summary and the CLI. It is a confidence-weighted
mean over the direct dependencies that have a DVI:

- `w = max(confidence / 100, 0.1)`;
- if the package is `dormant` or `critical` **and** deprecated or its repository is archived or
  disabled, `w = max(w, 0.5)`: that low score rests on explicit evidence, not on missing data;
- `overall_dvi = int(sum(w * dvi) / sum(w) + 0.5)`; `null` when nothing is scored.

Packages classified `insufficient_data` are included, but carry little weight because their
confidence is low. The per-dependency `--fail-under` check in the CLI uses each package's own DVI.

## 7. Worked example

These results come from running the real code (`score()` and `summarize()`) on a hypothetical PyPI
package, `examplelib`, with `now = 2026-12-14`:

- release dates: 2025-01-10, 2025-05-10, 2025-09-06, 2025-12-20, 2026-04-01, 2026-08-15;
- first release 2023-03-01; repository active with 1,200 stars;
- last commit 2026-11-20; 48 commits in the last 365 days, 60 in the prior year;
- recent authors `{alice: 30, bob: 12, carol: 6}`; prior authors `{alice: 40, dave: 15, erin: 5}`;
- 9 contributors listed; 20 open issues, 80 closed in the last year; median first response 6 days;
- 10 open PRs, 40 merged in the last year;
- one moderate vulnerability (`GHSA-aaaa-bbbb-cccc`) with fix available in 2.4.1.

| Component | Weight | Score | Weight x score |
|---|---|---|---|
| release_freshness | 0.20 | 100.00 | 20.00 |
| commit_activity | 0.15 | 98.50 | 14.78 |
| contributor_diversity | 0.15 | 70.00 | 10.50 |
| responsiveness | 0.15 | 96.67 | 14.50 |
| maintainer_activity | 0.15 | 53.33 | 8.00 |
| security | 0.15 | 80.00 | 12.00 |
| repository_status | 0.05 | 100.00 | 5.00 |
| **Total** | **1.00** | | **84.78** |

How some components came out:

- Release freshness: the last release was 121 days ago. The median gap is 119 days, so the ratio is
  121/119 = 1.02. That falls inside the flat part of the curve, which scores 100.
- Commit activity: `interp(48, ...) = 97.0` and `interp(24 days, ...) = 100`. Average = 98.5.
- Contributor diversity: 3 authors gives 70. The top author has 30 of 48 commits (62.5%), so no penalty.
- Maintainer activity: 1 of 3 prior authors still committing gives `interp(1/3) = 43.33`. Two new
  authors add 10, for 53.33.
- Security: a moderate penalty of 20, with a fix known, leaves 80.

Result: `dvi = 85`, classification `healthy`, confidence 100 (all seven components present), label `high`.
Deterioration: `low`, with one finding, `maintainer_disappearance` (severity 2): 2 of the 3 core
prior-period authors have no commits in the last year.

A second package, `thin-pkg`, has only one release date and no repository, and was not checked for
vulnerabilities. Only `release_freshness` has data (score 100). Its available weight is 0.20, below
0.35, so its classification is `insufficient_data`. Its DVI is still 100, but its confidence is 20 and
its label is `low`.

Project overall, treating the three packages as the direct dependencies of one project: `examplelib`
(DVI 85, confidence 100), `thin-pkg` (DVI 100, confidence 20, `insufficient_data`), and a third package
`old-pkg` (deprecated and archived, DVI 15, confidence 55). The API summary (section 6A) gives 65. The
scan summary (section 6B) gives 50, the mean of 85 and 15, because `thin-pkg` is excluded.

## 8. Versioning

`MODEL_VERSION` is `dvi-1.0`. Each `health_snapshots` row records the model version that produced it.
Any change to a weight, interpolation point, cap, floor or threshold changes the score. It should
therefore come with a new model version string, so that stored history stays interpretable.
