import { useState } from 'preact/hooks';
import { getHealth } from '../api/endpoints';
import { getToken, setToken } from '../api/auth';
import { ErrorState, Loading, PageHead } from '../components/ui';
import { useApi, useTitle } from '../lib/hooks';

const yes = (ok: boolean, on: string, off: string) => (
  <span class="chip" style={{ '--c': ok ? 'var(--c-healthy)' : 'var(--c-at-risk)' }}>{ok ? on : off}</span>
);

export function Settings() {
  useTitle('Settings');
  const { data, error, reload } = useApi(() => getHealth(), []);
  const [val, setVal] = useState('');
  const [has, setHas] = useState(!!getToken());
  return (
    <div class="page" style={{ maxWidth: 860 }}>
      <PageHead title="Settings">Server status and the environment variables that control it. Settings are read when the server starts.</PageHead>

      <section class="card section" aria-labelledby="st-h">
        <h2 id="st-h">Server status</h2>
        {error && <ErrorState error={error} onRetry={reload} />}
        {!data && !error && <Loading />}
        {data && (
          <dl class="kv">
            <div><dt>Status</dt><dd>{yes(data.status === 'ok', 'OK', data.status)}</dd></div>
            <div><dt>Version</dt><dd>{data.version}</dd></div>
            <div><dt>Database</dt><dd>{yes(data.db === 'ok', 'Connected', 'Error')}</dd></div>
            <div><dt>GitHub token</dt><dd>{yes(data.github_token, 'Configured', 'Not configured')}</dd></div>
            <div><dt>Vulnerability lookup (OSV)</dt><dd>{yes(data.osv_enabled, 'Enabled', 'Disabled')}</dd></div>
          </dl>
        )}
      </section>

      <section class="card section" aria-labelledby="env-h">
        <h2 id="env-h">Configure the server</h2>
        <p style={{ color: 'var(--ink-2)' }}>Set these environment variables before starting the backend.</p>
        <dl class="section" style={{ gap: 16 }}>
          <div>
            <dt><code>GITHUB_TOKEN</code></dt>
            <dd class="muted">A personal access token with no scopes. Without it, repository data comes from unauthenticated GitHub calls, which allow 60 requests per hour, and transitive packages are scored without repository data.</dd>
          </div>
          <div>
            <dt><code>GRAVEYARD_API_TOKEN</code></dt>
            <dd class="muted">When set, every request except <code>/api/v1/health</code> must send <code>Authorization: Bearer &lt;token&gt;</code>. Enter the same value below.</dd>
          </div>
          <div>
            <dt><code>GRAVEYARD_OSV_ENABLED</code></dt>
            <dd class="muted">Set to <code>false</code> to skip vulnerability lookups. Security scores then have no data.</dd>
          </div>
        </dl>
        <pre class="mono small" style={{ margin: 0, padding: 16, background: 'var(--bg)', border: '1px solid var(--line)', borderRadius: 4, overflowX: 'auto' }}>{`export GITHUB_TOKEN=<your token>
export GRAVEYARD_API_TOKEN=<a long random string>`}</pre>
      </section>

      <section class="card section" aria-labelledby="tok-h">
        <h2 id="tok-h">API token for this browser</h2>
        <p style={{ color: 'var(--ink-2)' }}>
          {has ? 'A token is stored in this browser and sent with every request.' : 'Only needed when the server has an API token. It is stored in this browser and never shown again.'}
        </p>
        <form
          class="row"
          onSubmit={(e) => {
            e.preventDefault();
            if (!val.trim()) return;
            setToken(val.trim());
            setVal('');
            setHas(true);
          }}
        >
          <div class="field grow">
            <label for="api-token">API token</label>
            <input id="api-token" class="input mono" type="password" autoComplete="off" value={val} onInput={(e) => setVal((e.target as HTMLInputElement).value)} />
          </div>
          <button class="btn btn--primary" type="submit">Save token</button>
          <button class="btn" type="button" disabled={!has} onClick={() => { setToken(null); setHas(false); }}>Clear token</button>
        </form>
      </section>
    </div>
  );
}
