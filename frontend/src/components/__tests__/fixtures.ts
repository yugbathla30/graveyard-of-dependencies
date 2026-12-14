import type { DependencyRow, ScanOut } from '../../api/types';

export const row = (over: Partial<DependencyRow> = {}): DependencyRow => ({
  package_id: 1,
  name: 'express',
  ecosystem: 'npm',
  constraint: '^4.18.0',
  resolved_version: '4.18.2',
  latest_version: '4.21.0',
  outdated: true,
  dvi: 82,
  classification: 'healthy',
  confidence: 90,
  deterioration_level: 'none',
  last_release: '2025-11-01T00:00:00Z',
  last_commit: '2025-12-01T00:00:00Z',
  vuln_count: 0,
  deprecated: false,
  archived: false,
  direct: true,
  depth: 1,
  blast_radius: 1,
  dep_type: 'prod',
  source_files: ['package.json'],
  skipped_reason: null,
  ...over,
});

export const STAGES = ['validating', 'discovering', 'parsing', 'resolving', 'collecting', 'vulnerabilities', 'scoring', 'reporting'];

export const scan = (over: Partial<ScanOut> = {}): ScanOut => ({
  id: 7,
  project_id: 3,
  status: 'running',
  stage: 'resolving',
  stages: STAGES,
  progress: { done: 0, total: 0 },
  created_at: '2026-01-10T11:00:00Z',
  started_at: '2026-01-10T11:00:01Z',
  finished_at: null,
  error: null,
  warnings: [],
  manifests: [],
  ...over,
});
