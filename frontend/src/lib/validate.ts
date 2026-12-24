export const MAX_FILE_BYTES = 1_000_000;
export const MAX_LOCK_BYTES = 5_000_000;
export const MAX_FILES = 10;

export type RepoCheck = { ok: true; value: string } | { ok: false; error: string };

const OWNER = /^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$/;
const REPO = /^[A-Za-z0-9._-]{1,100}$/;
const ONLY_GITHUB = 'Only github.com repositories are supported. Use a URL like https://github.com/owner/name or owner/name.';

export function validateRepoInput(raw: string): RepoCheck {
  const v = raw.trim();
  if (!v) return { ok: false, error: 'Enter a GitHub repository URL or owner/name.' };
  if (/\s/.test(v) || v.length > 2048) return { ok: false, error: ONLY_GITHUB };
  let owner: string | undefined;
  let repo: string | undefined;
  const ssh = /^git@github\.com:([^/]+)\/(.+)$/i.exec(v);
  if (ssh) {
    owner = ssh[1];
    repo = ssh[2];
  } else if (/^[a-z][a-z0-9+.-]*:\/\//i.test(v) || /^[^/]+\.[a-z]{2,}(?::\d+)?\//i.test(v)) {
    let url: URL;
    try {
      url = new URL(/^[a-z][a-z0-9+.-]*:\/\//i.test(v) ? v : `https://${v}`);
    } catch {
      return { ok: false, error: ONLY_GITHUB };
    }
    const host = url.hostname.toLowerCase();
    if (!['http:', 'https:'].includes(url.protocol) || (host !== 'github.com' && host !== 'www.github.com') || url.username || url.password || url.port) {
      return { ok: false, error: ONLY_GITHUB };
    }
    [owner, repo] = url.pathname.split('/').filter(Boolean);
  } else {
    [owner, repo] = v.split('/');
    if (v.split('/').length !== 2) return { ok: false, error: ONLY_GITHUB };
  }
  if (repo) repo = repo.replace(/\.git$/i, '');
  if (!owner || !repo || !OWNER.test(owner) || !REPO.test(repo) || repo === '.' || repo === '..') {
    return { ok: false, error: ONLY_GITHUB };
  }
  return { ok: true, value: v };
}

export function isManifestName(name: string): boolean {
  const base = name.split('/').pop() ?? name;
  return base === 'package.json' || base === 'pyproject.toml' || /^requirements.*\.txt$/i.test(base);
}

const LOCK_FILES = ['package-lock.json', 'npm-shrinkwrap.json', 'yarn.lock', 'pnpm-lock.yaml', 'bun.lock', 'poetry.lock', 'uv.lock', 'pdm.lock'];

export function isLockName(name: string): boolean {
  return LOCK_FILES.includes(name.split('/').pop() ?? name);
}

export interface FileCheck {
  accepted: File[];
  errors: string[];
}

/** Validate newly chosen files against the ones already selected. */
export function validateFiles(existing: File[], incoming: File[]): FileCheck {
  const accepted: File[] = [];
  const errors: string[] = [];
  const have = new Set(existing.map((f) => `${f.name}:${f.size}`));
  let count = existing.length;
  for (const f of incoming) {
    const lock = isLockName(f.name);
    if (!lock && !isManifestName(f.name)) {
      errors.push(`${f.name}: not a supported file. Use package.json, pyproject.toml or requirements*.txt, with their lock file if you have one.`);
      continue;
    }
    const limit = lock ? MAX_LOCK_BYTES : MAX_FILE_BYTES;
    if (f.size > limit) {
      errors.push(`${f.name}: larger than ${limit / 1_000_000} MB.`);
      continue;
    }
    if (have.has(`${f.name}:${f.size}`)) continue;
    if (count >= MAX_FILES) {
      errors.push(`${f.name}: not added. At most ${MAX_FILES} files per scan.`);
      continue;
    }
    have.add(`${f.name}:${f.size}`);
    accepted.push(f);
    count++;
  }
  return { accepted, errors };
}
