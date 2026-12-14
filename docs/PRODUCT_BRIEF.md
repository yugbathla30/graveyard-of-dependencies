# GRAVEYARD OF DEPENDENCIES
## Product Vision, Ideation & Engineering Blueprint

**Tagline:** Your dependencies have a lifecycle. Know when it's ending.

**Product category:** Developer tooling / software supply-chain intelligence  
**Primary audience:** Software developers, engineering teams, open-source maintainers, DevOps and security engineers  
**Initial ecosystems:** npm and PyPI  
**Suggested implementation window:** 2–4 weeks for a credible MVP, followed by iterative expansion

---

# 1. Executive Summary

Graveyard of Dependencies is a developer intelligence platform that assesses the maintenance health and long-term risk of software dependencies.

A developer can submit a public GitHub repository or upload a dependency manifest. The platform identifies dependencies, resolves their upstream package and repository metadata, analyses maintenance and security signals, calculates an explainable health score, and highlights packages that may be becoming maintenance liabilities.

The product should do more than report when a package was last updated. It should distinguish between:

- A mature, stable package that rarely needs changes.
- A package whose maintenance activity is gradually deteriorating.
- A package with insufficient evidence to assess confidently.
- A package that is explicitly deprecated or archived.
- A package with known security vulnerabilities.
- A package that may have suitable, better-maintained alternatives.

**Core promise:** Find dependencies that are quietly becoming technical debt before they break your application—and explain what to do about them.

The product should feel like a combination of GitHub Insights, dependency intelligence, software observability and a diagnostic dashboard.

## Product positioning

> Your dependencies have a lifecycle. Know when it's ending.

The distinctive value is evidence-backed maintenance intelligence, not a simplistic “last updated” checker.

---

# 2. Problem Statement

Modern applications rely on large dependency trees. Developers often select libraries based on popularity, convenience or historical familiarity, but may not notice when those libraries become poorly maintained.

Potential warning signs include:

- Releases becoming less frequent.
- Previously active maintainers going inactive.
- Contributor participation shrinking.
- Pull requests remaining unreviewed.
- Issues accumulating without responses.
- A repository being archived.
- A package being deprecated.
- Known vulnerabilities remaining unresolved.
- A critical transitive dependency becoming a single point of failure.

Most developers do not have time to investigate these signals manually across every dependency.

Graveyard centralizes this information and turns it into actionable, explainable assessments.

## Important product principle

**Inactivity is not automatically abandonment.**

A stable package may not need frequent releases. A project with few commits can still be healthy. The product must consider historical cadence, ecosystem norms, project maturity, explicit deprecation signals and data confidence.

---

# 3. Target Users and Use Cases

## Target users

1. **Individual developers:** Assess the health of dependencies in personal or professional projects.
2. **Engineering teams:** Evaluate third-party libraries before adopting them.
3. **Startups:** Identify maintenance liabilities accumulated across their codebases.
4. **Open-source maintainers:** Understand the health of their own projects and dependencies.
5. **DevOps and security engineers:** Monitor software supply-chain risks.
6. **Technical leads:** Prioritize dependency upgrades and replacement work.

## Core user journey

1. A developer submits a public GitHub repository URL or uploads a supported dependency manifest.
2. Graveyard discovers supported dependency manifests.
3. It parses direct dependencies and records version constraints.
4. It resolves package registry metadata and upstream repositories.
5. It collects maintenance, release, contributor and security signals.
6. It calculates an explainable Dependency Vitality Index (DVI).
7. It identifies maintenance deterioration and security concerns.
8. It displays the project’s overall health and individual dependency reports.
9. It suggests potential alternatives where credible candidates exist.
10. The user can enable recurring monitoring and receive alerts.

## Supported inputs for the initial release

- Public GitHub repository URL.
- `package.json`.
- `requirements.txt`.
- `pyproject.toml`.

Initial ecosystem support:

- npm.
- PyPI.

Later ecosystem candidates:

- Maven.
- Cargo.
- Go modules.
- NuGet.
- RubyGems.

---

# 4. Product Modules and Features

## Module A — Dependency Autopsy

**Priority: Essential MVP**

This is the core scanning and metadata collection engine.

### Inputs

- Public GitHub repository URL.
- `package.json`.
- `requirements.txt`.
- `pyproject.toml`.

### Data to collect for each dependency

| Signal | What to investigate |
|---|---|
| Package identity | Name, ecosystem and installed/version constraint |
| Latest version | Latest available package version |
| Last release | Date of the latest stable release |
| Release history | Dates and frequency of releases |
| Last commit | Most recent upstream source commit |
| Commit frequency | Changes in activity over time |
| Contributors | Contributor count and diversity |
| Maintainer activity | Whether key maintainers remain active |
| Open issues | Current unresolved issue count |
| Issue response | How quickly issues receive meaningful responses, where measurable |
| Pull requests | Open PR count and review activity |
| Release cadence | Whether release intervals are changing |
| Repository status | Archived, disabled or unavailable |
| Deprecation | Registry-level deprecation or maintainer announcement |
| Security | Known vulnerabilities and affected versions |

### Requirements

- Identify direct dependencies.
- Preserve version constraints and ecosystem information.
- Resolve packages to upstream repositories where possible.
- Distinguish package registry metadata from repository metadata.
- Record the source and timestamp of each observation.
- Handle packages without a discoverable upstream repository.
- Handle private, deleted, renamed and unavailable repositories gracefully.
- Do not execute uploaded project code.
- Do not install arbitrary dependencies to inspect them.

### Expected output

A normalized list of dependencies with package identity, version information, upstream metadata, maintenance observations, security findings and data confidence.

---

## Module B — Dependency Vitality Index (DVI)

**Priority: Essential MVP**

Each dependency receives a score from 0 to 100 representing its current maintenance and health signals.

### Initial scoring model

| Component | Initial weight |
|---|---:|
| Release freshness | 20% |
| Commit activity | 15% |
| Contributor diversity | 15% |
| Issue / PR responsiveness | 15% |
| Maintainer activity | 15% |
| Security posture | 15% |
| Repository status | 5% |
| **Total** | **100%** |

These weights are initial hypotheses. They must be configurable, documented and tested rather than presented as scientifically validated.

### Proposed classifications

| Score | Classification |
|---:|---|
| 80–100 | Healthy |
| 60–79 | Stable |
| 40–59 | At Risk |
| 20–39 | Critical |
| 0–19 | Dormant / Severe Concern |

### Scoring requirements

- Account for package ecosystem and release cadence.
- Account for library maturity and expected maintenance frequency.
- Avoid treating stable, mature packages as abandoned solely because they have few recent commits.
- Apply stronger penalties for explicit deprecation or repository archival.
- Handle missing observations without automatically assigning zero.
- Calculate a separate data confidence score.
- Store individual component scores.
- Explain why each score was assigned.
- Make scoring deterministic and unit-testable.
- Record scoring model version so historical scores can be interpreted after the model changes.

### Example report

**Illustrative data only — not a real package assessment.**

Package: `example-library`  
DVI: 28/100  
Classification: Critical

| Metric | Observation |
|---|---|
| Last release | 19 months ago |
| Last commit | 11 months ago |
| Contributors | Declining participation |
| Open issues | 120 |
| Recently active maintainers | 1 |

Possible explanation:

- Release cadence has slowed significantly.
- The repository has little recent activity.
- Maintainer redundancy appears limited.

Every displayed observation must come from a real source or be clearly labelled as demo data.

---

## Module C — Abandonment and Maintenance Deterioration Detector

**Priority: Essential MVP**

The platform should identify patterns that suggest a package is becoming less actively maintained.

### Signals to detect

#### 1. Release drought

- Calculate historical release intervals.
- Compare recent intervals with the package’s historical baseline.
- Detect a sustained increase in time between releases.
- Avoid using one long release gap as definitive proof of abandonment.

#### 2. Maintainer disappearance

- Track activity among known contributors and maintainers where data is available.
- Identify a decline in activity from previously active contributors.
- Identify projects with very limited maintainer redundancy.
- Do not infer a person’s real-world status or intentions.

#### 3. Contributor concentration

- Identify packages whose activity is concentrated among very few contributors.
- Detect whether that concentration is increasing.
- Treat contributor count as a risk signal, not proof of abandonment.

#### 4. Repository abandonment signals

- Repository archived.
- Repository disabled.
- Package deprecated in the registry.
- Explicit maintainer announcement of discontinuation.
- Repository unavailable or deleted, with uncertainty clearly shown.

#### 5. Community decay

- Open issues increasing over time.
- Pull-request backlog increasing.
- Review activity declining.
- Response times worsening.
- Community participation declining.

### Output concepts must remain separate

- **Current dependency health:** How healthy does the package appear now?
- **Maintenance deterioration:** Are maintenance signals worsening?
- **Abandonment evidence:** What explicit or indirect evidence suggests abandonment?
- **Security risk:** Are there known vulnerabilities or security concerns?

Do not describe a heuristic as a statistically validated probability.

A score such as “82% abandonment probability” should not be shown unless a properly trained and calibrated predictive model exists. For the MVP, use labels such as “High maintenance deterioration” with supporting evidence.

### Example warning

> Maintenance deterioration: High  
> Release intervals have increased substantially, contributor participation has declined, and recent issue-response activity is lower than the package’s historical baseline.

---

## Module D — Alternative Hunter

**Priority: MVP with limited scope; expand later**

When a dependency is flagged, help the developer discover potential replacements.

### Candidate discovery signals

- Same ecosystem.
- Package descriptions.
- Keywords and registry metadata.
- Repository topics.
- Similar functionality.
- Adoption signals.
- Release freshness.
- Maintainer activity.
- Security posture.
- API compatibility evidence, where available.

### Initial implementation

1. Retrieve package metadata and descriptions.
2. Extract keywords, topics and ecosystem.
3. Identify candidate packages from registry metadata and curated mappings.
4. Compare descriptions using text similarity or embeddings.
5. Compare health scores.
6. Rank candidates.
7. Explain why each candidate was suggested.

### Alternative result fields

- Package name.
- Ecosystem.
- Latest version.
- DVI and health classification.
- Maintenance status.
- Similarity score or confidence.
- Repository URL.
- Evidence for the match.
- Migration considerations.
- API compatibility status, if known.

### Important safeguards

- Do not recommend packages based on name similarity alone.
- Do not invent replacement relationships.
- Do not claim API compatibility without evidence.
- Label candidates as potential alternatives, not guaranteed drop-in replacements.
- Prefer no recommendation over a misleading recommendation.

A curated set of known replacement relationships can improve the initial version.

---

## Module E — Dependency Graph and Blast-Radius Analysis

**Priority: Advanced feature**

Create an interactive graph where:

- Nodes represent packages.
- Edges represent dependency relationships.
- Node appearance reflects maintenance health.
- Selecting a node opens package details.
- Users can filter by risk classification.
- Direct and transitive dependencies can be distinguished.

### Graph capabilities

- Visualize package relationships.
- Find critical dependencies.
- Identify shared dependencies.
- Show downstream packages affected by an upstream dependency.
- Filter by ecosystem and risk.
- Navigate from a project to individual package reports.

### Blast Radius

Introduce a metric called **Blast Radius**.

It estimates how many packages within the scanned project depend directly or indirectly on a given dependency.

This helps identify packages that are especially important to investigate.

### Graph integrity

- Only show relationships supported by resolved dependency data.
- Clearly distinguish direct from transitive dependencies.
- Do not imply a complete graph when only direct dependencies are known.
- Avoid loading extremely large graphs without pagination, filtering or graph-depth limits.

Suggested frontend library: React Flow.

Suggested backend processing library: NetworkX.

---

## Module F — Continuous Monitoring

**Priority: Advanced feature**

Allow users to register projects for recurring scans.

### Capabilities

- Scheduled metadata refreshes.
- Historical health snapshots.
- Maintenance deterioration alerts.
- Security vulnerability alerts.
- Repository archival alerts.
- Deprecation alerts.
- Changes in package health classification.
- Changes in alternative recommendations.

### Example notification

> Your dependency `example-library` moved from Stable to At Risk. Its release cadence has deteriorated and recent maintainer activity has declined.

### Historical data

Store observations over time instead of overwriting previous values.

Historical snapshots are essential for:

- Trend detection.
- Health timelines.
- Release cadence comparisons.
- Maintenance deterioration.
- Alert generation.
- Future analytics.

---

# 5. Additional Differentiating Features

These features can make the product more distinctive after the core MVP works.

## A. Public Graveyard Leaderboard

Create a searchable public directory of packages with concerning maintenance signals.

Potential filters:

- Ecosystem.
- Health classification.
- Maintenance deterioration.
- Last release age.
- Repository archival.
- Security findings.

Each listing must show evidence, source and observation timestamp.

Do not publicly label a package “abandoned” based only on weak heuristics. Use carefully qualified classifications.

Potential value:

- Creates a public-facing discovery surface.
- Makes the platform useful even before users create accounts.
- Can attract developers searching for package health information.
- Provides a reason to share results.

## B. GitHub Action Integration

Build a GitHub Action that can run on pull requests and report newly introduced dependencies with concerning maintenance signals.

Example PR comment:

> Warning: This PR introduces two dependencies with critical maintenance risks.

Potential checks:

- Newly introduced package.
- DVI below a configured threshold.
- Explicit package deprecation.
- Known security vulnerability.
- Significant maintenance deterioration.

Allow repository owners to configure thresholds and ignore known exceptions.

This is a particularly valuable developer-tooling extension.

## C. Historical Package Health Timeline

Collect package snapshots from launch onward.

Show how a package’s health changes over time.

Potential views:

- DVI timeline.
- Release frequency timeline.
- Contributor activity timeline.
- Open issue and PR trends.
- Security finding timeline.
- Classification changes.

The historical dataset could become a meaningful differentiator.

## D. Project-Level Risk Report

Generate a downloadable report summarizing:

- Overall project health.
- Total dependencies.
- Healthy, at-risk and critical dependencies.
- Highest blast-radius dependencies.
- Security findings.
- Recommended investigation priorities.
- Data coverage and confidence.

The report should distinguish measured facts from heuristic conclusions.

---

# 6. Technical Architecture

The application should be a modular monolith initially, with background workers. Do not introduce microservices without a demonstrated need.

## Recommended stack

| Layer | Technology | Responsibility |
|---|---|---|
| Frontend | React + TypeScript | User interface |
| Build tooling | Vite | Frontend development |
| Styling | Tailwind CSS | UI styling |
| Backend | Python + FastAPI | API and business logic |
| Validation | Pydantic | Request and data validation |
| ORM | SQLAlchemy 2 | Database access |
| Migrations | Alembic | Schema evolution |
| Database | PostgreSQL | Persistent application data |
| Queue / cache | Redis | Job queue and caching |
| Background jobs | Celery | Scans and scheduled refreshes |
| Graph processing | NetworkX | Dependency relationships |
| Graph UI | React Flow | Interactive dependency graph |
| Charts | Recharts | Analytics and timelines |
| Packaging | Docker / Docker Compose | Reproducible environment |
| CI/CD | GitHub Actions | Automated tests and checks |

## High-level architecture

```text
                       USER
                         |
                         v
                React + TypeScript
                         |
                         v
                   FastAPI API
                         |
              +----------+----------+
              |                     |
              v                     v
         PostgreSQL              Redis
              ^                     |
              |                     v
              |                Celery Workers
              |                     |
              |          +----------+----------+
              |          |          |          |
              |          v          v          v
              |       GitHub      npm/PyPI    OSV/devs
              |        API        Registry     API
              |          |          |          |
              |          +----------+----------+
              |                     |
              +---------------------+
```

## External data sources

| Source | Intended use |
|---|---|
| GitHub REST API | Repository metadata, commits, releases, contributors, issues and PRs |
| npm Registry | Package metadata, versions, deprecation and release information |
| PyPI JSON API | Python package metadata and release information |
| deps.dev API | Package ecosystem and dependency information |
| OSV.dev API | Known security vulnerabilities |

Use the official documentation for each source when implementing integrations. Verify endpoint availability, authentication requirements, rate limits and field semantics rather than assuming all metadata is available.

## API and data-ingestion considerations

- Use authenticated GitHub API requests where appropriate.
- Handle rate limits and retry responses.
- Implement exponential backoff.
- Cache external responses.
- Avoid fetching all history on every dashboard request.
- Use incremental refreshes.
- Track source timestamps.
- Track data freshness.
- Deduplicate shared package records.
- Handle unavailable providers without crashing the entire scan.

---

# 7. Database Design

Use PostgreSQL with normalized entities and historical observations.

Suggested tables:

| Table | Purpose |
|---|---|
| `users` | User accounts |
| `projects` | Registered projects |
| `packages` | Globally unique package identities |
| `project_dependencies` | Relationship between projects and packages |
| `repositories` | Upstream repository information |
| `repository_metrics` | Repository-level observations |
| `package_metrics` | Package-level observations |
| `health_snapshots` | Historical DVI and scoring details |
| `vulnerabilities` | OSV findings |
| `alternatives` | Candidate replacement packages |
| `scan_jobs` | Background scan state |
| `notifications` | User alerts |
| `monitoring_subscriptions` | Recurring monitoring configuration |

## Data modelling principles

1. A package should be globally reusable, not duplicated for every user or project.
2. A project should link to packages through `project_dependencies`.
3. Store installed version constraints separately from the package's latest available version.
4. Store observations with timestamps.
5. Store the source of observations.
6. Preserve historical scores and scoring-model versions.
7. Add unique constraints for package ecosystem and normalized package identity.
8. Add indexes for frequently queried package, project, scan and timestamp fields.
9. Design for concurrent scans of projects that share dependencies.

## Reuse and deduplication

If 100 users scan projects that use the same package, the platform should not perform 100 identical upstream fetches.

Use a shared package record and reusable cached metadata.

Consider:

- Cache freshness windows.
- Per-provider refresh policies.
- Locking or deduplication of concurrent refresh jobs.
- Idempotent worker tasks.
- Stale-data indicators.

---

# 8. Backend API Design

Use a versioned REST API under `/api/v1`.

| Method | Endpoint | Purpose |
|---|---|---|
| POST | `/api/v1/projects/scan` | Submit repository or manifest for analysis |
| GET | `/api/v1/projects` | List user's projects |
| GET | `/api/v1/projects/{id}` | Project details |
| GET | `/api/v1/projects/{id}/health` | Overall project health |
| GET | `/api/v1/projects/{id}/dependencies` | Project dependency inventory |
| GET | `/api/v1/projects/{id}/graph` | Dependency graph |
| GET | `/api/v1/scans/{id}` | Scan job status |
| GET | `/api/v1/packages/{id}` | Package details |
| GET | `/api/v1/packages/{id}/history` | Historical metrics and health |
| GET | `/api/v1/packages/{id}/alternatives` | Candidate alternatives |
| POST | `/api/v1/projects/{id}/monitor` | Enable monitoring |
| DELETE | `/api/v1/projects/{id}/monitor` | Disable monitoring |

## Asynchronous scan workflow

1. Client submits a repository or manifest.
2. API validates the input.
3. API creates a scan job.
4. API queues the job.
5. API returns a scan ID.
6. Worker discovers manifests and parses dependencies.
7. Worker resolves package metadata.
8. Worker reuses fresh cached data where possible.
9. Worker fetches missing or stale observations.
10. Worker calculates health scores.
11. Worker stores results and historical observations.
12. Worker marks the job completed or failed.
13. Frontend polls job status and displays results.

Use clear job states, such as:

- `queued`
- `running`
- `completed`
- `partially_completed`
- `failed`

A partial result should be possible when one external provider fails but other data sources succeed.

---

# 9. Frontend Product and Design Direction

## Visual identity

The product should look like a serious developer observability and diagnostics tool.

Design direction:

- Dark-first interface.
- Charcoal and near-black backgrounds.
- Subtle borders.
- Restrained red, amber and green status indicators.
- Monospaced typography for package names and technical metadata.
- Clear charts and data tables.
- Minimal gradients.
- Responsive layout.
- Avoid excessive glassmorphism and generic SaaS templates.

The design can borrow the clarity of developer infrastructure dashboards without copying another product's interface.

## Suggested navigation

1. Overview
2. My Projects
3. Dependency Explorer
4. Package Intelligence
5. Alternative Hunter
6. Monitoring
7. Settings

## A. Overview dashboard

Display:

- Total dependencies analysed.
- Healthy dependencies.
- At-risk dependencies.
- Critical dependencies.
- Average project DVI.
- Recent scans.
- Maintenance alerts.
- Risk distribution.
- Historical project health trend.

Do not use hardcoded numbers in real application flows.

## B. Project details

Display:

- Project name and repository.
- Overall health score.
- Dependency count.
- Risk distribution.
- Dependency inventory.
- Dependency graph.
- Scan history.
- Latest scan timestamp.
- Data coverage and confidence.

Dependency table columns:

- Package.
- Ecosystem.
- Installed version.
- Latest version.
- DVI.
- Risk status.
- Last release.
- Last commit.
- Data confidence.

Include search, sorting, filtering and pagination.

## C. Package details

Display:

- Health score.
- Risk classification.
- Latest version and release.
- Last commit.
- Contributor activity.
- Release history.
- Open issue and PR trends.
- Security vulnerabilities.
- Scoring breakdown.
- Maintenance deterioration indicators.
- Alternative candidates.
- Observation timestamps and source links.

## D. Dependency graph

Display:

- Interactive package nodes.
- Health-based node states.
- Relationship edges.
- Direct/transitive labels.
- Click-through package details.
- Risk filters.
- Blast-radius information.

## E. Scan experience

A user should understand what is happening during a scan.

Show progress stages such as:

1. Validating repository.
2. Discovering manifests.
3. Parsing dependencies.
4. Resolving package metadata.
5. Collecting maintenance signals.
6. Checking vulnerabilities.
7. Calculating health.
8. Generating report.

Progress must reflect actual backend job state. Do not fake percentage completion.

---

# 10. Security and Reliability Requirements

This is a developer tooling project that processes user-supplied repository URLs and files. Treat input handling seriously.

## Security

- Never execute uploaded project code.
- Never install arbitrary dependencies.
- Validate file types and file sizes.
- Validate external URLs.
- Protect against server-side request forgery (SSRF).
- Restrict GitHub repository access to supported public-repository workflows unless authenticated private-repository access is explicitly implemented.
- Protect GitHub tokens and secrets.
- Never expose credentials in logs.
- Use secure authentication and authorization.
- Rate-limit user-facing scan endpoints.
- Validate all API inputs.
- Use safe file parsing.
- Apply timeouts to external API calls.

## Reliability

- External API failures must not crash the entire scan.
- Use bounded retries and exponential backoff.
- Handle rate-limit responses.
- Make background jobs idempotent.
- Track partial failures.
- Track provider health and data freshness.
- Avoid duplicate concurrent refreshes for the same package.
- Use structured logging.
- Include health checks for application dependencies.

---

# 11. Development Roadmap

A credible MVP can be developed in approximately 2–4 weeks of focused work. The exact duration depends on experience, scope and external API friction.

## Week 1 — Core scanning engine

Tasks:

- Set up FastAPI.
- Set up PostgreSQL and SQLAlchemy.
- Configure Alembic migrations.
- Set up Redis and Celery.
- Integrate GitHub API.
- Integrate npm Registry API.
- Integrate PyPI JSON API.
- Parse `package.json`.
- Parse `requirements.txt`.
- Parse `pyproject.toml`.
- Resolve package metadata.
- Store package observations.

**Deliverable:** Submit a repository or manifest and receive a list of dependencies with real metadata.

## Week 2 — Intelligence engine

Tasks:

- Implement DVI scoring.
- Implement scoring explanations.
- Add data confidence.
- Detect release droughts.
- Analyse contributor activity.
- Detect repository archival and package deprecation.
- Integrate OSV vulnerability checks.
- Store health snapshots.
- Write unit tests for scoring and detection.

**Deliverable:** Every dependency receives a health assessment with evidence-backed explanations.

## Week 3 — Frontend and visualizations

Tasks:

- Build the React application.
- Build dashboard.
- Build project details page.
- Build dependency inventory.
- Build package detail pages.
- Add scan progress UI.
- Add health charts and history.
- Add interactive dependency graph.

**Deliverable:** A polished interface displaying real scan results.

## Week 4 — Advanced features and polish

Tasks:

- Add initial alternative discovery.
- Add scheduled monitoring.
- Add historical snapshots.
- Add notification logic.
- Improve caching and API efficiency.
- Add Docker deployment.
- Add CI workflow.
- Add integration tests.
- Write documentation.
- Record a product demo.

**Deliverable:** A deployable portfolio-quality product.

---

# 12. MVP Scope and Prioritization

Do not attempt every feature simultaneously.

## Phase 1 — Must have

- Public GitHub repository scanning.
- `package.json` parsing.
- `requirements.txt` parsing.
- `pyproject.toml` parsing.
- npm and PyPI metadata resolution.
- GitHub repository metadata.
- PostgreSQL persistence.
- Asynchronous scan jobs.

## Phase 2 — Core differentiator

- DVI scoring.
- Explainable scoring breakdown.
- Data confidence.
- Release drought detection.
- Contributor activity analysis.
- Repository archival detection.
- Package deprecation detection.
- OSV vulnerability checks.

## Phase 3 — Usable product

- React dashboard.
- Project health report.
- Dependency table.
- Package detail pages.
- Scan progress.
- Historical observations.
- Basic dependency graph.

## Phase 4 — Differentiation

- Alternative discovery.
- Scheduled monitoring.
- Notifications.
- Blast-radius analysis.
- Public Graveyard leaderboard.
- GitHub Action integration.

**Scope rule:** The application should remain usable after every phase. Prefer a complete, tested core workflow over several unfinished advanced features.

---

# 13. Testing Strategy

## Unit tests

Test:

- Manifest parsers.
- Package-name normalization.
- Version constraint parsing.
- DVI calculation.
- Missing-data handling.
- Confidence calculation.
- Release cadence detection.
- Maintenance deterioration rules.
- Alternative ranking.

## Integration tests

Test:

- GitHub provider client.
- npm provider client.
- PyPI provider client.
- OSV provider client.
- Database persistence.
- Redis/Celery job flow.
- Scan status transitions.
- API endpoints.

Use fixtures and mocked external responses for deterministic automated tests. Clearly distinguish test fixtures from production data.

## End-to-end acceptance criteria

The MVP is complete only when:

1. A user can submit a public GitHub repository.
2. The backend discovers supported dependency manifests.
3. Dependencies are parsed and resolved.
4. Package metadata is fetched from real sources.
5. Health scores are calculated from real observations.
6. Each score has a human-readable explanation.
7. Missing data is handled correctly.
8. Results are persisted in PostgreSQL.
9. Background jobs work asynchronously.
10. The frontend displays real scan results.
11. Failed external API calls do not crash the entire scan.
12. The application starts using Docker Compose.

---

# 14. Portfolio and Hiring Value

This project should demonstrate actual engineering depth.

| Engineering area | What the project demonstrates |
|---|---|
| Backend development | FastAPI, REST APIs, service architecture |
| Databases | PostgreSQL, normalized schema, indexing, historical data |
| Distributed processing | Redis, Celery, asynchronous jobs |
| API integration | GitHub, npm, PyPI, OSV and deps.dev |
| Performance | Caching, incremental ingestion, deduplication |
| Algorithms | Scoring, trend detection, graph traversal |
| Graphs | Dependency relationships and blast-radius analysis |
| Security | SSRF prevention, token protection, safe parsing |
| Frontend | React, TypeScript, interactive dashboards |
| DevOps | Docker, CI/CD, deployment and observability |
| Testing | Unit, integration and end-to-end testing |

## Strong interview discussion points

1. How did you avoid making repeated GitHub API requests?
2. How did you handle rate limits?
3. How did you design shared package metadata across projects?
4. How did you avoid race conditions when multiple scans requested the same package?
5. How did you design an explainable health score?
6. How did you distinguish a stable package from an abandoned one?
7. How did you handle missing and conflicting external data?
8. How did you calculate transitive dependency blast radius?
9. How did you handle partial failures in background jobs?
10. How would you scale the system to millions of package observations?

These are meaningful engineering discussions, not simply questions about which framework was used.

---

# 15. Suggested Repository Structure

```text
graveyard/
│
├── backend/
│   ├── app/
│   │   ├── api/
│   │   │   └── v1/
│   │   ├── core/
│   │   ├── db/
│   │   ├── models/
│   │   ├── schemas/
│   │   ├── services/
│   │   │   ├── parsers/
│   │   │   ├── providers/
│   │   │   ├── scoring/
│   │   │   ├── detection/
│   │   │   ├── alternatives/
│   │   │   └── graph/
│   │   ├── workers/
│   │   └── main.py
│   ├── migrations/
│   ├── tests/
│   ├── Dockerfile
│   └── requirements.txt
│
├── frontend/
│   ├── src/
│   │   ├── components/
│   │   ├── pages/
│   │   ├── features/
│   │   ├── hooks/
│   │   ├── services/
│   │   ├── types/
│   │   └── App.tsx
│   ├── public/
│   ├── Dockerfile
│   └── package.json
│
├── docs/
│   ├── ARCHITECTURE.md
│   ├── API.md
│   ├── SCORING.md
│   └── DATA_SOURCES.md
│
├── docker-compose.yml
├── .env.example
├── .gitignore
├── README.md
└── .github/
    └── workflows/
        └── ci.yml
```

This is a suggested structure, not a requirement to create every directory before it is needed. Keep modules cohesive and avoid unnecessary abstractions.

---

# 16. Product Strategy: What to Build First

The recommended execution order is:

1. **Build the scanner.** It must reliably parse manifests and resolve package metadata.
2. **Build the intelligence engine.** Implement explainable scores and evidence-backed maintenance signals.
3. **Build the dashboard.** Make real results understandable and easy to explore.
4. **Add history.** Persist observations and make trends visible.
5. **Add the graph.** Show dependency relationships and blast radius.
6. **Add alternatives.** Help developers act on the findings.
7. **Add monitoring.** Turn one-time analysis into an ongoing product.
8. **Add GitHub Action integration.** Bring dependency intelligence into the developer workflow.
9. **Publish the leaderboard.** Create a public discovery surface.

## Three non-negotiable product principles

### 1. Evidence over dramatic labels

Do not call a package abandoned without strong evidence. Show the signals, source and timestamp behind every claim.

### 2. Confidence over false precision

A score based on incomplete metadata should say so. Missing data is not proof of poor health.

### 3. Engineering depth over feature count

A robust scanner, good data model, efficient caching, reliable background jobs and explainable scoring are more valuable than a large dashboard full of shallow features.

**The goal is two things at once: a useful developer product and a technically substantial portfolio project.**
