import { useState } from 'preact/hooks';
import { deleteProject, getProjects } from '../api/endpoints';
import type { ProjectOut } from '../api/types';
import { ConfirmDialog, ClassChip, Empty, ErrorState, Loading, PageHead, RiskBar, ScanStatusChip } from '../components/ui';
import { useApi, useTitle } from '../lib/hooks';
import { classify, relativeTime } from '../lib/format';
import { Link } from '../lib/router';
import { alertsChanged } from '../api/endpoints';

export function Projects() {
  useTitle('Projects');
  const { data, error, loading, reload } = useApi((s) => getProjects(s), []);
  const [del, setDel] = useState<ProjectOut | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const confirm = async () => {
    if (!del) return;
    setBusy(true);
    setErr(null);
    try {
      await deleteProject(del.id);
      setDel(null);
      reload();
      alertsChanged();
    } catch (e) {
      setErr((e as Error).message);
    }
    setBusy(false);
  };

  const items = data?.items ?? [];
  return (
    <div class="page">
      <PageHead
        title="Projects"
        actions={
          <Link class="btn btn--primary" href="/">
            Scan repository
          </Link>
        }
      >
        Every repository or manifest set you have scanned, with its latest result.
      </PageHead>
      {error && <ErrorState error={error} onRetry={reload} />}
      {!data && loading && <Loading />}
      {data && items.length === 0 && (
        <div class="card">
          <Empty
            title="No projects yet"
            action={
              <Link class="btn btn--primary" href="/">
                Scan repository
              </Link>
            }
          >
            Scan a GitHub repository or upload a manifest to create your first project.
          </Empty>
        </div>
      )}
      {items.length > 0 && (
        <div class="table-wrap" role="region" aria-label="Projects" tabIndex={0}>
          <table class="tbl">
            <thead>
              <tr>
                <th scope="col">Project</th>
                <th scope="col" class="num">DVI</th>
                <th scope="col">Status</th>
                <th scope="col" style={{ minWidth: 180 }}>Dependencies</th>
                <th scope="col">Last scan</th>
                <th scope="col">Monitoring</th>
                <th scope="col"><span class="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {items.map((p) => {
                const dvi = p.summary.overall_dvi;
                return (
                  <tr key={p.id}>
                    <td>
                      <div class="cell-stack">
                        <Link class="pkg link" href={`/projects/${p.id}`}>
                          {p.name}
                        </Link>
                        <span class="small muted">{p.source_type === 'github' ? 'GitHub' : 'Uploaded manifests'}</span>
                      </div>
                    </td>
                    <td class="num">{dvi === null || dvi === undefined ? '—' : Math.round(dvi)}</td>
                    <td>
                      <ClassChip value={dvi === null || dvi === undefined ? null : classify(dvi)} />
                    </td>
                    <td>
                      <div class="cell-stack" style={{ width: 180 }}>
                        <span class="mono small">{p.summary.total}</span>
                        <div style={{ width: '100%' }}>
                          <RiskBar counts={p.summary.counts} legend={false} small />
                        </div>
                      </div>
                    </td>
                    <td>
                      {p.last_scan ? (
                        <div class="cell-stack">
                          <Link class="link" href={`/scans/${p.last_scan.id}`}>
                            {relativeTime(p.last_scan.finished_at ?? p.last_scan.created_at)}
                          </Link>
                          {p.last_scan.status !== 'completed' && <ScanStatusChip status={p.last_scan.status} />}
                        </div>
                      ) : (
                        <span class="muted">Never</span>
                      )}
                    </td>
                    <td>
                      {p.monitor_enabled ? <span class="chip" style={{ '--c': 'var(--c-stable)' }}>{`Every ${p.monitor_interval_hours} h`}</span> : <span class="muted">Off</span>}
                    </td>
                    <td style={{ textAlign: 'right' }}>
                      <button class="btn btn--sm" type="button" aria-label={`Delete project ${p.name}`} onClick={() => { setErr(null); setDel(p); }}>
                        Delete project
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {del && (
        <ConfirmDialog title={`Delete ${del.name}?`} confirmLabel="Delete project" onConfirm={confirm} onCancel={() => setDel(null)} busy={busy} error={err}>
          This removes the project with its scans, dependency lists and alerts. Package scores stay in the graveyard. You cannot undo this.
        </ConfirmDialog>
      )}
    </div>
  );
}
