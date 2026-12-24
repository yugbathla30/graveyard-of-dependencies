# Scoring: the Dependency Vitality Index (DVI)

The DVI is a 0 to 100 maintenance-health score for one package. It is built from observed signals
(registry metadata, repository activity, known vulnerabilities). Every number below is taken from
`backend/app/services/scoring/dvi.py` and `backend/app/services/detection/deterioration.py`. The
model version is `dvi-1.1` (`MODEL_VERSION` in `backend/app/domain.py`) and is stored with every
health snapshot.

The score is a heuristic. It is not a calibrated probability that a package will be abandoned, and
it does not predict anything. It is deterministic: the same signals and the same evaluation time
`now` always produce the same result. `now` is injected, never read from the clock inside scoring.

Missing data is `None`, never zero. A component with no data is left out of the average, and the
remaining weights are renormalised. Missing data lowers the confidence figure. It does not lower the
DVI.

A score describes one version of a package. For a project that is the version it uses (from the lock file when
there is one). The package's own page, history and leaderboard entry describe the latest version.

**People, not bots.** Commits by automation accounts (`dependabot[bot]`, `renovate`, names ending in `-bot`) are
left out of every rule below that looks at commits or authors, and so are automated issue replies. The rules are in
`backend/app/services/bots.py`.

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
- If there are at least 3 releases: `baseline` = typical gap between consecutive releases,
  clamped to [30, 365] days. `ratio = days / baseline`.
  `score = interp(ratio, [(0,100), (1.5,100), (4,40), (10,10)])`.
- Otherwise: `score = interp(days, [(0,100), (180,100), (365,75), (730,50), (1460,25), (2920,10)])`.
- Quiet packages have a lowest score (section 3).

The typical gap is the **time-weighted median**: sort the gaps, add them up from the shortest, and take the gap at
which half of the total time is reached. A plain median misleads because releases come in bursts: `requests` has a
plain median gap of 9 days, yet it normally goes months without a release (its typical gap is 130 days).

Only stable releases count. Pre-releases and dev releases are excluded from `release_dates` on both
registries. Yanked PyPI files are excluded.

### 2.2 commit_activity

Two sub-scores are averaged with equal weight when they are available:

- Commits by people in the last 365 days: `interp(c, [(0,0), (1,30), (12,70), (52,100)])`. When bots appear among
  the sampled commits, `c` is the total multiplied by the share of commits written by people.
- Days since the last commit by a person (the last commit of any kind if no bot was seen): `interp(d, [(0,100), (90,100), (365,60), (730,25), (1460,0)])`.

If neither is available, the component is missing. Quiet packages have a lowest score (section 3).

### 2.3 contributor_diversity

1. If the recent author map (commits in the last 365 days, by author) is non-empty:
   `n` = number of distinct authors.
   `score = interp(n, [(0,0), (1,30), (2,55), (3,70), (5,90), (8,100)])`.
   If `n >= 2` and the top author wrote more than 90% of those commits, subtract 15.
   Clamp to 0 to 100.
2. Else, if the recent author map is an empty dict (no commits by people in 12 months): 0.
3. Else, if a contributor count is known: `score = interp(count, [(0,0), (1,25), (3,50), (10,80), (30,100)])`.
   In token mode this count is GitHub's `mentionableUsers` total. It is a proxy, not a commit-author count, and it
   covers everyone who ever took part, which is why it is only used when recent authors could not be read.
4. Otherwise: missing.

GitHub returns at most 100 commits per window. For a busier repository the authors are those of the newest 100
commits, and the evidence says so.

Quiet packages have a lowest score (section 3).

### 2.4 responsiveness

Up to three sub-scores are averaged:

- Median first response to issues, in days: `interp(d, [(0,100), (2,100), (14,70), (60,35), (180,0)])`.
- Closure ratio = closed issues in the last 365 days / (closed + currently open). When the total is
  greater than zero: `interp(r, [(0,0), (0.5,60), (0.8,100)])`.
- Merge ratio = PRs merged in the last 365 days / (merged + currently open). Same interpolation.

**A few cases prove little.** One old pull request without a reply says nothing about a project in which hardly anything
is ever opened. Each sub-score therefore has the weight `min(n / 10, 1)`, where `n` is the total of the issues (first two) or
pull requests (third) it is based on. With fewer than 10 issues and pull requests together, the component is missing, and the
evidence shows what there was. It is also missing when none of the three is available. There is no floor.

Issues closed and pull requests merged are counted from the 100 most recently updated ones. When a repository has
more than that, the count is estimated and the evidence says "about": closed issues from the share of the sample that
was really closed within the year, merged pull requests from the merge rate over the stretch the sample covers.

The median response time is computed from the 30 most recent issues, leaving out those older than two years (they do
not describe how the project responds today) and those opened by bots. For each issue, the first
comment by a person other than the issue author is used. If there is none, the close time is used.
If the issue is still unanswered and open for more than 30 days, `now` is used. Otherwise the issue
is excluded.

These fields come only from GraphQL, so they are missing when no `GITHUB_TOKEN` is set.

### 2.5 maintainer_activity

`R` = recent commit authors (last 365 days). `P` = prior commit authors (365 to 730 days ago).

1. If both `R` and `P` are missing: missing.
2. If `P` is non-empty: `retention` = share of the commits in `P` that were written by people who are also in `R`.
   Counting commits and not heads matters: most projects have many one-off contributors, and nobody expects them back.
   `score = interp(retention, [(0,10), (0.5,60), (1,100)])`.
   If `retention < 1` and at least one author is in `R` but not in `P`, add 10 (cap 100).
   If `R` is only a sample (more than 100 commits in the year), the score is at least `interp(|R|, [(1,60), (3,100)])`:
   someone missing from the newest 100 commits may have committed earlier in the year.
3. Else if `R` is non-empty: `score = interp(|R|, [(1,60), (3,100)]) * interp(c, [(1,0.3), (12,1)])`, where `c` is the
   number of their commits. A stray fix or two after a silent year does not make someone a maintainer.
4. Else: 5.

Quiet packages have a lowest score (section 3).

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

An extra 10 is added to any vulnerability with no known fixed version above the one in use.

- **Severity** comes from OSV `database_specific.severity` (`medium` and `moderate` both map to `moderate`). Without
  that label it is derived from the CVSS v3 vector (9.0 critical, 7.0 high, 4.0 moderate). Otherwise it is `unknown`.
- **One flaw counts once.** The same CVE is often published by GitHub (`GHSA-...`) and by PyPA (`PYSEC-...`). Records
  that share an id or alias are merged, keeping the highest known severity.
- **Malicious packages.** OSV's `MAL-...` records count as critical, and cap the DVI (section 4).
- Withdrawn advisories are ignored.

There is no floor.

### 2.7 repository_status

| Status | Score |
|---|---|
| active | 100 |
| archived | 0 |
| disabled | 0 |
| not_found | 20 |
| unknown (no source repository known) | missing |

## 3. Quiet packages: finished or abandoned?

Silence can mean that a library is done, or that nobody is there any more. Two groups of packages get a lowest score
(a floor) for some components, so that silence alone does not make them look dead. When a component is raised to its
floor, the evidence says so and names the reason.

| Component | Finished library, version 1.0 or higher | Finished library below 1.0, or mature package |
|---|---|---|
| `release_freshness` | 70 | 50 |
| `commit_activity` | 50 | 40 |
| `contributor_diversity` | 40 | 30 |
| `maintainer_activity` | 40 | 30 |

Responsiveness, security and repository_status have no floor.

### 3.1 Finished libraries

Small libraries such as `once`, `inherits` and `es-errors` need a handful of releases and are then done. A package counts as
finished when all of these hold (`is_finished`). `age` is the time since its first release, in years:

- `age` is at least 2;
- its repository was found and is open;
- it is not deprecated, and it has no known vulnerability of any severity;
- it has at least 1 and at most `interp(age, [(2,10), (5,50)])` releases;
- at most `interp(age, [(2,5), (5,30)])` issues and pull requests are open, both together. When that number is not known,
  `age` must be at least 5 and at most 30 issues may be open.

The limits are stricter for young packages because many releases in a short time followed by silence describe a project
that stopped, not one that is done. Open issues count because they show whether people are waiting for something. Without a
token GitHub reports only the sum of open issues and pull requests, which is what this rule needs.

### 3.2 Mature packages

A package that is not finished counts as mature when all of these hold (`is_mature`):

- its first release is at least 3 years old;
- it has at least 10 releases;
- it is not deprecated, and its repository is neither archived nor disabled;
- it has no known critical or high severity vulnerability.

**Work that piles up lowers these floors.** When people made at most 2 commits in the last 365 days, the last release is at
least 730 days old, and more than 30 issues and pull requests are open, every floor is multiplied by
`interp(open, [(30,1), (150,0)])`. With 150 or more waiting there is no floor left. `prelude-ls` and `enzyme` have both been
silent for years. The first has about 30 open issues and pull requests and keeps its floors. The second has about 280, from
people who ask for changes that nobody makes, and loses them.

## 4. From components to the DVI

1. `dvi = int(clamp(dvi_raw, 0, 100) + 0.5)` (round half up).
2. Caps are applied in this order, and each one adds a sentence to `caps`:
   - deprecated (registry marks it deprecated): `dvi = min(dvi, 15)`;
   - source repository archived or disabled: `dvi = min(dvi, 25)`;
   - version reported as malicious: `dvi = min(dvi, 5)`;
   - otherwise, a critical vulnerability in the version: `dvi = min(dvi, 59)`, so never better than at risk;
   - otherwise, a high-severity vulnerability in the version: `dvi = min(dvi, 79)`, so never healthy;
   - left behind (below): `dvi = min(dvi, 49)`;
   - source repository not found and the last release at least 730 days old: `dvi = min(dvi, 49)`.
   The last four caps are only listed when they lower the score.

**Left behind.** `babel-core` was replaced by `@babel/core` years ago, but its repository is as busy as ever. The activity of a
repository says nothing about a package that no longer gets any of it. A package counts as left behind when its repository is
active with at least 50 commits by people in the last 365 days, it has at least 10 releases, and its last release is older than
both of these:

- 730 days, or 1,460 days when the repository is named after the package (`dateutil/dateutil` for `python-dateutil`). There, work
  without a release may just be slow;
- six times its typical gap between releases (as in 2.1), at most 3 years.

Type stubs from DefinitelyTyped (`@types/...`) are never left behind: npm marks those that are no longer needed as deprecated.
Those from typeshed (`types-...`) get the longer limit.

### Confidence

`available` = sum of the normalised weights of components that have a score.

- `confidence = int(available * 100 + 0.5)`.
- Label: `high` if confidence >= 75, `medium` if >= 45, otherwise `low`.

### Classification

- `insufficient_data` if `available < 0.35`, or if none of the four activity components (commit activity,
  contributor diversity, responsiveness, maintainer activity) has data. Release dates and a vulnerability check alone
  cannot tell a finished package from a dead one. This does not apply to a package that is deprecated, malicious,
  whose repository is archived or disabled, or whose repository is gone (the last cap above): that evidence is enough.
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
| `release_drought` | 3 or 2 | Needs at least 5 release dates. `baseline` = max(typical gap, as in 2.1, over all gaps except the last two; 14 days). `gap` = days since the last release. `recent` = max(mean of the last two gaps, gap). Severity 3 if `gap > 6 * baseline` and `gap > 365`. Severity 2 if `recent > 3 * baseline` and `gap > 180`. |
| `commit_decline` | 3 or 2 | Counts commits by people. Needs at least 10 in the earlier 12 months. Severity 3 if the last 12 months have 0 commits. Severity 2 if they have fewer than 30% of the earlier count. |
| `maintainer_disappearance` | 2 | Core = prior-period authors with at least 5 commits. Finding if at least 50% of the core have no commits in the last 12 months. Not reported when the last 12 months had more than 100 commits, because then only the newest 100 are known. |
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

These results come from running the real code (`score()` and `overall_dvi()`) on a hypothetical PyPI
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
| commit_activity | 0.15 | 98.50 | 14.77 |
| contributor_diversity | 0.15 | 70.00 | 10.50 |
| responsiveness | 0.15 | 96.67 | 14.50 |
| maintainer_activity | 0.15 | 83.33 | 12.50 |
| security | 0.15 | 80.00 | 12.00 |
| repository_status | 0.05 | 100.00 | 5.00 |
| **Total** | **1.00** | | **89.27** |

How some components came out:

- Release freshness: the last release was 121 days ago. The gaps are 102, 105, 119, 120 and 136 days, 582 in total. Half of that (291) is reached inside the 119-day gap,
  so the typical gap is 119 days and the ratio is 121/119 = 1.02. That falls inside the flat part of the curve, which scores 100.
- Commit activity: `interp(48, ...) = 97.0` and `interp(24 days, ...) = 100`. Average = 98.5.
- Contributor diversity: 3 authors gives 70. The top author has 30 of 48 commits (62.5%), so no penalty.
- Maintainer activity: alice wrote 40 of the 60 prior commits and is still committing, so retention is 2/3 and
  `interp(2/3) = 73.33`. Two new authors add 10, for 83.33.
- Security: a moderate penalty of 20, with a fix known, leaves 80.

Result: `dvi = 89`, classification `healthy`, confidence 100 (all seven components present), label `high`.
Deterioration: `low`, with one finding, `maintainer_disappearance` (severity 2): 2 of the 3 core
prior-period authors have no commits in the last year.

A second package, `thin-pkg`, has only one release date and no repository, and was not checked for
vulnerabilities. Only `release_freshness` has data (score 100). Its available weight is 0.20, and nothing is known
about activity in its repository, so its classification is `insufficient_data`. Its DVI is still 100, but its confidence is 20 and
its label is `low`.

Project overall, treating the three packages as the direct dependencies of one project: `examplelib`
(DVI 89, confidence 100), `thin-pkg` (DVI 100, confidence 20, `insufficient_data`), and a third package
`old-pkg` (deprecated and archived, DVI 15, confidence 55). By section 6 the weights are 1.00, 0.20 and 0.55, so the
overall DVI is `(89 + 20 + 8.25) / 1.75 = 67`.

## 8. Versioning

`MODEL_VERSION` is `dvi-1.1`. Each `health_snapshots` row records the model version that produced it.
Any change to a weight, interpolation point, cap, floor or threshold changes the score. It should
therefore come with a new model version string, so that stored history stays interpretable.

When the model version changes, cached packages are fetched and scored again on the next scan, whatever their age.
The first scan after that does not raise `classification_drop` or `deterioration` alerts, because the two scores are
not comparable. New deprecations, archived repositories and vulnerabilities still alert.

### Changes in dvi-1.1

Each of these fixes a way in which `dvi-1.0` misjudged real packages. The regression tests are in
`backend/tests/unit/test_score_accuracy.py`. `backend/tests/unit/test_real_packages.py` checks the result for 399 real npm and
PyPI packages, from `react` and `numpy` to `babel-core` and `PyPDF2`.

| Before | Now | Seen in |
|---|---|---|
| A repository with no commits for a year scored up to 100 for contributor diversity, because everyone who ever took part was counted | 0 (30 for a mature package) | any dormant popular repository |
| Bot commits counted as maintenance | Only people count | 30 of `certifi`'s 38 commits in a year |
| The usual release interval was a plain median, set by bursts of patch releases | Time-weighted median | `flask`, `requests`, `lodash` |
| One-off contributors counted as maintainers who left | Retention is weighted by commits | `axios`, `flask` |
| People missing from a sample of 100 commits were reported as having "no commits in the last 12 months" | Not reported for a sample | busy repositories |
| At most 50 merged pull requests could be seen | Counted or estimated | `express` (92 merged) |
| Closed issues included old ones that merely got a new comment | Only issues closed in the year | `requests` (146, not 201) |
| Quick replies from years ago made a dormant project look responsive | Issues older than two years are ignored | dormant repositories |
| One flaw published as GHSA and PYSEC was deducted twice | Merged | most PyPI vulnerabilities |
| "Fixed in" could name an older release line or a commit hash | The first fix above the version in use | packages with several release lines |
| Malicious packages had unknown severity and could be healthy | Critical, DVI at most 5 | `MAL-` advisories |
| A version with a critical vulnerability could be healthy | At most 59 (critical) or 79 (high) | outdated versions |
| Finished micro-libraries were critical | Recognised as finished | `once`, `inherits`, `es-errors` |
| Every package with many releases was excused for its silence, however many issues were waiting | The floors shrink with the number of open issues and pull requests | `enzyme`, `karma`, `react-scripts` |
| A package that was replaced looked as lively as the repository it once came from | At most 49 | `babel-core`, `react-addons-test-utils`, `PyPDF2` |
| One unanswered pull request made a package unresponsive | Fewer than 10 issues and pull requests are not judged | small libraries |
| One recent commit counted as full maintainer activity when the year before was empty | Weighted by the number of commits | quiet repositories |
| A repository that no longer exists was no warning sign | At most 49 when there was no release for two years | deleted repositories |
| Registry data alone could give any label | `insufficient_data` | `nose` was stable |
