import { useEffect, useState } from 'preact/hooks';
import { rescanProject, getScan } from '../api/endpoints';
import { ScanProgress } from '../components/ScanProgress';
import { ErrorState, Loading, PageHead, ScanStatusChip } from '../components/ui';
import { isTerminalScan, usePolling, useTitle } from '../lib/hooks';
import { relativeTime } from '../lib/format';
import { Link, navigate } from '../lib/router';

export function ScanPage({ id }: { id: string }) {
  useTitle(`Scan ${id}`);
  const { data: scan, error } = usePolling(() => getScan(id), (d) => isTerminalScan(d.status));
  const [retryErr, setRetryErr] = useState<string | null>(null);

  useEffect(() => {
    if (scan && (scan.status === 'completed' || scan.status === 'partially_completed')) navigate(`/projects/${scan.project_id}`, { replace: true });
  }, [scan?.status]);

  const retry = async () => {
    if (!scan) return;
    setRetryErr(null);
    try {
      const r = await rescanProject(scan.project_id);
      navigate(`/scans/${r.scan_id}`);
    } catch (e) {
      setRetryErr((e as Error).message);
    }
  };

  if (!scan) return <div class="page">{error ? <ErrorState error={error} /> : <Loading label="Starting scan" />}</div>;
  const done = scan.status === 'completed' || scan.status === 'partially_completed';
  return (
    <div class="page" style={{ maxWidth: 760 }}>
      <PageHead
        crumb={<Link class="link" href="/projects">Projects</Link>}
        title={scan.status === 'failed' ? 'Scan failed' : done ? 'Scan finished' : 'Scanning dependencies'}
        actions={<ScanStatusChip status={scan.status} />}
      >
        {done
          ? 'Opening the project.'
          : scan.status === 'failed'
            ? 'Nothing usable came out of this scan.'
            : scan.status === 'queued'
              ? 'Queued. The scan starts as soon as a worker is free.'
              : `Started ${relativeTime(scan.started_at ?? scan.created_at)}. This page updates on its own.`}
      </PageHead>
      {error && <div class="notice" role="status">Lost contact with the API: {error.message}. Retrying.</div>}
      <section class="card">
        <ScanProgress scan={scan} onRetry={retry} />
        {retryErr && <p class="err" style={{ marginTop: 12 }}>{retryErr}</p>}
      </section>
      {scan.manifests?.length > 0 && (
        <section class="card">
          <div class="card__head"><h2>Manifests found</h2></div>
          <ul class="bullets">
            {scan.manifests.map((m) => (
              <li key={m.path}>
                <span class="mono">{m.path}</span>
                <span class="small muted">
                  {m.error
                    ? ` · ${m.error}`
                    : ` · ${m.dependencies} ${m.dependencies === 1 ? 'dependency' : 'dependencies'}${m.lock ? `, versions from ${m.lock}` : ''}`}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
