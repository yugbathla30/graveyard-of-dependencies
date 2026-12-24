import { describe, it, expect } from 'vitest';
import { validateRepoInput, validateFiles, MAX_FILE_BYTES, MAX_FILES } from '../validate';

const f = (name: string, size = 10) => {
  const file = new File(['x'.repeat(Math.min(size, 50))], name);
  Object.defineProperty(file, 'size', { value: size });
  return file;
};

describe('validateRepoInput', () => {
  it('rejects empty input', () => {
    expect(validateRepoInput('   ')).toEqual({ ok: false, error: 'Enter a GitHub repository URL or owner/name.' });
  });
  it('accepts full URLs, shorthand and .git', () => {
    for (const v of ['https://github.com/expressjs/express', 'github.com/expressjs/express', 'expressjs/express', 'https://github.com/expressjs/express.git', 'https://www.github.com/a/b/tree/main/x', 'git@github.com:a/b.git']) {
      expect(validateRepoInput(v).ok).toBe(true);
    }
  });
  it('rejects other hosts and lookalikes with a clear message', () => {
    for (const v of ['https://gitlab.com/a/b', 'https://github.com.evil.com/a/b', 'ftp://github.com/a/b', 'https://u:p@github.com/a/b']) {
      const r = validateRepoInput(v);
      expect(r.ok).toBe(false);
      expect((r as any).error).toMatch(/github\.com/i);
    }
  });
  it('rejects a bare owner or whitespace inside', () => {
    expect(validateRepoInput('expressjs').ok).toBe(false);
    expect(validateRepoInput('a b/c').ok).toBe(false);
  });
  it('trims the value it returns', () => {
    const r = validateRepoInput('  expressjs/express ');
    expect(r).toEqual({ ok: true, value: 'expressjs/express' });
  });
});

describe('validateFiles', () => {
  it('accepts the supported manifest names', () => {
    const r = validateFiles([], [f('package.json'), f('pyproject.toml'), f('requirements.txt'), f('requirements-dev.txt')]);
    expect(r.accepted).toHaveLength(4);
    expect(r.errors).toEqual([]);
  });
  it('rejects unsupported names', () => {
    const r = validateFiles([], [f('Pipfile.lock'), f('notes.txt'), f('Cargo.toml')]);
    expect(r.accepted).toHaveLength(0);
    expect(r.errors).toHaveLength(3);
    expect(r.errors[0]).toMatch(/Pipfile\.lock/);
  });
  it('accepts lock files, which may be up to 5 MB', () => {
    const r = validateFiles([], [f('package-lock.json', 4_000_000), f('yarn.lock'), f('pnpm-lock.yaml'), f('bun.lock'), f('uv.lock', 5_000_001)]);
    expect(r.accepted.map((x) => x.name)).toEqual(['package-lock.json', 'yarn.lock', 'pnpm-lock.yaml', 'bun.lock']);
    expect(r.errors).toEqual(['uv.lock: larger than 5 MB.']);
  });
  it('rejects files over 1 MB', () => {
    expect(MAX_FILE_BYTES).toBe(1_000_000);
    const r = validateFiles([], [f('package.json', MAX_FILE_BYTES + 1)]);
    expect(r.accepted).toHaveLength(0);
    expect(r.errors[0]).toMatch(/1 MB/);
  });
  it('caps the total at 10 files, counting existing ones', () => {
    expect(MAX_FILES).toBe(10);
    const existing = Array.from({ length: 9 }, (_, i) => f(`requirements-${i}.txt`));
    const r = validateFiles(existing, [f('package.json'), f('pyproject.toml')]);
    expect(r.accepted).toHaveLength(1);
    expect(r.errors.join(' ')).toMatch(/10/);
  });
  it('ignores a duplicate name+size already selected', () => {
    const a = f('package.json', 5);
    const r = validateFiles([a], [f('package.json', 5)]);
    expect(r.accepted).toHaveLength(0);
    expect(r.errors).toEqual([]);
  });
});
