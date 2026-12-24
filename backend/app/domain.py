"""Shared, framework-free domain types.

Every module (parsers, providers, scoring, detection, graph, alternatives,
persistence, API) exchanges these types. Do not add framework imports here.
All datetimes are timezone-aware UTC.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

ECOSYSTEMS = ("npm", "pypi")
DEP_TYPES = ("prod", "dev", "optional", "peer")
SEVERITIES = ("critical", "high", "moderate", "low", "unknown")
CLASSIFICATIONS = ("healthy", "stable", "at_risk", "critical", "dormant", "insufficient_data")
DETERIORATION_LEVELS = ("none", "low", "moderate", "high", "unknown")
REPO_STATUSES = ("active", "archived", "disabled", "not_found")
MODEL_VERSION = "dvi-1.1"


class ManifestError(ValueError):
    """A manifest could not be parsed at all (bad JSON/TOML, wrong shape, unknown file)."""


class InvalidRepoURL(ValueError):
    """User-supplied repository URL rejected (unsupported host, malformed, SSRF risk)."""


# ---------------------------------------------------------------- parsing
@dataclass(frozen=True)
class ParsedDependency:
    name: str                      # as written in the manifest (alias resolved for npm "npm:" specs)
    normalized: str                # normalize_name(ecosystem, name)
    ecosystem: str                 # "npm" | "pypi"
    constraint: str                # raw constraint, "" when none given
    dep_type: str                  # one of DEP_TYPES
    source_file: str               # path of the manifest, e.g. "packages/web/package.json"
    marker: Optional[str] = None   # PEP 508 environment marker text, pypi only
    skipped_reason: Optional[str] = None  # "git" | "url" | "path" | "workspace" | "editable" | "invalid"


@dataclass
class ParseResult:
    dependencies: List[ParsedDependency] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    project: Optional[str] = None  # normalized name of the package this manifest describes
    project_version: Optional[str] = None


# ---------------------------------------------------------------- signals
@dataclass
class Vulnerability:
    id: str                         # OSV id, e.g. "GHSA-xxxx" / "PYSEC-..."
    summary: str = ""
    severity: str = "unknown"       # one of SEVERITIES
    aliases: List[str] = field(default_factory=list)
    fixed_in: Optional[str] = None  # first fixed version for this package, None = no fix known
    url: Optional[str] = None


@dataclass
class SourceRef:
    source: str                     # "npm" | "pypi" | "github" | "osv"
    url: str
    fetched_at: datetime


@dataclass
class PackageSignals:
    """Everything we observed about one package. None = not observed (missing), never 'zero'."""
    ecosystem: str
    name: str
    now: datetime                                   # evaluation time, injected for determinism
    latest_version: Optional[str] = None
    release_dates: List[datetime] = field(default_factory=list)  # stable, non-yanked releases
    first_release: Optional[datetime] = None
    deprecated: bool = False
    deprecation_message: Optional[str] = None
    description: str = ""
    keywords: List[str] = field(default_factory=list)
    license: Optional[str] = None
    repo_url: Optional[str] = None                  # canonical https://github.com/o/r or None
    repo_name: Optional[str] = None                 # owner/name on GitHub today (repositories get renamed)
    repo_status: Optional[str] = None               # REPO_STATUSES or None (unknown)
    stars: Optional[int] = None
    last_commit: Optional[datetime] = None
    commits_last_365d: Optional[int] = None
    commits_prev_365d: Optional[int] = None         # 365..730 days ago
    commit_authors_recent: Optional[Dict[str, int]] = None  # author -> commits in last 365d
    commit_authors_prior: Optional[Dict[str, int]] = None   # author -> commits 365..730d ago
    # The author maps hold people only. Automated commits are counted here, within the same sample.
    bot_commits_recent: Optional[int] = None
    bot_commits_prior: Optional[int] = None
    last_human_commit: Optional[datetime] = None    # None = not known (last_commit may be a bot's)
    recent_authors_sampled: bool = False            # commit_authors_recent covers only the newest commits
    contributors_count: Optional[int] = None
    open_issues: Optional[int] = None
    open_prs: Optional[int] = None
    open_items: Optional[int] = None                # issues and pull requests together, when not known separately
    closed_issues_last_365d: Optional[int] = None
    merged_prs_last_365d: Optional[int] = None
    median_issue_response_days: Optional[float] = None
    estimated: List[str] = field(default_factory=list)  # count fields above that are estimates, not exact
    vulnerabilities: List[Vulnerability] = field(default_factory=list)  # affecting the resolved version
    vulns_checked: bool = False
    sources: Dict[str, SourceRef] = field(default_factory=dict)  # "registry" | "repository" | "vulnerabilities"


# ---------------------------------------------------------------- scoring output
@dataclass
class ComponentScore:
    key: str
    weight: float                    # normalised weight (weights sum to 1.0)
    score: Optional[float]           # 0..100, None = missing data
    explanation: str
    evidence: List[str] = field(default_factory=list)


@dataclass
class Finding:
    code: str
    severity: int                    # 1..3
    message: str


@dataclass
class DeteriorationResult:
    level: str                       # DETERIORATION_LEVELS
    findings: List[Finding] = field(default_factory=list)
    abandonment_evidence: List[Finding] = field(default_factory=list)


@dataclass
class HealthResult:
    dvi: int                         # 0..100
    classification: str              # CLASSIFICATIONS
    confidence: int                  # 0..100
    confidence_label: str            # "high" | "medium" | "low"
    components: List[ComponentScore]
    caps: List[str]                  # human-readable caps applied (deprecated / archived)
    deterioration: DeteriorationResult
    model_version: str = MODEL_VERSION


# ---------------------------------------------------------------- alternatives
@dataclass
class CandidateInfo:
    name: str
    ecosystem: str
    description: str = ""
    keywords: List[str] = field(default_factory=list)
    dvi: Optional[int] = None
    deprecated: bool = False
    curated: bool = False
    curated_note: Optional[str] = None
    confidence: Optional[int] = None   # DVI confidence 0..100; None = not known


@dataclass
class RankedAlternative:
    name: str
    ecosystem: str
    similarity: float                # 0..1 cosine over description+keywords
    rank_score: float
    dvi: Optional[int]
    curated: bool
    evidence: List[str]
    migration_note: Optional[str] = None


# ---------------------------------------------------------------- alerts
@dataclass
class SnapshotSummary:
    classification: str
    dvi: int
    deprecated: bool
    archived: bool
    vuln_ids: List[str]
    deterioration_level: str


@dataclass
class Alert:
    kind: str     # "classification_drop" | "deprecated" | "archived" | "new_vulnerability" | "deterioration"
    package: str  # "<ecosystem>:<normalized>"
    message: str


# ---------------------------------------------------------------- (de)serialisation helpers
def _dt(v: Optional[datetime]) -> Optional[str]:
    return v.astimezone(timezone.utc).isoformat() if v else None


def _pdt(v: Optional[str]) -> Optional[datetime]:
    if not v:
        return None
    d = datetime.fromisoformat(v.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


_DATE_FIELDS = ("now", "first_release", "last_commit", "last_human_commit")


def signals_to_dict(s: PackageSignals) -> Dict[str, Any]:
    d = asdict(s)
    for k in _DATE_FIELDS:
        d[k] = _dt(getattr(s, k))
    d["release_dates"] = [_dt(x) for x in s.release_dates]
    d["sources"] = {k: {"source": v.source, "url": v.url, "fetched_at": _dt(v.fetched_at)} for k, v in s.sources.items()}
    return d


def signals_from_dict(d: Dict[str, Any]) -> PackageSignals:
    known = {f.name for f in fields(PackageSignals)}
    d = {k: v for k, v in d.items() if k in known}  # tolerate rows written by another version
    for k in _DATE_FIELDS:
        d[k] = _pdt(d.get(k))
    d["release_dates"] = [_pdt(x) for x in d.get("release_dates") or []]
    d["vulnerabilities"] = [Vulnerability(**v) for v in d.get("vulnerabilities") or []]
    d["sources"] = {k: SourceRef(v["source"], v["url"], _pdt(v["fetched_at"])) for k, v in (d.get("sources") or {}).items()}
    return PackageSignals(**d)


def health_to_dict(h: HealthResult) -> Dict[str, Any]:
    return asdict(h)
