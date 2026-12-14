import { useState } from 'preact/hooks';
import { checkPackage } from '../api/endpoints';
import { ApiError } from '../api/client';
import { PageHead } from '../components/ui';
import { useTitle } from '../lib/hooks';
import { navigate } from '../lib/router';

const NAME_RE = /^[@A-Za-z0-9][A-Za-z0-9._~/-]*$/;

export function Check() {
  useTitle('Check a package');
  const [eco, setEco] = useState('npm');
  const [name, setName] = useState('');
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: Event) => {
    e.preventDefault();
    const n = name.trim();
    if (!n) return setErr('Enter a package name.');
    if (!NAME_RE.test(n) || n.length > 214) return setErr('That is not a valid package name. Use letters, digits, dots, dashes, underscores or a scope such as @types/node.');
    setErr(null);
    setBusy(true);
    try {
      const pkg = await checkPackage(eco, n);
      navigate(`/packages/${pkg.id}`);
    } catch (ex) {
      const a = ex as ApiError;
      setErr(a.status === 404 ? `No package named ${n} was found on ${eco === 'npm' ? 'npm' : 'PyPI'}.` : a.message);
      setBusy(false);
    }
  };

  return (
    <div class="page" style={{ maxWidth: 760 }}>
      <PageHead title="Check a package">Look up one package before you adopt it. The check reads the registry, the source repository and known advisories, then scores it with the same model as a full scan.</PageHead>
      <form class="card section" onSubmit={submit} noValidate>
        <div class="row">
          <div class="field" style={{ flex: '0 0 140px' }}>
            <label for="eco">Ecosystem</label>
            <select id="eco" class="select" value={eco} onChange={(e) => setEco((e.target as HTMLSelectElement).value)}>
              <option value="npm">npm</option>
              <option value="pypi">PyPI</option>
            </select>
          </div>
          <div class="field grow">
            <label for="pkg">Package name</label>
            <input
              id="pkg"
              class="input mono"
              type="text"
              value={name}
              autoComplete="off"
              spellcheck={false}
              placeholder={eco === 'npm' ? 'express or @scope/name' : 'requests'}
              aria-invalid={err ? 'true' : undefined}
              aria-describedby="chk-msg"
              onInput={(e) => { setName((e.target as HTMLInputElement).value); setErr(null); }}
            />
          </div>
          <button class="btn btn--primary" type="submit" disabled={busy} aria-busy={busy}>
            Check package
          </button>
        </div>
        <div id="chk-msg" aria-live="polite">
          {err ? <p class="err">{err}</p> : busy ? <p class="muted" role="status">Fetching registry, repository and advisory data. This can take up to 30 seconds.</p> : <p class="hint">The result opens the package page with the full score breakdown.</p>}
        </div>
      </form>
    </div>
  );
}
