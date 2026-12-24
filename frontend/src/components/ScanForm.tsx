import { useRef, useState } from 'preact/hooks';
import { api, ApiError } from '../api/client';
import type { ScanAccepted } from '../api/types';
import { navigate } from '../lib/router';
import { isLockName, MAX_FILES, validateFiles, validateRepoInput } from '../lib/validate';

export const EXAMPLE_REPO = 'expressjs/express';

export function ScanForm({ showExample = false }: { showExample?: boolean }) {
  const [repo, setRepo] = useState('');
  const [repoErr, setRepoErr] = useState<string | null>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [fileErrs, setFileErrs] = useState<string[]>([]);
  const [uploadErr, setUploadErr] = useState<string | null>(null);
  const [busy, setBusy] = useState<'repo' | 'files' | null>(null);
  const [over, setOver] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);

  async function submitRepo(e: Event) {
    e.preventDefault();
    const v = validateRepoInput(repo);
    if (!v.ok) {
      setRepoErr(v.error);
      return;
    }
    setRepoErr(null);
    setBusy('repo');
    try {
      const r = await api.post<ScanAccepted>('/projects/scan', { repo_url: v.value });
      navigate(`/scans/${r.scan_id}`);
    } catch (err) {
      setRepoErr(err instanceof ApiError ? err.detail : 'The scan could not be started.');
      setBusy(null);
    }
  }

  function addFiles(list: FileList | File[] | null | undefined) {
    const incoming = Array.from(list ?? []);
    if (!incoming.length) return;
    const r = validateFiles(files, incoming);
    setFiles([...files, ...r.accepted]);
    setFileErrs(r.errors);
    setUploadErr(null);
  }

  async function upload() {
    if (!files.length) return;
    setBusy('files');
    setUploadErr(null);
    try {
      const r = await api.upload<ScanAccepted>('/projects/scan', files);
      navigate(`/scans/${r.scan_id}`);
    } catch (err) {
      setUploadErr(err instanceof ApiError ? err.detail : 'The upload failed.');
      setBusy(null);
    }
  }

  const onlyLocks = files.every((f) => isLockName(f.name));

  return (
    <div class="scanbox">
      <form onSubmit={submitRepo} noValidate>
        <div class="row">
          <div class="field grow">
            <label for="repo-input">GitHub repository</label>
            <input
              id="repo-input"
              class="input mono"
              type="text"
              inputMode="url"
              autoComplete="off"
              spellcheck={false}
              placeholder="https://github.com/owner/name or owner/name"
              value={repo}
              aria-invalid={repoErr ? 'true' : undefined}
              aria-describedby={repoErr ? 'repo-err' : 'repo-hint'}
              onInput={(e) => {
                setRepo((e.target as HTMLInputElement).value);
                if (repoErr) setRepoErr(null);
              }}
            />
          </div>
          <button class="btn btn--primary" type="submit" disabled={busy !== null} aria-busy={busy === 'repo'}>
            Scan repository
          </button>
        </div>
        <div aria-live="polite" style={{ marginTop: 8 }}>
          {repoErr ? (
            <p class="err" id="repo-err">
              {repoErr}
            </p>
          ) : (
            <p class="hint" id="repo-hint">
              Public repositories only. Manifests are read, never run or installed.
              {showExample && (
                <>
                  {' '}
                  <button class="btn btn--sm" type="button" style={{ marginLeft: 8 }} onClick={() => { setRepo(EXAMPLE_REPO); setRepoErr(null); }}>
                    {`Use ${EXAMPLE_REPO} as an example`}
                  </button>
                </>
              )}
            </p>
          )}
        </div>
      </form>

      <div class="or">or upload manifests</div>

      <div
        data-testid="dropzone"
        data-over={over ? 'true' : 'false'}
        class="dropzone"
        onDragOver={(e) => {
          e.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setOver(false);
          addFiles(e.dataTransfer?.files);
        }}
        onClick={() => fileInput.current?.click()}
      >
        <input
          ref={fileInput}
          class="sr-only"
          type="file"
          multiple
          tabIndex={-1}
          aria-label="Choose manifest files"
          accept=".json,.toml,.txt,.lock,.yaml"
          onClick={(e) => e.stopPropagation()}
          onChange={(e) => {
            const el = e.target as HTMLInputElement;
            addFiles(el.files);
            el.value = '';
          }}
        />
        <button class="btn" type="button" onClick={(e) => { e.stopPropagation(); fileInput.current?.click(); }}>
          Choose manifest files
        </button>
        <span class="hint">
          Drop package.json, pyproject.toml or requirements*.txt here. Add the lock file (package-lock.json, yarn.lock, pnpm-lock.yaml, bun.lock, poetry.lock, uv.lock) to check the versions you really have installed. Up to {MAX_FILES} files.
        </span>
      </div>

      {fileErrs.length > 0 && (
        <ul class="bullets" aria-live="polite">
          {fileErrs.map((m, i) => (
            <li key={i} class="err">
              {m}
            </li>
          ))}
        </ul>
      )}
      {files.length > 0 && (
        <ul class="files">
          {files.map((f, i) => (
            <li key={`${f.name}:${f.size}:${i}`}>
              <span class="mono">{f.name}</span>
              <button class="btn btn--sm" type="button" aria-label={`Remove ${f.name}`} onClick={() => setFiles(files.filter((_, j) => j !== i))}>
                Remove
              </button>
            </li>
          ))}
        </ul>
      )}
      {files.length > 0 && onlyLocks && <p class="hint">A lock file lists every installed package but not which ones you chose. Add the matching package.json or pyproject.toml too.</p>}
      {uploadErr && <p class="err">{uploadErr}</p>}
      <div>
        <button class="btn" type="button" disabled={!files.length || onlyLocks || busy !== null} aria-busy={busy === 'files'} onClick={upload}>
          Upload manifests
        </button>
      </div>
    </div>
  );
}
