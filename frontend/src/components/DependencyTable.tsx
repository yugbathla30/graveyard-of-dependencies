import type { DependencyRow } from '../api/types';
import { classMeta, fmtPercent, fmtVersion, relativeTime } from '../lib/format';
import { Link, navigate, packagePath, setQuery, useLocation } from '../lib/router';
import { Chip, ClassChip, Empty, Pager, ScoreBar } from './ui';
import { Icon } from './ui';

type SortKey = 'name' | 'dvi' | 'last_release' | 'blast_radius' | 'confidence';
const DESC_FIRST: SortKey[] = ['blast_radius'];

export function nextSort(current: string | undefined, key: SortKey): string {
  if (current === key) return `-${key}`;
  if (current === `-${key}`) return key;
  return DESC_FIRST.includes(key) ? `-${key}` : key;
}

const REASONS: Record<string, string> = {
  git: 'git dependency',
  url: 'URL dependency',
  path: 'local path dependency',
  workspace: 'workspace dependency',
  editable: 'editable install',
  invalid: 'invalid entry',
};

const COLS: { label: string; sort?: SortKey; num?: boolean }[] = [
  { label: 'Package', sort: 'name' },
  { label: 'Version' },
  { label: 'Latest' },
  { label: 'DVI', sort: 'dvi', num: true },
  { label: 'Status' },
  { label: 'Last release', sort: 'last_release' },
  { label: 'Blast radius', sort: 'blast_radius', num: true },
  { label: 'Vulnerabilities' },
  { label: 'Confidence', sort: 'confidence', num: true },
];

export function clearFilters() {
  setQuery({ q: '', ecosystem: '', classification: '', direct: '', page: '' });
}

export function DependencyTable({ rows, total, page, pageSize, hasFilters }: { rows: DependencyRow[]; total: number; page: number; pageSize: number; hasFilters?: boolean }) {
  const { query } = useLocation();
  const sort = query.sort;
  const active = sort?.replace(/^-/, '');

  if (!rows.length) {
    return hasFilters ? (
      <Empty
        title="No dependencies match these filters"
        action={
          <button class="btn btn--sm" type="button" onClick={clearFilters}>
            Clear filters
          </button>
        }
      >
        Try a different search term, or widen the status, ecosystem or direct/transitive filter.
      </Empty>
    ) : (
      <Empty title="No dependencies in this scan">The scan finished without finding any dependencies in the supported manifests.</Empty>
    );
  }

  return (
    <>
      <div class="table-wrap" tabIndex={0} role="region" aria-label="Dependencies">
        <table class="tbl">
          <thead>
            <tr>
              {COLS.map((c) => {
                const isActive = c.sort && active === c.sort;
                const dir = isActive ? (sort!.startsWith('-') ? 'descending' : 'ascending') : undefined;
                return (
                  <th key={c.label} scope="col" class={c.num ? 'num' : ''} aria-sort={dir}>
                    {c.sort ? (
                      <button class="th-btn" type="button" onClick={() => setQuery({ sort: nextSort(sort, c.sort!), page: '' })}>
                        {c.label}
                        {isActive && <Icon name={dir === 'ascending' ? 'up' : 'down'} size={14} />}
                      </button>
                    ) : (
                      c.label
                    )}
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <Row key={`${r.ecosystem}:${r.name}:${i}`} r={r} />
            ))}
          </tbody>
        </table>
      </div>
      <Pager page={page} pageSize={pageSize} total={total} noun="dependencies" />
    </>
  );
}

/** Without a lock file the version is an assumption, so say where it came from. */
function versionHint(r: DependencyRow): string | undefined {
  if (r.locked) return `From the lock file${r.constraint ? `. Constraint ${r.constraint}` : ''}`;
  if (r.locked === false) return `Newest version ${r.constraint ? `that ${r.constraint} allows` : 'published'} (no lock file)`;
  return r.constraint ? `Constraint ${r.constraint}` : undefined;
}

function Row({ r }: { r: DependencyRow }) {
  const skipped = !!r.skipped_reason;
  const href = r.package_id ? packagePath(r.package_id, r.resolved_version) : null;
  const go = (e: MouseEvent) => {
    if (!href || (e.target as HTMLElement).closest('a,button')) return;
    navigate(href);
  };
  return (
    <tr class={skipped ? 'is-skipped' : ''} onClick={go} style={href ? { cursor: 'pointer' } : undefined}>
      <td>
        <div class="cell-stack">
          {href && !skipped ? (
            <Link class="pkg link" href={href}>
              {r.name}
            </Link>
          ) : (
            <span class="pkg">{r.name}</span>
          )}
          <span class="chips">
            <span class="muted small">{r.ecosystem}</span>
            {r.dep_type !== 'prod' && <Chip tone="plain">{r.dep_type}</Chip>}
            {!r.direct && <Chip tone="plain">{`transitive, depth ${r.depth}`}</Chip>}
            {r.deprecated && <Chip tone="bad">Deprecated</Chip>}
            {r.archived && <Chip tone="warn">Repository archived</Chip>}
          </span>
        </div>
      </td>
      {skipped ? (
        <td colSpan={8}>{`Skipped: ${REASONS[r.skipped_reason!] ?? r.skipped_reason}`}</td>
      ) : (
        <>
          <td class="mono" title={versionHint(r)}>
            <div class="cell-stack">
              <span>{fmtVersion(r.resolved_version)}</span>
              {r.outdated === true && <span class="outdated">outdated</span>}
            </div>
          </td>
          <td class="mono">{fmtVersion(r.latest_version)}</td>
          <td class="num">
            {r.dvi === null || r.dvi === undefined ? (
              '—'
            ) : (
              <span class="dvi-cell">
                <ScoreBar value={r.dvi} />
                {r.dvi}
              </span>
            )}
          </td>
          <td>
            <ClassChip value={r.classification} />
          </td>
          <td title={r.last_release ?? undefined}>{relativeTime(r.last_release)}</td>
          <td class="num">{r.blast_radius}</td>
          <td>{r.vuln_count > 0 ? <Chip tone="hot">{`${r.vuln_count} ${r.vuln_count === 1 ? 'vulnerability' : 'vulnerabilities'}`}</Chip> : <span class="muted">None known</span>}</td>
          <td class="num" title={r.confidence === null ? 'No confidence value' : undefined}>
            {fmtPercent(r.confidence)}
          </td>
        </>
      )}
    </tr>
  );
}

export { classMeta };
