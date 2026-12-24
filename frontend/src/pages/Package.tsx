import { getAlternatives, getPackage, getPackageHistory } from '../api/endpoints';
import type { Finding, PackageDetail, Severity, SourceRef } from '../api/types';
import { LineChart, ReleaseTimeline } from '../components/charts';
import { ScoreBreakdown } from '../components/ScoreBreakdown';
import { Chip, ClassChip, Empty, ErrorState, Loading, ModelChangeNote, Ring } from '../components/ui';
import { useApi, useTitle } from '../lib/hooks';
import { classMeta, confidenceLabel, fmtCompact, fmtDate, fmtNum, fmtVersion, relativeTime } from '../lib/format';
import { Link, packagePath, useLocation } from '../lib/router';

const SOURCE_NAME: Record<string, string> = { npm: 'npm registry', pypi: 'PyPI', github: 'GitHub', osv: 'OSV' };
const SEV_TONE: Record<Severity, 'bad' | 'hot' | 'warn' | 'plain'> = { critical: 'bad', high: 'hot', moderate: 'warn', low: 'plain', unknown: 'plain' };
const LEVEL_TEXT: Record<string, string> = {
  none: 'No deterioration found',
  low: 'Low deterioration',
  moderate: 'Moderate deterioration',
  high: 'High deterioration',
  unknown: 'Not enough activity data to assess a trend',
};

export function PackagePage({ id }: { id: string }) {
  const { version } = useLocation().query;
  const pkg = useApi((s) => getPackage(id, version, s), [id, version]);
  const hist = useApi((s) => getPackageHistory(id, s), [id]);
  useTitle(pkg.data?.name ?? 'Package');
  if (pkg.error) return <div class="page"><ErrorState error={pkg.error} onRetry={pkg.reload} /></div>;
  if (!pkg.data) return <div class="page"><Loading /></div>;
  const p = pkg.data;
  const h = p.health;
  const det = h?.deterioration;
  const older = !!p.assessed_version && p.assessed_version !== p.latest_version;
  const dates = p.signals.release_dates ?? [];
  const points = (hist.data?.items ?? []).map((x) => ({ t: Date.parse(x.observed_at), y: x.dvi, label: `${fmtDate(x.observed_at)}: DVI ${x.dvi}, ${classMeta(x.classification).label}` }));

  return (
    <div class="page">
      <section class="card" aria-labelledby="pk-h">
        <div style={{ display: 'flex', gap: 24, flexWrap: 'wrap', alignItems: 'center' }}>
          <Ring value={h?.dvi ?? null} size={104} classification={h?.classification} />
          <div class="section" style={{ gap: 8, flex: '1 1 300px', minWidth: 0 }}>
            <div class="crumb"><Link class="link" href="/graveyard">Graveyard</Link></div>
            <h1 id="pk-h" class="mono" style={{ overflowWrap: 'anywhere', fontWeight: 600 }}>{p.name}</h1>
            <div class="chips">
              <ClassChip value={h?.classification ?? null} />
              {h && <Chip tone="plain">{`Confidence ${h.confidence_label} (${h.confidence}%)`}</Chip>}
              <Chip tone="plain">{p.ecosystem === 'npm' ? 'npm' : 'PyPI'}</Chip>
              {p.signals.deprecated && <Chip tone="bad">Deprecated</Chip>}
              {p.signals.repo_status === 'archived' && <Chip tone="warn">Repository archived</Chip>}
            </div>
            {p.description && <p style={{ color: 'var(--ink-2)', maxWidth: '70ch' }}>{p.description}</p>}
            <p class="small muted">
              <span class="mono">{fmtVersion(p.latest_version)}</span> latest
              {p.registry_url && <> · <a class="link" href={p.registry_url} target="_blank" rel="noopener noreferrer">{p.ecosystem === 'npm' ? 'npm page' : 'PyPI page'}</a></>}
              {p.repo_url && <> · <a class="link" href={p.repo_url} target="_blank" rel="noopener noreferrer">Repository</a></>}
              {' · '}Evaluated {relativeTime(p.fetched_at)}
            </p>
          </div>
        </div>
      </section>

      {older && (
        <div class="notice" role="note">
          This is the health of <span class="mono">{fmtVersion(p.assessed_version)}</span>, the version your project uses.{' '}
          <Link class="link" href={packagePath(p.id)}>See the latest version, {fmtVersion(p.latest_version)}</Link>
        </div>
      )}

      {!h ? (
        <div class="card"><Empty title="No health score yet">This package has been seen but not scored. Run a check from the Check a package page to score it.</Empty></div>
      ) : (
        <div class="split--wide split">
          <section class="card" aria-labelledby="why-h">
            <div class="card__head">
              <h2 id="why-h">Why this score</h2>
              <span class="small muted">Model {h.model_version}</span>
            </div>
            <p class="small muted" style={{ marginBottom: 16 }}>
              The DVI is a weighted average of seven components. A component with no data is left out and the remaining weights are rescaled, which lowers confidence.
            </p>
            <ScoreBreakdown components={h.components} caps={h.caps} />
          </section>
          <div class="section">
            <section class="card" aria-labelledby="det-h">
              <div class="card__head">
                <h2 id="det-h">Maintenance trend</h2>
                <Chip tone={det?.level === 'high' ? 'hot' : det?.level === 'moderate' ? 'warn' : 'plain'}>{LEVEL_TEXT[det?.level ?? 'unknown']}</Chip>
              </div>
              <Findings items={det?.findings ?? []} empty={det?.level === 'unknown' ? 'There is too little release and commit data to compare recent activity with the past.' : 'No signs that maintenance is slowing down.'} />
            </section>
            <section class="card" aria-labelledby="ev-h">
              <div class="card__head"><h2 id="ev-h">Evidence maintenance has ended</h2></div>
              <Findings items={det?.abandonment_evidence ?? []} empty="No explicit evidence. The package is not marked deprecated and its repository is not archived." />
              {p.signals.deprecation_message && <p class="small muted" style={{ marginTop: 12 }}>Deprecation message: {p.signals.deprecation_message}</p>}
            </section>
          </div>
        </div>
      )}

      <section class="card card--flush" aria-labelledby="vul-h">
        <div class="card__head">
          <h2 id="vul-h">Vulnerabilities</h2>
          <span class="small muted">{p.signals.vulns_checked === false ? 'Not checked' : `${p.vulnerabilities.length} known for ${p.assessed_version ? fmtVersion(p.assessed_version) : 'the version evaluated'}`}</span>
        </div>
        {p.vulnerabilities.length === 0 ? (
          <div class="empty" style={{ paddingTop: 8 }}>
            <p>{p.signals.vulns_checked === false ? 'The vulnerability lookup did not run for this package, so the security score has no data.' : 'No known advisories in OSV for this version.'}</p>
          </div>
        ) : (
          <div class="table-wrap" role="region" aria-label="Vulnerabilities" tabIndex={0}>
            <table class="tbl">
              <thead><tr><th scope="col">Severity</th><th scope="col">Advisory</th><th scope="col">Summary</th><th scope="col">Fixed in</th></tr></thead>
              <tbody>
                {p.vulnerabilities.map((v) => (
                  <tr key={v.id}>
                    <td><Chip tone={SEV_TONE[v.severity] ?? 'plain'}>{v.severity[0].toUpperCase() + v.severity.slice(1)}</Chip></td>
                    <td class="mono">{v.url ? <a class="link" href={v.url} target="_blank" rel="noopener noreferrer">{v.id}</a> : v.id}</td>
                    <td class="wrap">{v.summary || <span class="muted">No summary</span>}</td>
                    <td class="mono">{v.fixed_in ? fmtVersion(v.fixed_in) : <span class="muted" style={{ fontFamily: 'var(--sans)' }}>No fix known</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <div class="split">
        <section class="card" aria-labelledby="rel-h">
          <div class="card__head">
            <h2 id="rel-h">Release timeline</h2>
            {dates.length > 0 && <span class="small muted mono">{dates.length} stable releases</span>}
          </div>
          {dates.length ? <ReleaseTimeline dates={dates} /> : <p class="muted">No release dates were observed.</p>}
        </section>
        <section class="card" aria-labelledby="dh-h">
          <div class="card__head">
            <h2 id="dh-h">DVI history</h2>
            {points.length > 0 && <span class="small muted">Latest version</span>}
          </div>
          {points.length >= 2 ? <LineChart ariaLabel={`DVI history, ${points.length} observations`} points={points} height={150} /> : <p class="muted">{points.length === 1 ? 'One observation so far. History builds with each scan.' : 'No history yet.'}</p>}
          <ModelChangeNote versions={(hist.data?.items ?? []).map((x) => x.model_version)} subject="the package" />
        </section>
      </div>

      <section class="card" aria-labelledby="kf-h">
        <div class="card__head"><h2 id="kf-h">Key facts</h2></div>
        <Facts p={p} />
      </section>

      <section class="card" aria-labelledby="ub-h">
        <div class="card__head"><h2 id="ub-h">Used by</h2></div>
        {p.used_by.length === 0 ? (
          <p class="muted">None of your projects use this package.</p>
        ) : (
          <ul class="chips">
            {p.used_by.map((u) => <li key={u.project_id}><Link class="chip chip--plain" href={`/projects/${u.project_id}`}>{u.resolved_version ? `${u.name} (${fmtVersion(u.resolved_version)}${u.dvi != null ? `, DVI ${u.dvi}` : ''})` : u.name}</Link></li>)}
          </ul>
        )}
      </section>

      <Alternatives id={id} />
    </div>
  );
}

function Findings({ items, empty }: { items: Finding[]; empty: string }) {
  if (!items.length) return <p class="muted">{empty}</p>;
  return (
    <ul class="parts">
      {items.map((f, i) => (
        <li class="part" key={`${f.code}${i}`} style={{ gap: 4 }}>
          <div class="part__head">
            <span class="mono small">{f.code.replace(/_/g, ' ')}</span>
            <span class="small muted">Severity {f.severity} of 3</span>
          </div>
          <p>{f.message}</p>
        </li>
      ))}
    </ul>
  );
}

function Facts({ p }: { p: PackageDetail }) {
  const s = p.signals;
  const src = s.sources ?? {};
  const last = (s.release_dates ?? []).slice().sort().pop() ?? null;
  const reg = src.registry;
  const repo = src.repository;
  const items: { label: string; value: string | null; from?: SourceRef; at?: string | null }[] = [
    { label: 'Latest version', value: p.latest_version ? fmtVersion(p.latest_version) : null, from: reg },
    { label: 'Last release', value: last ? `${fmtDate(last)} (${relativeTime(last)})` : null, from: reg },
    { label: 'Last commit', value: s.last_commit ? `${fmtDate(s.last_commit)} (${relativeTime(s.last_commit)})` : null, from: repo },
    ...(s.last_human_commit && s.last_commit && fmtDate(s.last_human_commit) !== fmtDate(s.last_commit)
      ? [{ label: 'Last commit by a person', value: `${fmtDate(s.last_human_commit)} (${relativeTime(s.last_human_commit)})`, from: repo }]
      : []),
    { label: 'Contributors', value: s.contributors_count != null ? fmtNum(s.contributors_count) : null, from: repo },
    ...(s.open_issues == null && s.open_items != null
      ? [{ label: 'Open issues and pull requests', value: fmtNum(s.open_items), from: repo }]
      : [
          { label: 'Open issues', value: s.open_issues != null ? fmtNum(s.open_issues) : null, from: repo },
          { label: 'Open pull requests', value: s.open_prs != null ? fmtNum(s.open_prs) : null, from: repo },
        ]),
    { label: 'Stars', value: s.stars != null ? fmtCompact(s.stars) : null, from: repo },
    { label: 'License', value: p.license ?? s.license ?? null, from: reg },
  ];
  return (
    <dl class="kv">
      {items.map((i) => (
        <div key={i.label}>
          <dt>{i.label}</dt>
          <dd>{i.value ?? <span class="muted" style={{ fontFamily: 'var(--sans)', fontWeight: 400 }}>Not observed</span>}</dd>
          <span class="src">
            {i.from ? (
              <>
                Source:{' '}
                {i.from.url ? <a class="link" href={i.from.url} target="_blank" rel="noopener noreferrer">{SOURCE_NAME[i.from.source] ?? i.from.source}</a> : SOURCE_NAME[i.from.source] ?? i.from.source}
                {' · '}fetched {relativeTime(i.from.fetched_at)}
              </>
            ) : (
              'No source recorded'
            )}
          </span>
        </div>
      ))}
    </dl>
  );
}

function Alternatives({ id }: { id: string }) {
  const alt = useApi((s) => getAlternatives(id, s), [id]);
  return (
    <section class="card" aria-labelledby="alt-h">
      <div class="card__head">
        <h2 id="alt-h">Alternatives</h2>
        <span class="small muted">Potential alternatives, not drop-in replacements</span>
      </div>
      {alt.error && <ErrorState error={alt.error} onRetry={alt.reload} />}
      {!alt.data && !alt.error && <Loading label="Looking for alternatives" />}
      {alt.data && alt.data.items.length === 0 && <Empty title="No credible alternative found">The curated replacement list and registry search turned up nothing that is both similar and healthier than this package.</Empty>}
      {alt.data && alt.data.items.length > 0 && (
        <>
          {alt.data.note && <p class="small muted" style={{ marginBottom: 20 }}>{alt.data.note}</p>}
          <ul class="list">
            {alt.data.items.map((a) => (
              <li key={`${a.ecosystem}:${a.name}`} style={{ alignItems: 'flex-start' }}>
                <div class="section" style={{ gap: 8, flex: '1 1 340px', minWidth: 0 }}>
                  <div class="chips">
                    {a.package_id ? <Link class="pkg link" href={`/packages/${a.package_id}`}>{a.name}</Link> : <span class="pkg">{a.name}</span>}
                    <span class="mono small muted">{fmtVersion(a.latest_version)}</span>
                    {a.curated && <Chip tone="plain">Curated</Chip>}
                  </div>
                  <ul class="bullets">{a.evidence.map((e, i) => <li key={i}>{e}</li>)}</ul>
                  {a.migration_note && <p class="small">Migration note: {a.migration_note}</p>}
                  <p class="small muted">Potential alternative, not a drop-in replacement. Check its API before you switch.</p>
                </div>
                <div class="chips">
                  <ClassChip value={a.classification} />
                  <span class="mono">{a.dvi ?? '—'}</span>
                </div>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

export { confidenceLabel };
