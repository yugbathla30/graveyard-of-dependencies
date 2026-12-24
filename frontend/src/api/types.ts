// Types for /api/v1 as specified in docs/API.md and backend/app/domain.py.
// Timestamps are ISO-8601 UTC strings. null = not observed.

export type Ecosystem = 'npm' | 'pypi';
export type Classification = 'healthy' | 'stable' | 'at_risk' | 'critical' | 'dormant' | 'insufficient_data';
export type DeteriorationLevel = 'none' | 'low' | 'moderate' | 'high' | 'unknown';
export type ScanStatus = 'queued' | 'running' | 'completed' | 'partially_completed' | 'failed';
export type Severity = 'critical' | 'high' | 'moderate' | 'low' | 'unknown';

export type Counts = Record<Classification, number>;

export interface ManifestOut {
  path: string;
  ecosystem: Ecosystem;
  dependencies: number;
  error: string | null;
  /** Lock file that supplied versions for this manifest, when there was one. */
  lock?: string;
}

export interface ScanOut {
  id: number;
  project_id: number;
  status: ScanStatus;
  stage: string | null;
  stages: string[];
  progress: { done: number; total: number } | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  error: string | null;
  warnings: string[];
  manifests: ManifestOut[];
}

export interface ScanAccepted {
  scan_id: number;
  project_id: number;
  status: ScanStatus;
}

export interface ProjectOut {
  id: number;
  name: string;
  source_type: 'github' | 'upload';
  source_ref: string;
  created_at: string;
  monitor_enabled: boolean;
  monitor_interval_hours: number;
  next_monitor_at: string | null;
  last_scan: ScanOut | null;
  summary: { overall_dvi: number | null; total: number; counts: Counts };
}
export interface ProjectDetail extends ProjectOut {
  scans: ScanOut[];
}

export interface DependencyRow {
  package_id: number | null;
  name: string;
  ecosystem: Ecosystem;
  constraint: string;
  resolved_version: string | null;
  latest_version: string | null;
  outdated: boolean | null;
  dvi: number | null;
  classification: Classification | null;
  confidence: number | null;
  deterioration_level: DeteriorationLevel | null;
  last_release: string | null;
  last_commit: string | null;
  vuln_count: number;
  deprecated: boolean;
  archived: boolean;
  direct: boolean;
  depth: number;
  blast_radius: number;
  dep_type: string;
  source_files: string[];
  skipped_reason: string | null;
  /** true: from a lock file. false: newest version the constraint allows. null: scan made before this was recorded. */
  locked?: boolean | null;
}

export interface Paged<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

export interface ProjectHealth {
  project_id: number;
  scan_id: number;
  overall_dvi: number | null;
  classification: Classification | null;
  counts: Counts;
  total: number;
  direct: number;
  transitive: number;
  vulnerable: number;
  deprecated: number;
  archived: number;
  confidence_avg: number | null;
  coverage: Record<string, number | boolean | null>;
  top_risks: DependencyRow[];
  history: { scan_id: number; finished_at: string | null; overall_dvi: number | null; model_version?: string }[];
}

export interface GraphNode {
  id: string;
  label: string;
  ecosystem: Ecosystem;
  classification: Classification | null;
  dvi: number | null;
  direct: boolean;
  depth: number;
  blast_radius: number;
  /** Not in the contract; used when the backend supplies it. */
  package_id?: number | null;
  resolved_version?: string | null;
}
export interface GraphEdge {
  source: string;
  target: string;
}
export interface ProjectGraph {
  nodes: GraphNode[];
  edges: GraphEdge[];
  truncated: boolean;
  depth_limit: number;
}

export interface ComponentScore {
  key: string;
  weight: number;
  score: number | null;
  explanation: string;
  evidence: string[];
}
export interface Finding {
  code: string;
  severity: number;
  message: string;
}
export interface HealthResult {
  dvi: number;
  classification: Classification;
  confidence: number;
  confidence_label: 'high' | 'medium' | 'low';
  components: ComponentScore[];
  caps: string[];
  deterioration: { level: DeteriorationLevel; findings: Finding[]; abandonment_evidence: Finding[] };
  model_version: string;
}

export interface Vulnerability {
  id: string;
  summary: string;
  severity: Severity;
  aliases: string[];
  fixed_in: string | null;
  url: string | null;
}

export interface SourceRef {
  source: string;
  url: string;
  fetched_at: string | null;
}

export interface Signals {
  latest_version?: string | null;
  release_dates?: string[];
  first_release?: string | null;
  deprecated?: boolean;
  deprecation_message?: string | null;
  license?: string | null;
  repo_status?: string | null;
  stars?: number | null;
  last_commit?: string | null;
  last_human_commit?: string | null;
  commits_last_365d?: number | null;
  commits_prev_365d?: number | null;
  contributors_count?: number | null;
  open_issues?: number | null;
  open_prs?: number | null;
  /** Open issues and pull requests together, when GitHub gave only the sum (without a token). */
  open_items?: number | null;
  vulns_checked?: boolean;
  sources?: Record<string, SourceRef>;
}

export interface PackageDetail {
  id: number;
  ecosystem: Ecosystem;
  name: string;
  description: string | null;
  latest_version: string | null;
  /** Version the health and vulnerabilities on this response describe. */
  assessed_version?: string | null;
  repo_url: string | null;
  registry_url: string | null;
  license: string | null;
  health: HealthResult | null;
  signals: Signals;
  vulnerabilities: Vulnerability[];
  fetched_at: string | null;
  used_by: { project_id: number; name: string; resolved_version?: string | null; dvi?: number | null }[];
}

export interface PackageRow {
  id: number;
  name: string;
  ecosystem: Ecosystem;
  latest_version: string | null;
  dvi: number | null;
  classification: Classification | null;
  confidence: number | null;
  deterioration_level: DeteriorationLevel | null;
  deprecated: boolean;
  archived: boolean;
  last_release: string | null;
  vuln_count: number;
  fetched_at: string | null;
}

export interface HistoryPoint {
  observed_at: string;
  dvi: number;
  classification: Classification;
  confidence: number;
  deterioration_level: DeteriorationLevel;
  model_version: string;
}

export interface AlternativeItem {
  name: string;
  ecosystem: Ecosystem;
  similarity: number;
  rank_score: number;
  dvi: number | null;
  curated: boolean;
  evidence: string[];
  migration_note: string | null;
  package_id: number | null;
  latest_version: string | null;
  classification: Classification | null;
}
export interface AlternativesResponse {
  items: AlternativeItem[];
  computed_at: string | null;
  note: string;
}

export interface NotificationOut {
  id: number;
  project_id: number | null;
  package_id: number | null;
  kind: string;
  message: string;
  created_at: string;
  read: boolean;
  /** Version the project uses now; the alert is about that version. */
  resolved_version?: string | null;
}

export interface Overview {
  projects: number;
  packages: number;
  counts: Counts;
  avg_dvi: number | null;
  recent_scans: ScanOut[];
  alerts: NotificationOut[];
  trend: { date: string; avg_dvi: number | null }[];
}

export interface Health {
  status: string;
  version: string;
  db: 'ok' | 'error';
  github_token: boolean;
  osv_enabled: boolean;
}

export interface MonitorOut {
  monitor_enabled: boolean;
  interval_hours?: number;
  next_run_at?: string | null;
}
