import { useEffect, useState } from 'preact/hooks';
import { getPackages } from '../api/endpoints';
import { Chip, ClassChip, Empty, ErrorState, Loading, PageHead, Pager, ScoreBar } from '../components/ui';
import { useApi, useDebounced, useTitle } from '../lib/hooks';
import { CLASSIFICATIONS, classMeta, fmtPercent, fmtVersion, relativeTime } from '../lib/format';
import { Link, setQuery, useLocation } from '../lib/router';

const SORTS: [string, string][] = [
  ['dvi', 'Lowest DVI first'],
  ['-dvi', 'Highest DVI first'],
  ['name', 'Name, A to Z'],
  ['last_release', 'Release date'],
];

export function Graveyard() {
  useTitle('Graveyard');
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
  const sort = query.sort || 'dvi';
  const { data, error, loading, reload } = useApi(
    (s) => getPackages({ q: query.q, ecosystem: query.ecosystem, classification: query.classification, deprecated: query.deprecated, sort, page, page_size: 50 }, s),
    [query.q, query.ecosystem, query.classification, query.deprecated, sort, page],
  );
  const hasFilters = !!(query.q || query.ecosystem || query.classification || query.deprecated);
  const onSel = (key: string) => (e: Event) => setQuery({ [key]: (e.target as HTMLSelectElement).value, page: '' });

  return (
    <div class="page">
      <PageHead title="Graveyard">
        Every package the scanner has evaluated, ranked by Dependency Vitality Index. A score summarises observed release, commit, contributor, issue and advisory data, and each row lists the evidence behind it. A low score is a maintenance signal, not a verdict on the project.
      </PageHead>
      <div class="toolbar" role="search" aria-label="Filter packages">
        <div class="field grow">
          <label for="g-q">Search packages</label>
          <input id="g-q" class="input mono" type="search" placeholder="Package name" value={text} onInput={(e) => setText((e.target as HTMLInputElement).value)} />
        </div>
        <div class="field">
          <label for="g-cls">Status</label>
          <select id="g-cls" class="select" value={query.classification ?? ''} onChange={onSel('classification')}>
            <option value="">All statuses</option>
            {CLASSIFICATIONS.map((c) => <option key={c} value={c}>{classMeta(c).label}</option>)}
          </select>
        </div>
        <div class="field">
          <label for="g-eco">Ecosystem</label>
          <select id="g-eco" class="select" value={query.ecosystem ?? ''} onChange={onSel('ecosystem')}>
            <option value="">All ecosystems</option>
            <option value="npm">npm</option>
            <option value="pypi">PyPI</option>
          </select>
        </div>
        <div class="field">
          <label for="g-dep">Deprecation</label>
          <select id="g-dep" class="select" value={query.deprecated ?? ''} onChange={onSel('deprecated')}>
            <option value="">Any</option>
            <option value="true">Deprecated only</option>
            <option value="false">Not deprecated</option>
          </select>
        </div>
        <div class="field">
          <label for="g-sort">Sort by</label>
          <select id="g-sort" class="select" value={sort} onChange={onSel('sort')}>
            {SORTS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        </div>
      </div>
      {error && <ErrorState error={error} onRetry={reload} />}
      {!data && loading && <Loading />}
      {data && data.items.length === 0 && (
        <div class="card">
          {hasFilters ? (
            <Empty title="No packages match these filters" action={<button class="btn btn--sm" type="button" onClick={() => setQuery({ q: '', ecosystem: '', classification: '', deprecated: '', page: '' })}>Clear filters</button>}>
              Try a different name or status.
            </Empty>
          ) : (
            <Empty title="No packages evaluated yet" action={<Link class="btn btn--primary" href="/">Scan repository</Link>}>
              Packages appear here after a scan or a package check.
            </Empty>
          )}
        </div>
      )}
      {data && data.items.length > 0 && (
        <div class="card card--flush" aria-busy={loading} style={loading ? { opacity: 0.7 } : undefined}>
          <div class="table-wrap" role="region" aria-label="Packages" tabIndex={0}>
            <table class="tbl">
              <thead>
                <tr>
                  <th scope="col">Package</th>
                  <th scope="col" class="num">DVI</th>
                  <th scope="col">Status</th>
                  <th scope="col">Evidence</th>
                  <th scope="col">Last release</th>
                  <th scope="col" class="num">Confidence</th>
                  <th scope="col">Evaluated</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((r) => (
                  <tr key={r.id}>
                    <td>
                      <div class="cell-stack">
                        <Link class="pkg link" href={`/packages/${r.id}`}>{r.name}</Link>
                        <span class="small muted">{r.ecosystem === 'npm' ? 'npm' : 'PyPI'} · <span class="mono">{fmtVersion(r.latest_version)}</span></span>
                      </div>
                    </td>
                    <td class="num">{r.dvi === null ? '—' : <span class="dvi-cell"><ScoreBar value={r.dvi} />{r.dvi}</span>}</td>
                    <td><ClassChip value={r.classification} /></td>
                    <td class="wrap">
                      <span class="chips">
                        {r.deprecated && <Chip tone="bad">Deprecated</Chip>}
                        {r.archived && <Chip tone="warn">Repository archived</Chip>}
                        {r.vuln_count > 0 && <Chip tone="hot">{`${r.vuln_count} ${r.vuln_count === 1 ? 'vulnerability' : 'vulnerabilities'}`}</Chip>}
                        {(r.deterioration_level === 'moderate' || r.deterioration_level === 'high') && <Chip tone={r.deterioration_level === 'high' ? 'hot' : 'warn'}>{`${r.deterioration_level === 'high' ? 'High' : 'Moderate'} deterioration`}</Chip>}
                        {!r.deprecated && !r.archived && r.vuln_count === 0 && r.deterioration_level !== 'moderate' && r.deterioration_level !== 'high' && <span class="muted small">None recorded</span>}
                      </span>
                    </td>
                    <td title={r.last_release ?? undefined}>{relativeTime(r.last_release)}</td>
                    <td class="num">{fmtPercent(r.confidence)}</td>
                    <td title={r.fetched_at ?? undefined}>{relativeTime(r.fetched_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pager page={data.page} pageSize={data.page_size} total={data.total} noun="packages" />
        </div>
      )}
    </div>
  );
}
