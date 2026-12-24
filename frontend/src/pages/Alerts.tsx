import { useState } from 'preact/hooks';
import { alertsChanged, getNotifications, markAllRead, markRead } from '../api/endpoints';
import { Empty, ErrorState, Inline, Loading, PageHead } from '../components/ui';
import { useApi, useTitle } from '../lib/hooks';
import { relativeTime } from '../lib/format';
import { Link, packagePath } from '../lib/router';

export const KIND_LABEL: Record<string, string> = {
  classification_drop: 'Status dropped',
  deprecated: 'Deprecated',
  archived: 'Repository archived',
  new_vulnerability: 'New vulnerability',
  deterioration: 'Maintenance trend',
};

export function Alerts() {
  useTitle('Alerts');
  const [unreadOnly, setUnreadOnly] = useState(false);
  const { data, error, loading, reload } = useApi((s) => getNotifications(unreadOnly, s), [unreadOnly]);
  const [err, setErr] = useState<string | null>(null);
  const items = data?.items ?? [];
  const unread = items.filter((i) => !i.read).length;

  const act = async (fn: () => Promise<unknown>) => {
    setErr(null);
    try {
      await fn();
      reload();
      alertsChanged();
    } catch (e) {
      setErr((e as Error).message);
    }
  };

  return (
    <div class="page" style={{ maxWidth: 860 }}>
      <PageHead
        title="Alerts"
        actions={
          <button class="btn" type="button" disabled={unread === 0} onClick={() => act(markAllRead)}>
            Mark all read
          </button>
        }
      >
        Changes found by monitoring: a status drop, a new vulnerability, a deprecation or an archived repository.
      </PageHead>
      <div class="chips" role="group" aria-label="Filter alerts">
        <button class="btn btn--sm" type="button" aria-pressed={!unreadOnly} style={!unreadOnly ? { borderColor: 'var(--ink)' } : undefined} onClick={() => setUnreadOnly(false)}>
          All alerts
        </button>
        <button class="btn btn--sm" type="button" aria-pressed={unreadOnly} style={unreadOnly ? { borderColor: 'var(--ink)' } : undefined} onClick={() => setUnreadOnly(true)}>
          Unread only
        </button>
      </div>
      {err && <p class="err" role="alert">{err}</p>}
      {error && <ErrorState error={error} onRetry={reload} />}
      {!data && loading && <Loading />}
      {data && items.length === 0 && (
        <div class="card">
          <Empty title={unreadOnly ? 'No unread alerts' : 'No alerts yet'}>
            Alerts appear after a monitored project is rescanned and something changed. Enable monitoring on a project page to start.
          </Empty>
        </div>
      )}
      {items.length > 0 && (
        <ul class="card card--flush list" style={{ padding: 0 }}>
          {items.map((a) => (
            <li key={a.id} style={{ padding: '16px 24px', opacity: a.read ? 0.65 : 1, alignItems: 'flex-start' }}>
              <div style={{ flex: '1 1 320px', minWidth: 0 }}>
                <div class="chips" style={{ marginBottom: 6 }}>
                  <span class="chip" style={{ '--c': a.read ? 'var(--muted)' : 'var(--c-critical)' }}>
                    {KIND_LABEL[a.kind] ?? a.kind}
                  </span>
                  <span class="small muted" title={a.created_at}>{relativeTime(a.created_at)}</span>
                  {a.read && <span class="small muted">Read</span>}
                </div>
                <p style={{ overflowWrap: 'anywhere' }}>
                  <Inline text={a.message} />
                </p>
                <p class="small" style={{ marginTop: 6 }}>
                  {a.project_id && <Link class="link" href={`/projects/${a.project_id}`}>View project</Link>}
                  {a.project_id && a.package_id ? <span class="muted"> · </span> : null}
                  {a.package_id && <Link class="link" href={packagePath(a.package_id, a.resolved_version)}>View package</Link>}
                </p>
              </div>
              {!a.read && (
                <button class="btn btn--sm" type="button" onClick={() => act(() => markRead(a.id))}>
                  Mark read
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
