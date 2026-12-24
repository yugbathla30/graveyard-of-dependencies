#!/usr/bin/env node
// DEMO FIXTURE SERVER. Test and development use only. Never used in production.
// Serves API-shaped JSON (docs/API.md) from synthetic, deterministic data.
// Every project, package and number below is made up. Nothing here is a real measurement.
//   node scripts/mock-api.mjs            (port 8000, or MOCK_PORT)
//   MOCK_TOKEN=secret node scripts/mock-api.mjs   (requires Bearer auth to test the 401 flow)
import http from 'node:http';

const PORT = Number(process.env.MOCK_PORT ?? 8000);
const TOKEN = process.env.MOCK_TOKEN ?? '';
const NOW = Date.now();
const DAY = 86_400_000;
const iso = (ms) => new Date(ms).toISOString();
const ago = (d) => iso(NOW - d * DAY);

function rng(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
const classify = (d) => (d >= 80 ? 'healthy' : d >= 60 ? 'stable' : d >= 40 ? 'at_risk' : d >= 20 ? 'critical' : 'dormant');
const clamp = (x) => Math.max(0, Math.min(100, Math.round(x)));
const WEIGHTS = { release_freshness: 0.2, commit_activity: 0.15, contributor_diversity: 0.15, responsiveness: 0.15, maintainer_activity: 0.15, security: 0.15, repository_status: 0.05 };

// name, ecosystem, dvi, flags
const RAW = [
  ['express', 'npm', 86], ['lodash', 'npm', 74], ['request', 'npm', 12, 'dep'], ['moment', 'npm', 41], ['left-pad', 'npm', 9, 'dep'],
  ['react', 'npm', 93], ['axios', 'npm', 78], ['chalk', 'npm', 88], ['minimist', 'npm', 52, 'vuln'], ['node-sass', 'npm', 14, 'dep'],
  ['colors', 'npm', 31], ['uuid', 'npm', 90], ['debug', 'npm', 84], ['async', 'npm', 63], ['bluebird', 'npm', 47],
  ['underscore', 'npm', 58], ['glob', 'npm', 71], ['rimraf', 'npm', 66], ['mkdirp', 'npm', 49], ['body-parser', 'npm', 80],
  ['cookie-parser', 'npm', 72], ['jsonwebtoken', 'npm', 61, 'vuln'], ['passport', 'npm', 55], ['mongoose', 'npm', 85], ['pg', 'npm', 91],
  ['dotenv', 'npm', 87], ['winston', 'npm', 69], ['morgan', 'npm', 64], ['cors', 'npm', 75], ['helmet', 'npm', 92],
  ['tslib', 'npm', 95], ['semver', 'npm', 83], ['qs', 'npm', 82], ['ms', 'npm', 77], ['inherits', 'npm', 68],
  ['safe-buffer', 'npm', 73], ['object-assign', 'npm', 38], ['xtend', 'npm', 44], ['once', 'npm', 70], ['wrappy', 'npm', 59],
  ['requests', 'pypi', 94], ['flask', 'pypi', 89], ['django', 'pypi', 92], ['pyyaml', 'pypi', 81], ['six', 'pypi', 57],
  ['nose', 'pypi', 11, 'dep'], ['pycrypto', 'pypi', 5, 'arch'], ['simplejson', 'pypi', 76], ['urllib3', 'pypi', 90], ['certifi', 'pypi', 85],
  ['idna', 'pypi', 80], ['jinja2', 'pypi', 88], ['markupsafe', 'pypi', 79], ['werkzeug', 'pypi', 83], ['click', 'pypi', 91],
  ['itsdangerous', 'pypi', 78], ['mock', 'pypi', 62], ['tiny-internal-helper', 'pypi', 31, 'thin'],
];

function build(i, [name, eco, dvi, flag]) {
  const r = rng(i * 7919 + 13);
  const id = 100 + i;
  const dep = flag === 'dep';
  const arch = flag === 'arch';
  const thin = flag === 'thin';
  const lastRel = dvi >= 80 ? 10 + r() * 60 : dvi >= 60 ? 60 + r() * 200 : dvi >= 40 ? 300 + r() * 400 : 700 + r() * 1400;
  const nRel = 8 + Math.floor(r() * 60);
  const first = 1500 + r() * 2200;
  const release_dates = Array.from({ length: nRel }, (_, k) => ago(lastRel + (k / Math.max(1, nRel - 1)) * (first - lastRel))).reverse();
  const commits = dvi >= 70 ? 60 + Math.floor(r() * 400) : dvi >= 40 ? 4 + Math.floor(r() * 30) : Math.floor(r() * 3);
  const contributors = dvi >= 70 ? 20 + Math.floor(r() * 300) : 1 + Math.floor(r() * 12);
  const vulns = flag === 'vuln' ? [
    { id: 'GHSA-demo-0001-fixture', summary: 'DEMO FIXTURE advisory: prototype pollution in a parsing helper', severity: 'high', aliases: ['CVE-0000-00001'], fixed_in: '2.3.1', url: 'https://osv.dev/vulnerability/GHSA-demo-0001-fixture' },
    { id: 'GHSA-demo-0002-fixture', summary: 'DEMO FIXTURE advisory: regular expression denial of service', severity: 'moderate', aliases: [], fixed_in: null, url: null },
  ] : [];
  const sc = (off, lo = 0) => clamp(dvi + off + (r() - 0.5) * 12);
  const missing = thin ? new Set(['responsiveness', 'maintainer_activity', 'commit_activity', 'contributor_diversity']) : new Set();
  const comps = [
    ['release_freshness', sc(5), `Last release ${Math.round(lastRel)} days ago against a usual interval of ${Math.round(40 + r() * 140)} days.`, [`Last release ${Math.round(lastRel)} days ago (${(0.5 + r() * 5).toFixed(1)}x the usual interval)`, `${nRel} stable releases since first publish`]],
    ['commit_activity', sc(0), `${commits} commits in the last 12 months.`, [`${commits} commits in the last 365 days`, `Previous 365 days: ${commits + Math.round(r() * 40)} commits`]],
    ['contributor_diversity', sc(-6), `${Math.max(1, Math.round(contributors / 6))} distinct authors committed in the last 12 months.`, [`${Math.max(1, Math.round(contributors / 6))} distinct commit authors in the last 12 months`, `${contributors} contributors overall`]],
    ['responsiveness', sc(-3), `Issues get a first response in ${Math.round(2 + (100 - dvi) / 4)} days at the median.`, [`Median first response ${Math.round(2 + (100 - dvi) / 4)} days`, `Issue closure ratio ${(0.4 + dvi / 200).toFixed(2)}`]],
    ['maintainer_activity', sc(2), 'Most contributors from the prior year are still committing.', [`${Math.max(1, Math.round(contributors / 10))} of ${Math.max(1, Math.round(contributors / 8))} prior-year authors committed again`]],
    ['security', vulns.length ? 25 : 100, vulns.length ? `${vulns.length} known advisories affect the evaluated version.` : 'No known advisories for the evaluated version.', vulns.length ? ['1 high advisory with a fix', '1 moderate advisory with no known fix'] : ['0 advisories in OSV']],
    ['repository_status', arch ? 0 : 100, arch ? 'The repository is archived.' : 'The repository is active.', [arch ? 'Repository archived on GitHub' : 'Repository not archived']],
  ].map(([key, score, explanation, evidence]) => (missing.has(key)
    ? { key, weight: WEIGHTS[key], score: null, explanation: 'No data. The source repository could not be read for this package.', evidence: [] }
    : { key, weight: WEIGHTS[key], score, explanation, evidence }));
  const caps = [];
  let final = dvi;
  if (dep) caps.push('Score capped at 15 because the package is marked deprecated in its registry.');
  if (arch) caps.push('Score capped at 25 because the source repository is archived.');
  const cls = thin ? 'insufficient_data' : classify(final);
  const level = dep || arch ? 'high' : dvi < 40 ? 'moderate' : dvi < 60 ? 'low' : 'none';
  const findings = dvi < 60 ? [
    { code: 'release_drought', severity: dvi < 30 ? 3 : 2, message: `No stable release for ${Math.round(lastRel)} days, against a usual gap of ${Math.round(60 + r() * 60)} days.` },
    ...(commits < 5 ? [{ code: 'commit_decline', severity: 2, message: `${commits} commits in the last 12 months, down from ${commits + 40} the year before.` }] : []),
  ] : [];
  const abandonment_evidence = [
    ...(dep ? [{ code: 'deprecated', severity: 3, message: 'The registry marks the latest version as deprecated: "This package is no longer maintained" (DEMO FIXTURE message).' }] : []),
    ...(arch ? [{ code: 'archived', severity: 3, message: 'The GitHub repository is archived and read-only.' }] : []),
  ];
  const fetched = iso(NOW - Math.round(r() * 20) * 3_600_000 - 600_000);
  const reg = { source: eco, url: eco === 'npm' ? `https://registry.npmjs.org/${name}` : `https://pypi.org/pypi/${name}/json`, fetched_at: fetched };
  const repo = { source: 'github', url: `https://github.com/demo-fixture/${name}`, fetched_at: fetched };
  const version = `${Math.floor(r() * 6)}.${Math.floor(r() * 20)}.${Math.floor(r() * 12)}`;
  return {
    id, name, ecosystem: eco, dvi: final, classification: cls, confidence: thin ? 20 : 70 + Math.round(r() * 28), flag, vulns,
    deprecated: dep || arch, archived: arch, level, lastRel, version, release_dates,
    detail: {
      id, ecosystem: eco, name,
      description: `DEMO FIXTURE package. A synthetic ${eco === 'npm' ? 'JavaScript' : 'Python'} library used to exercise the interface (${name}).`,
      latest_version: version,
      repo_url: `https://github.com/demo-fixture/${name}`,
      registry_url: eco === 'npm' ? `https://www.npmjs.com/package/${name}` : `https://pypi.org/project/${name}/`,
      license: thin ? null : 'MIT',
      health: {
        dvi: final, classification: cls, confidence: thin ? 20 : 70 + Math.round(r() * 28), confidence_label: thin ? 'low' : 'high',
        components: comps, caps, deterioration: { level, findings, abandonment_evidence }, model_version: 'dvi-1.0',
      },
      signals: {
        latest_version: version, release_dates, first_release: release_dates[0], deprecated: dep || arch,
        deprecation_message: dep ? 'This package is no longer maintained (DEMO FIXTURE message)' : null, license: thin ? null : 'MIT',
        repo_status: arch ? 'archived' : 'active', stars: thin ? null : Math.round(contributors * 41), last_commit: thin ? null : ago(dvi >= 60 ? 3 + r() * 40 : 200 + r() * 900),
        commits_last_365d: thin ? null : commits, commits_prev_365d: thin ? null : commits + 30, contributors_count: thin ? null : contributors,
        open_issues: thin ? null : Math.round(contributors * 1.4), open_prs: thin ? null : Math.round(contributors / 5), vulns_checked: true,
        sources: thin ? { registry: reg } : { registry: reg, repository: repo, vulnerabilities: { source: 'osv', url: 'https://api.osv.dev/v1/querybatch', fetched_at: fetched } },
      },
      vulnerabilities: vulns, fetched_at: fetched, used_by: [],
    },
    history: Array.from({ length: 8 }, (_, k) => ({ observed_at: ago((7 - k) * 9), dvi: clamp(final + (7 - k) * (dvi < 60 ? 2.4 : -0.4) + (r() - 0.5) * 4), classification: classify(clamp(final + (7 - k) * 2)), confidence: 80, deterioration_level: level, model_version: 'dvi-1.0' })),
  };
}
const PKGS = RAW.map((x, i) => build(i, x));
const byId = new Map(PKGS.map((p) => [p.id, p]));
const npm = PKGS.filter((p) => p.ecosystem === 'npm');
const py = PKGS.filter((p) => p.ecosystem === 'pypi');

// ---- projects
function mkDeps(list, nDirect, extraSkipped) {
  const rows = list.map((p, i) => {
    const direct = i < nDirect;
    const r = rng(p.id * 31);
    return {
      package_id: p.id, name: p.name, ecosystem: p.ecosystem, constraint: `^${p.version}`, resolved_version: p.version, latest_version: r() > 0.6 ? `${p.version.split('.')[0]}.${Number(p.version.split('.')[1]) + 2}.0` : p.version,
      outdated: r() > 0.6, dvi: p.dvi, classification: p.classification, confidence: p.confidence, deterioration_level: p.level, last_release: ago(p.lastRel),
      last_commit: ago(p.lastRel / 2), vuln_count: p.vulns.length, deprecated: p.deprecated, archived: p.archived, direct, depth: direct ? 1 : 2 + (i % 3 === 0 ? 1 : 0),
      blast_radius: direct ? 1 + (i % 5) : 1 + (i % 4), dep_type: direct && i % 9 === 8 ? 'dev' : 'prod', source_files: [p.ecosystem === 'npm' ? 'package.json' : 'requirements.txt'], skipped_reason: null,
    };
  });
  return [...rows, ...extraSkipped];
}
const skipped = (name, eco, reason) => ({ package_id: null, name, ecosystem: eco, constraint: 'git+https://example.invalid/x.git', resolved_version: null, latest_version: null, outdated: null, dvi: null, classification: null, confidence: null, deterioration_level: null, last_release: null, last_commit: null, vuln_count: 0, deprecated: false, archived: false, direct: true, depth: 1, blast_radius: 0, dep_type: 'prod', source_files: ['package.json'], skipped_reason: reason });
const DEPS = {
  1: mkDeps(npm, 24, [skipped('internal-ui-kit', 'npm', 'git'), skipped('@acme/shared', 'npm', 'workspace')]),
  2: mkDeps(py, 9, []),
};
DEPS[3] = DEPS[1];
const PROJECTS = [
  { id: 1, name: 'demo-fixture/shop-api', source_type: 'github', source_ref: 'demo-fixture/shop-api', monitor: false, hours: 24, created: ago(40) },
  { id: 2, name: 'demo-fixture upload (3 files)', source_type: 'upload', source_ref: 'upload:demo', monitor: true, hours: 12, created: ago(12) },
];
const SCANS = [
  { id: 1, project_id: 1, kind: 'seed', created: NOW - 2 * DAY },
  { id: 2, project_id: 2, kind: 'seed', created: NOW - 5 * 3_600_000 },
  { id: 3, project_id: 1, kind: 'seed', created: NOW - 9 * DAY },
];
let nextScan = 10;
let nextProject = 3;
const NOTES = [
  { id: 1, project_id: 1, package_id: 102, kind: 'deprecated', message: '`npm:request` is now marked deprecated in the npm registry (DEMO FIXTURE).', created_at: ago(1), read: false },
  { id: 2, project_id: 1, package_id: 103, kind: 'classification_drop', message: '`npm:moment` moved from Stable to At Risk (DVI 62 → 41).', created_at: ago(3), read: false },
  { id: 3, project_id: 2, package_id: 146, kind: 'new_vulnerability', message: '`pypi:pycrypto` has a new advisory: GHSA-demo-0003-fixture.', created_at: ago(6), read: true },
  { id: 4, project_id: 1, package_id: 108, kind: 'new_vulnerability', message: '`npm:minimist` has new advisories: GHSA-demo-0001-fixture, GHSA-demo-0002-fixture.', created_at: ago(0.2), read: false },
];

const STAGES = ['validating', 'discovering', 'parsing', 'resolving', 'collecting', 'vulnerabilities', 'scoring', 'reporting'];
function scanOut(s) {
  const base = { id: s.id, project_id: s.project_id, stages: STAGES, created_at: iso(s.created), warnings: [], manifests: s.project_id === 2
    ? [{ path: 'package.json', ecosystem: 'npm', dependencies: 24, error: null, lock: 'package-lock.json' }, { path: 'requirements.txt', ecosystem: 'pypi', dependencies: 11, error: null }, { path: 'pyproject.toml', ecosystem: 'pypi', dependencies: 0, error: 'invalid TOML' }]
    : [{ path: 'package.json', ecosystem: 'npm', dependencies: 24, error: null }] };
  if (s.kind === 'seed') return { ...base, status: s.id === 3 ? 'partially_completed' : 'completed', stage: 'reporting', progress: { done: 0, total: 0 }, started_at: iso(s.created + 1000), finished_at: iso(s.created + 45_000), error: null, warnings: s.id === 3 ? ['GitHub rate limit reached; repository data is missing for 6 packages (DEMO FIXTURE).'] : [] };
  const el = (Date.now() - s.created) / 1000;
  if (s.fail) {
    if (el < 2.5) return { ...base, status: 'running', stage: 'discovering', progress: null, started_at: iso(s.created), finished_at: null, error: null };
    return { ...base, status: 'failed', stage: 'discovering', progress: null, started_at: iso(s.created), finished_at: iso(s.created + 2500), error: 'No supported manifest was found in demo-fixture/empty-repo.' };
  }
  const idx = Math.floor(el / 1.4);
  if (idx >= STAGES.length) return { ...base, status: 'completed', stage: 'reporting', progress: { done: 0, total: 0 }, started_at: iso(s.created), finished_at: iso(s.created + 8 * 1400), error: null };
  const inStage = (el % 1.4) / 1.4;
  const counted = STAGES[idx] === 'resolving' || STAGES[idx] === 'collecting';
  return { ...base, status: el < 0.8 ? 'queued' : 'running', stage: STAGES[idx], progress: counted ? { done: Math.floor(inStage * 40), total: 40 } : { done: 0, total: 0 }, started_at: iso(s.created), finished_at: null, error: null };
}
const scanById = (id) => SCANS.find((s) => s.id === Number(id));

const counts = (rows) => { const c = { healthy: 0, stable: 0, at_risk: 0, critical: 0, dormant: 0, insufficient_data: 0 }; for (const r of rows) if (r.classification) c[r.classification]++; return c; };
const avg = (rows) => { const v = rows.filter((r) => r.classification && r.classification !== 'insufficient_data' && r.direct && r.dvi != null).map((r) => r.dvi); return v.length ? Math.round((v.reduce((a, b) => a + b, 0) / v.length) * 10) / 10 : null; };
function projectOut(p) {
  const deps = DEPS[p.id] ?? DEPS[1];
  const last = SCANS.filter((s) => s.project_id === p.id).sort((a, b) => b.created - a.created)[0];
  return {
    id: p.id, name: p.name, source_type: p.source_type, source_ref: p.source_ref, created_at: p.created, monitor_enabled: p.monitor, monitor_interval_hours: p.hours,
    next_monitor_at: p.monitor ? iso(NOW + 5 * 3_600_000) : null, last_scan: last ? scanOut(last) : null,
    summary: { overall_dvi: avg(deps), total: deps.length, counts: counts(deps) },
  };
}
const projectById = (id) => PROJECTS.find((p) => p.id === Number(id));

function graphFor(pid, classification) {
  const deps = (DEPS[pid] ?? DEPS[1]).filter((d) => d.package_id);
  const direct = deps.filter((d) => d.direct);
  const nodes = deps.map((d) => ({ id: `${d.ecosystem}:${d.name}`, label: d.name, ecosystem: d.ecosystem, classification: d.classification, dvi: d.dvi, direct: d.direct, depth: d.depth, blast_radius: d.blast_radius + (d.direct ? 0 : 3), package_id: d.package_id }));
  const edges = [];
  deps.forEach((d, i) => {
    if (d.direct) edges.push({ source: 'root', target: `${d.ecosystem}:${d.name}` });
    else {
      const parents = [direct[(i * 5) % direct.length], direct[(i * 3 + 1) % direct.length]];
      for (const p of parents) if (p) edges.push({ source: d.depth === 3 ? `${deps.find((x) => !x.direct && x.depth === 2)?.ecosystem ?? 'npm'}:${deps.find((x) => !x.direct && x.depth === 2)?.name}` : `${p.ecosystem}:${p.name}`, target: `${d.ecosystem}:${d.name}` });
    }
  });
  if (!classification) return { nodes, edges, truncated: false, depth_limit: 2 };
  const keep = new Set(nodes.filter((n) => n.classification === classification).map((n) => n.id));
  for (let k = 0; k < 3; k++) for (const e of edges) if (keep.has(e.target) && e.source !== 'root') keep.add(e.source);
  return { nodes: nodes.filter((n) => keep.has(n.id)), edges: edges.filter((e) => (e.source === 'root' || keep.has(e.source)) && keep.has(e.target)), truncated: false, depth_limit: 2 };
}

// ---- http
const json = (res, status, body, headers = {}) => { res.writeHead(status, { 'content-type': 'application/json', 'x-demo-fixture': 'true', ...headers }); res.end(body === undefined ? '' : JSON.stringify(body)); };
const readBody = (req) => new Promise((ok) => { const c = []; req.on('data', (d) => c.push(d)); req.on('end', () => ok(Buffer.concat(c))); });
const page = (items, q) => { const size = Math.max(1, Math.min(200, Number(q.get('page_size')) || 50)); const p = Math.max(1, Number(q.get('page')) || 1); return { items: items.slice((p - 1) * size, p * size), total: items.length, page: p, page_size: size }; };
const cmp = (a, b) => (a === b ? 0 : a === null || a === undefined ? 1 : b === null || b === undefined ? -1 : a < b ? -1 : 1);

const server = http.createServer(async (req, res) => {
  const url = new URL(req.url, 'http://x');
  const path = url.pathname.replace(/^\/api\/v1/, '') || '/';
  const q = url.searchParams;
  const m = req.method;
  await new Promise((r) => setTimeout(r, 60));
  if (!url.pathname.startsWith('/api/v1')) return json(res, 404, { detail: 'Not found' });
  if (TOKEN && path !== '/health' && req.headers.authorization !== `Bearer ${TOKEN}`) return json(res, 401, { detail: 'Invalid or missing API token' });
  let mt;
  try {
    if (path === '/health') return json(res, 200, { status: 'ok', version: '1.0.0-demo-fixture', db: 'ok', github_token: false, osv_enabled: true });
    if (path === '/overview') {
      const all = DEPS[1].concat(DEPS[2]);
      return json(res, 200, {
        projects: PROJECTS.length, packages: PKGS.length, counts: counts(PKGS), avg_dvi: avg(all),
        recent_scans: SCANS.slice().sort((a, b) => b.created - a.created).slice(0, 5).map(scanOut), alerts: NOTES.filter((n) => !n.read).slice(0, 5),
        trend: Array.from({ length: 30 }, (_, i) => ({ date: new Date(NOW - (29 - i) * 3 * DAY).toISOString().slice(0, 10), avg_dvi: 58 + i * 0.35 + Math.sin(i / 3) * 2 })),
      });
    }
    if (path === '/projects/scan' && m === 'POST') {
      const body = await readBody(req);
      const ct = req.headers['content-type'] ?? '';
      let project;
      let fail = false;
      if (ct.includes('json')) {
        const { repo_url } = JSON.parse(body.toString() || '{}');
        if (!repo_url) return json(res, 422, { detail: 'repo_url or files required' });
        fail = /empty|fail/i.test(repo_url);
        const ref = repo_url.replace(/^https?:\/\/github\.com\//, '').replace(/\.git$/, '');
        project = PROJECTS.find((p) => p.source_ref === ref);
        if (!project) { project = { id: nextProject++, name: ref, source_type: 'github', source_ref: ref, monitor: false, hours: 24, created: iso(NOW) }; PROJECTS.unshift(project); DEPS[project.id] = DEPS[1]; }
      } else {
        project = { id: nextProject++, name: 'uploaded manifests', source_type: 'upload', source_ref: `upload:${Date.now()}`, monitor: false, hours: 24, created: iso(NOW) };
        PROJECTS.unshift(project); DEPS[project.id] = DEPS[2];
      }
      const s = { id: nextScan++, project_id: project.id, kind: 'live', created: Date.now(), fail };
      SCANS.push(s);
      return json(res, 202, { scan_id: s.id, project_id: project.id, status: 'queued' });
    }
    if (path === '/projects' && m === 'GET') return json(res, 200, { items: PROJECTS.map(projectOut) });
    if ((mt = path.match(/^\/projects\/(\d+)$/))) {
      const p = projectById(mt[1]);
      if (!p) return json(res, 404, { detail: 'Project not found' });
      if (m === 'DELETE') { PROJECTS.splice(PROJECTS.indexOf(p), 1); return json(res, 204); }
      return json(res, 200, { ...projectOut(p), scans: SCANS.filter((s) => s.project_id === p.id).sort((a, b) => b.created - a.created).map(scanOut) });
    }
    if ((mt = path.match(/^\/projects\/(\d+)\/rescan$/)) && m === 'POST') {
      const s = { id: nextScan++, project_id: Number(mt[1]), kind: 'live', created: Date.now() };
      SCANS.push(s);
      return json(res, 202, { scan_id: s.id, project_id: s.project_id, status: 'queued' });
    }
    if ((mt = path.match(/^\/projects\/(\d+)\/health$/))) {
      const p = projectById(mt[1]);
      if (!p) return json(res, 404, { detail: 'Project not found' });
      const deps = (DEPS[p.id] ?? DEPS[1]);
      const real = deps.filter((d) => d.package_id);
      const direct = real.filter((d) => d.direct);
      return json(res, 200, {
        project_id: p.id, scan_id: 1, overall_dvi: avg(deps), classification: classify(avg(deps) ?? 0), counts: counts(deps), total: deps.length, direct: deps.filter((d) => d.direct).length, transitive: deps.filter((d) => !d.direct).length,
        vulnerable: real.filter((d) => d.vuln_count).length, deprecated: real.filter((d) => d.deprecated).length, archived: real.filter((d) => d.archived).length,
        confidence_avg: Math.round(real.reduce((a, d) => a + (d.confidence ?? 0), 0) / real.length), coverage: { registry: real.length, repository: real.length - 1, vulnerabilities_checked: true },
        top_risks: direct.slice().sort((a, b) => a.dvi - b.dvi).slice(0, 5),
        history: [41, 44, 47, 52, 55, 58].map((v, i) => ({ scan_id: i + 1, finished_at: ago((5 - i) * 11), overall_dvi: v + (avg(deps) ?? 60) - 60 + 8 })),
      });
    }
    if ((mt = path.match(/^\/projects\/(\d+)\/dependencies$/))) {
      let rows = (DEPS[Number(mt[1])] ?? DEPS[1]).slice();
      const f = Object.fromEntries(q);
      if (f.q) rows = rows.filter((r) => r.name.toLowerCase().includes(f.q.toLowerCase()));
      if (f.ecosystem) rows = rows.filter((r) => r.ecosystem === f.ecosystem);
      if (f.classification) rows = rows.filter((r) => r.classification === f.classification);
      if (f.direct) rows = rows.filter((r) => String(r.direct) === f.direct);
      const sort = f.sort ?? 'dvi';
      const desc = sort.startsWith('-');
      const key = { name: 'name', dvi: 'dvi', blast_radius: 'blast_radius', last_release: 'last_release', confidence: 'confidence' }[sort.replace(/^-/, '')];
      if (!key) return json(res, 422, { detail: [{ loc: ['query', 'sort'], msg: 'invalid sort value' }] });
      rows.sort((a, b) => (desc ? -1 : 1) * cmp(a[key], b[key]) || cmp(a.name, b.name));
      return json(res, 200, page(rows, q));
    }
    if ((mt = path.match(/^\/projects\/(\d+)\/graph$/))) return json(res, 200, graphFor(Number(mt[1]), q.get('classification')));
    if ((mt = path.match(/^\/projects\/(\d+)\/report$/))) {
      const p = projectById(mt[1]);
      const fmt = q.get('format') === 'json' ? 'json' : 'md';
      const body = fmt === 'json' ? JSON.stringify({ demo_fixture: true, project: p?.name, dependencies: (DEPS[Number(mt[1])] ?? []).length }, null, 2) : `# Dependency report (DEMO FIXTURE)\n\nProject: ${p?.name}\n`;
      res.writeHead(200, { 'content-type': fmt === 'json' ? 'application/json' : 'text/markdown', 'content-disposition': `attachment; filename="report.${fmt}"` });
      return res.end(body);
    }
    if ((mt = path.match(/^\/projects\/(\d+)\/monitor$/))) {
      const p = projectById(mt[1]);
      if (!p) return json(res, 404, { detail: 'Project not found' });
      if (m === 'POST') { const b = JSON.parse((await readBody(req)).toString() || '{}'); p.monitor = true; p.hours = b.interval_hours ?? 24; return json(res, 200, { monitor_enabled: true, interval_hours: p.hours, next_run_at: iso(NOW + p.hours * 3_600_000) }); }
      p.monitor = false; return json(res, 200, { monitor_enabled: false });
    }
    if ((mt = path.match(/^\/scans\/(\d+)$/))) { const s = scanById(mt[1]); return s ? json(res, 200, scanOut(s)) : json(res, 404, { detail: 'Scan not found' }); }
    if (path === '/packages' && m === 'GET') {
      let rows = PKGS.map((p) => ({ id: p.id, name: p.name, ecosystem: p.ecosystem, latest_version: p.version, dvi: p.dvi, classification: p.classification, confidence: p.confidence, deterioration_level: p.level, deprecated: p.deprecated, archived: p.archived, last_release: ago(p.lastRel), vuln_count: p.vulns.length, fetched_at: p.detail.fetched_at }));
      if (q.get('q')) rows = rows.filter((r) => r.name.includes(q.get('q').toLowerCase()));
      if (q.get('ecosystem')) rows = rows.filter((r) => r.ecosystem === q.get('ecosystem'));
      if (q.get('classification')) rows = rows.filter((r) => r.classification === q.get('classification'));
      if (q.get('deprecated')) rows = rows.filter((r) => String(r.deprecated) === q.get('deprecated'));
      const sort = q.get('sort') ?? 'dvi';
      rows.sort((a, b) => sort === '-dvi' ? b.dvi - a.dvi : sort === 'name' ? cmp(a.name, b.name) : sort === 'last_release' ? cmp(b.last_release, a.last_release) : a.dvi - b.dvi);
      return json(res, 200, page(rows, q));
    }
    if (path === '/packages/check' && m === 'POST') {
      const { ecosystem, name } = JSON.parse((await readBody(req)).toString() || '{}');
      if (!['npm', 'pypi'].includes(ecosystem)) return json(res, 400, { detail: 'Unsupported ecosystem' });
      const p = PKGS.find((x) => x.ecosystem === ecosystem && x.name === String(name).toLowerCase());
      if (!p) return json(res, 404, { detail: `Package ${name} was not found on ${ecosystem}` });
      await new Promise((r) => setTimeout(r, 900));
      return json(res, 200, p.detail);
    }
    if ((mt = path.match(/^\/packages\/(\d+)$/))) {
      const p = byId.get(Number(mt[1]));
      if (!p) return json(res, 404, { detail: 'Package not found' });
      const used = [1, 2].filter((pid) => DEPS[pid].some((d) => d.package_id === p.id)).map((pid) => ({ project_id: pid, name: projectById(pid)?.name ?? '' }));
      return json(res, 200, { ...p.detail, used_by: used });
    }
    if ((mt = path.match(/^\/packages\/(\d+)\/history$/))) { const p = byId.get(Number(mt[1])); return p ? json(res, 200, { items: p.history }) : json(res, 404, { detail: 'Package not found' }); }
    if ((mt = path.match(/^\/packages\/(\d+)\/alternatives$/))) {
      const p = byId.get(Number(mt[1]));
      if (!p) return json(res, 404, { detail: 'Package not found' });
      await new Promise((r) => setTimeout(r, 300));
      if (p.dvi >= 60) return json(res, 200, { items: [], computed_at: iso(NOW), note: 'Alternatives are only computed for packages scoring below 60. (DEMO FIXTURE)' });
      const cands = PKGS.filter((c) => c.ecosystem === p.ecosystem && c.dvi >= 75).slice(0, 3);
      return json(res, 200, {
        computed_at: iso(NOW - 3_600_000), note: 'Alternatives come from a curated list and registry keyword search. They are suggestions to evaluate, not drop-in replacements. (DEMO FIXTURE)',
        items: cands.map((c, i) => ({ name: c.name, ecosystem: c.ecosystem, similarity: 0.62 - i * 0.12, rank_score: 0.7 - i * 0.1, dvi: c.dvi, curated: i === 0, evidence: [i === 0 ? 'Curated replacement: widely documented migration target' : `Description similarity ${(0.5 - i * 0.1).toFixed(2)}`, `DVI ${c.dvi} vs ${p.dvi}`, 'Shared keywords: http, client'], migration_note: i === 0 ? 'Request options map to a different config shape. Review timeouts and redirects.' : null, package_id: c.id, latest_version: c.version, classification: c.classification })),
      });
    }
    if (path === '/notifications' && m === 'GET') { let items = NOTES.slice().sort((a, b) => (a.created_at < b.created_at ? 1 : -1)); if (q.get('unread') === 'true') items = items.filter((n) => !n.read); return json(res, 200, { items }); }
    if (path === '/notifications/read-all' && m === 'POST') { NOTES.forEach((n) => (n.read = true)); return json(res, 204); }
    if ((mt = path.match(/^\/notifications\/(\d+)\/read$/)) && m === 'POST') { const n = NOTES.find((x) => x.id === Number(mt[1])); if (n) n.read = true; return json(res, 204); }
    return json(res, 404, { detail: 'Not found' });
  } catch (e) {
    return json(res, 500, { detail: `Mock server error: ${e.message}` });
  }
});
server.listen(PORT, '127.0.0.1', () => console.log(`DEMO FIXTURE API on http://127.0.0.1:${PORT}/api/v1 (synthetic data, not for production)`));
