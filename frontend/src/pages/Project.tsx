import { useEffect, useState } from 'preact/hooks';
import type { ComponentType } from 'preact';
import { disableMonitor, downloadReport, enableMonitor, getDependencies, getGraph, getProject, getProjectHealth, rescanProject } from '../api/endpoints';
import type { ProjectGraph, ProjectDetail, ProjectHealth } from '../api/types';
import { ApiError } from '../api/client';
import { LineChart } from '../components/charts';
import { DependencyTable } from '../components/DependencyTable';
import { ClassChip, Empty, ErrorState, Loading, ModelChangeNote, Ring, RiskBar, ScanStatusChip, Stat, Tabs } from '../components/ui';
import { useApi, useDebounced, useTitle } from '../lib/hooks';
import { CLASSIFICATIONS, classMeta, confidenceLabel, fmtDate, fmtNum, relativeTime, repoHref } from '../lib/format';
import { Link, navigate, packagePath, setQuery, useLocation } from '../lib/router';

const TABS = ['deps', 'graph', 'scans'] as const;
type Tab = (typeof TABS)[number];
const INTERVALS = [6, 12, 24, 48, 168];

export function ProjectPage({ id }: { id: string }) {
  const { query } = useLocation();
  const tab: Tab = (TABS as readonly string[]).includes(query.tab) ? (query.tab as Tab) : 'deps';
  const proj = useApi((s) => getProject(id, s), [id]);
  const lastScanId = proj.data?.last_scan?.id;
  const health = useApi((s) => getProjectHealth(id, s), [id, lastScanId]);
  useTitle(proj.data?.name ?? 'Project');

  if (proj.error) return <div class="page"><ErrorState error={proj.error} onRetry={proj.reload} /></div>;
  if (!proj.data) return <div class="page"><Loading /></div>;
  const p = proj.data;
  const noScan = health.error instanceof ApiError && health.error.status === 409;

  return (
    <div class="page">
      <Header p={p} h={health.data} onChanged={proj.reload} />
      {p.last_scan?.status === 'partially_completed' && p.last_scan.warnings.length > 0 && (
        <div class="notice">
          <b>Partial results.</b> Some data could not be collected, so affected scores have lower confidence.
          <ul class="bullets">
            {p.last_scan.warnings.map((w, i) => <li key={i}>{w}</li>)}
          </ul>
        </div>
      )}
      {noScan && (
        <div class="notice notice--info">
          <b>No completed scan yet.</b>{' '}
          {p.last_scan ? <>The latest scan is {p.last_scan.status.replace('_', ' ')}. <Link class="link" href={`/scans/${p.last_scan.id}`}>View scan</Link>.</> : 'Rescan this project to produce results.'}
        </div>
      )}
      {health.error && !noScan && <ErrorState error={health.error} onRetry={health.reload} />}
      {health.data && <ProjectOverview h={health.data} />}

      <section class="section">
        <Tabs
          current={tab}
          tabs={[
            { id: 'deps', label: 'Dependencies', href: `/projects/${id}` },
            { id: 'graph', label: 'Graph', href: `/projects/${id}?tab=graph` },
            { id: 'scans', label: 'Scans', href: `/projects/${id}?tab=scans` },
          ]}
          onSelect={(t) => navigate(t === 'deps' ? `/projects/${id}` : `/projects/${id}?tab=${t}`)}
        />
        <div role="tabpanel" aria-labelledby={'tab-' + tab} class="section">
          {tab === 'deps' && <Dependencies id={id} disabled={noScan && !p.last_scan} />}
          {tab === 'graph' && <GraphTab id={id} />}
          {tab === 'scans' && <ScansTab p={p} />}
        </div>
      </section>
    </div>
  );
}

function Header({ p, h, onChanged }: { p: ProjectDetail; h: ProjectHealth | null; onChanged: () => void }) {
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [hours, setHours] = useState(p.monitor_interval_hours || 24);
  const intervals = INTERVALS.includes(hours) ? INTERVALS : [...INTERVALS, hours].sort((a, b) => a - b);
  const dvi = h?.overall_dvi ?? p.summary.overall_dvi;
  const cls = h?.classification ?? null;
  const href = p.source_type === 'github' ? repoHref(p.source_ref) : null;
  const run = async (key: string, fn: () => Promise<void>) => {
    setBusy(key);
    setErr(null);
    try {
      await fn();
    } catch (e) {
      setErr((e as Error).message);
    }
    setBusy(null);
  };
  return (
    <section class="card section" aria-labelledby="proj-h" style={{ gap: 20 }}>
      <div style={{ display: 'flex', gap: 24, flexWrap: 'wrap', alignItems: 'center' }}>
        <Ring value={dvi} size={96} classification={cls ?? undefined} />
        <div class="section" style={{ gap: 8, flex: '1 1 280px', minWidth: 0 }}>
          <div class="crumb"><Link class="link" href="/projects">Projects</Link></div>
          <h1 id="proj-h" style={{ overflowWrap: 'anywhere' }}>{p.name}</h1>
          <div class="chips">
            {cls ? <ClassChip value={cls} /> : <ClassChip value={null} />}
            {h?.confidence_avg !== undefined && h?.confidence_avg !== null && (
              <span class="chip chip--plain">{`Confidence ${confidenceLabel(h.confidence_avg)} (${Math.round(h.confidence_avg)}%)`}</span>
            )}
            {p.last_scan && <ScanStatusChip status={p.last_scan.status} />}
          </div>
          <p class="small muted">
            {href ? <a class="link" href={href} target="_blank" rel="noopener noreferrer">{p.source_ref}</a> : p.source_type === 'upload' ? 'Uploaded manifests' : p.source_ref}
            {' · '}
            {p.last_scan ? <span title={p.last_scan.finished_at ?? p.last_scan.created_at}>Last scanned {relativeTime(p.last_scan.finished_at ?? p.last_scan.created_at)}</span> : 'Never scanned'}
          </p>
        </div>
      </div>
      <div class="ph__actions">
        <button class="btn btn--primary" type="button" disabled={busy !== null} onClick={() => run('rescan', async () => { const r = await rescanProject(p.id); navigate(`/scans/${r.scan_id}`); })}>
          Rescan project
        </button>
        <button class="btn" type="button" disabled={busy !== null} onClick={() => run('md', () => downloadReport(p.id, 'md', p.name))}>
          Download report (Markdown)
        </button>
        <button class="btn" type="button" disabled={busy !== null} onClick={() => run('json', () => downloadReport(p.id, 'json', p.name))}>
          Download report (JSON)
        </button>
      </div>
      <div style={{ borderTop: '1px solid var(--line)', paddingTop: 16 }} class="row">
        {p.monitor_enabled ? (
          <>
            <p style={{ flex: '1 1 260px' }}>
              <span class="chip" style={{ '--c': 'var(--c-stable)' }}>{`Monitoring every ${p.monitor_interval_hours} h`}</span>{' '}
              <span class="small muted">Next run {relativeTime(p.next_monitor_at)}</span>
            </p>
            <button class="btn" type="button" disabled={busy !== null} onClick={() => run('mon', async () => { await disableMonitor(p.id); onChanged(); })}>
              Disable monitoring
            </button>
          </>
        ) : (
          <>
            <div class="field" style={{ flex: '0 0 200px' }}>
              <label for="interval">Check every</label>
              <select id="interval" class="select" value={hours} onChange={(e) => setHours(Number((e.target as HTMLSelectElement).value))}>
                {intervals.map((h2) => <option key={h2} value={h2}>{h2 === 168 ? '7 days' : h2 === 24 ? '24 hours' : `${h2} hours`}</option>)}
              </select>
            </div>
            <button class="btn" type="button" disabled={busy !== null} onClick={() => run('mon', async () => { await enableMonitor(p.id, hours); onChanged(); })}>
              Enable monitoring
            </button>
            <p class="small muted" style={{ flex: '1 1 240px' }}>Rescans on a schedule and raises an alert when a dependency changes class, is deprecated or gets a new advisory.</p>
          </>
        )}
      </div>
      {err && <p class="err" role="alert">{err}</p>}
    </section>
  );
}

function ProjectOverview({ h }: { h: ProjectHealth }) {
  const hist = h.history.filter((x) => x.overall_dvi !== null && x.finished_at);
  const cov = h.coverage ?? {};
  return (
    <>
      <dl class="stats" aria-label="Project summary">
        <Stat label="Dependencies" value={fmtNum(h.total)} note={`${h.direct} direct, ${h.transitive} transitive`} />
        <Stat label="With known vulnerabilities" value={fmtNum(h.vulnerable)} />
        <Stat label="Deprecated" value={fmtNum(h.deprecated)} />
        <Stat label="Repository archived" value={fmtNum(h.archived)} />
        <Stat label="Average confidence" value={h.confidence_avg === null ? '—' : `${Math.round(h.confidence_avg)}%`} note={confidenceLabel(h.confidence_avg)} />
      </dl>
      <div class="split">
        <section class="card" aria-labelledby="pr-h">
          <div class="card__head"><h2 id="pr-h">Risk distribution</h2></div>
          <RiskBar counts={h.counts} />
          {Object.keys(cov).length > 0 && (
            <p class="small muted" style={{ marginTop: 16 }}>
              Data coverage: {Object.entries(cov).map(([k, v]) => `${k.replace(/_/g, ' ')} ${typeof v === 'boolean' ? (v ? 'yes' : 'no') : v === null ? 'unknown' : v}`).join(' · ')}
            </p>
          )}
        </section>
        <section class="card" aria-labelledby="hs-h">
          <div class="card__head">
            <h2 id="hs-h">Overall DVI by scan</h2>
            {hist.length > 0 && <span class="small muted mono">{hist.length} {hist.length === 1 ? 'scan' : 'scans'}</span>}
          </div>
          {hist.length >= 2 ? (
            <LineChart
              ariaLabel={`Overall DVI across ${hist.length} scans, latest ${hist[hist.length - 1].overall_dvi}`}
              points={hist.map((x) => ({ t: Date.parse(x.finished_at!), y: x.overall_dvi, label: `${fmtDate(x.finished_at)}: ${x.overall_dvi}` }))}
              height={150}
            />
          ) : (
            <p class="muted">History appears after a second completed scan.</p>
          )}
          <ModelChangeNote versions={hist.map((x) => x.model_version)} subject="your dependencies" />
        </section>
      </div>
      {h.top_risks.length > 0 && (
        <section class="card" aria-labelledby="tr-h">
          <div class="card__head">
            <h2 id="tr-h">Lowest-scoring direct dependencies</h2>
            <span class="small muted">Start here</span>
          </div>
          <ul class="list">
            {h.top_risks.map((r) => (
              <li key={`${r.ecosystem}:${r.name}`}>
                {r.package_id ? <Link class="pkg link" href={packagePath(r.package_id, r.resolved_version)}>{r.name}</Link> : <span class="pkg">{r.name}</span>}
                <span class="chips">
                  {r.deprecated && <span class="chip chip--bad">Deprecated</span>}
                  {r.vuln_count > 0 && <span class="chip chip--hot">{`${r.vuln_count} ${r.vuln_count === 1 ? 'vulnerability' : 'vulnerabilities'}`}</span>}
                  <ClassChip value={r.classification} />
                  <span class="mono" style={{ minWidth: 28, textAlign: 'right' }}>{r.dvi ?? '—'}</span>
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </>
  );
}

function Dependencies({ id, disabled }: { id: string; disabled?: boolean }) {
  const { query } = useLocation();
  const q = query.q ?? '';
  const [text, setText] = useState(q);
  const debounced = useDebounced(text, 250);
  useEffect(() => setText(q), [q]);
  useEffect(() => {
    if (debounced !== q) setQuery({ q: debounced, page: '' });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debounced]);

  const page = Math.max(1, Number(query.page) || 1);
  const params = { q: query.q, ecosystem: query.ecosystem, classification: query.classification, direct: query.direct, sort: query.sort, page, page_size: 50 };
  const deps = useApi((s) => getDependencies(id, params, s), [id, query.q, query.ecosystem, query.classification, query.direct, query.sort, page]);
  const hasFilters = !!(query.q || query.ecosystem || query.classification || query.direct);

  return (
    <>
      <div class="toolbar" role="search" aria-label="Filter dependencies">
        <div class="field grow">
          <label for="dep-q">Search packages</label>
          <input id="dep-q" class="input mono" type="search" placeholder="Package name" value={text} onInput={(e) => setText((e.target as HTMLInputElement).value)} />
        </div>
        <div class="field">
          <label for="f-cls">Status</label>
          <select id="f-cls" class="select" value={query.classification ?? ''} onChange={(e) => setQuery({ classification: (e.target as HTMLSelectElement).value, page: '' })}>
            <option value="">All statuses</option>
            {CLASSIFICATIONS.map((c) => <option key={c} value={c}>{classMeta(c).label}</option>)}
          </select>
        </div>
        <div class="field">
          <label for="f-eco">Ecosystem</label>
          <select id="f-eco" class="select" value={query.ecosystem ?? ''} onChange={(e) => setQuery({ ecosystem: (e.target as HTMLSelectElement).value, page: '' })}>
            <option value="">All ecosystems</option>
            <option value="npm">npm</option>
            <option value="pypi">PyPI</option>
          </select>
        </div>
        <div class="field">
          <label for="f-dir">Scope</label>
          <select id="f-dir" class="select" value={query.direct ?? ''} onChange={(e) => setQuery({ direct: (e.target as HTMLSelectElement).value, page: '' })}>
            <option value="">Direct and transitive</option>
            <option value="true">Direct only</option>
            <option value="false">Transitive only</option>
          </select>
        </div>
      </div>
      {deps.error && <ErrorState error={deps.error} onRetry={deps.reload} />}
      {!deps.data && !deps.error && <Loading />}
      {deps.data && !disabled && (
        <div class="card card--flush" aria-busy={deps.loading} style={deps.loading ? { opacity: 0.7 } : undefined}>
          <DependencyTable rows={deps.data.items} total={deps.data.total} page={deps.data.page} pageSize={deps.data.page_size} hasFilters={hasFilters} />
        </div>
      )}
    </>
  );
}

function GraphTab({ id }: { id: string }) {
  const [cls, setCls] = useState('');
  const [View, setView] = useState<ComponentType<{ graph: ProjectGraph }> | null>(null);
  useEffect(() => {
    import('../components/GraphView').then((m) => setView(() => m.GraphView));
  }, []);
  const g = useApi((s) => getGraph(id, { classification: cls }, s), [id, cls]);
  return (
    <>
      <div class="toolbar">
        <div class="field">
          <label for="g-cls">Show status</label>
          <select id="g-cls" class="select" value={cls} onChange={(e) => setCls((e.target as HTMLSelectElement).value)}>
            <option value="">All statuses</option>
            {CLASSIFICATIONS.map((c) => <option key={c} value={c}>{classMeta(c).label}</option>)}
          </select>
        </div>
        <ul class="legend" aria-label="Status colours" style={{ paddingBottom: 10 }}>
          {CLASSIFICATIONS.map((c) => <li key={c} style={{ '--c': classMeta(c).color }}>{classMeta(c).label}</li>)}
        </ul>
      </div>
      {g.error && <ErrorState error={g.error} onRetry={g.reload} />}
      {!g.data && !g.error && <Loading label="Loading graph" />}
      {g.data && g.data.nodes.length === 0 && <div class="card"><Empty title="No graph to show">{cls ? 'No dependencies have this status. Choose another status.' : 'This scan has no dependency edges.'}</Empty></div>}
      {g.data && g.data.nodes.length > 0 && (View ? <View graph={g.data} /> : <Loading label="Loading graph view" />)}
      {g.data && g.data.nodes.length > 0 && (
        <p class="small muted">
          Node size shows blast radius: how many packages depend on it, directly or indirectly. Colour shows status. Transitive packages are expanded to depth {g.data.depth_limit}.
          {g.data.truncated && ' The graph was capped at the node limit, so some packages are not drawn.'}
          {' '}Select a node to open its package page.
        </p>
      )}
    </>
  );
}

function ScansTab({ p }: { p: ProjectDetail }) {
  if (!p.scans.length) return <div class="card"><Empty title="No scans yet">Rescan this project to create the first one.</Empty></div>;
  return (
    <div class="table-wrap" role="region" aria-label="Scans" tabIndex={0}>
      <table class="tbl">
        <thead><tr><th scope="col">Scan</th><th scope="col">Status</th><th scope="col">Started</th><th scope="col">Finished</th><th scope="col" class="num">Warnings</th></tr></thead>
        <tbody>
          {p.scans.map((s) => (
            <tr key={s.id}>
              <td><Link class="pkg link" href={`/scans/${s.id}`}>#{s.id}</Link></td>
              <td><ScanStatusChip status={s.status} /></td>
              <td title={s.created_at}>{relativeTime(s.started_at ?? s.created_at)}</td>
              <td title={s.finished_at ?? undefined}>{relativeTime(s.finished_at)}</td>
              <td class="num">{s.warnings.length}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
