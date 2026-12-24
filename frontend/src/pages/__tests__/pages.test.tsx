import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/preact';
import { PackagePage } from '../Package';
import { ScanPage } from '../Scan';
import { ScanForm } from '../../components/ScanForm';
import { navigate } from '../../lib/router';
import { scan } from '../../components/__tests__/fixtures';

const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { 'content-type': 'application/json' } });

function serve(routes: Record<string, unknown>) {
  const calls: string[] = [];
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    calls.push(String(url));
    const path = String(url).replace(/^.*\/api\/v1/, '');
    const key = Object.keys(routes).find((k) => path === k) ?? Object.keys(routes).find((k) => path.startsWith(k));
    return json(key ? routes[key] : {});
  }));
  return calls;
}

const pkg = (over = {}) => ({
  id: 5, ecosystem: 'npm', name: 'lodash', description: '', latest_version: '4.17.21', assessed_version: '4.17.21', repo_url: null, registry_url: null,
  license: 'MIT', health: null, signals: { vulns_checked: true, release_dates: [] }, vulnerabilities: [], fetched_at: '2026-01-10T11:00:00Z', used_by: [], ...over,
});
const point = (model_version: string) => ({ observed_at: '2026-01-10T11:00:00Z', dvi: 70, classification: 'stable', confidence: 90, deterioration_level: 'none', model_version });

afterEach(() => navigate('/'));

describe('ScanPage', () => {
  it('lists each manifest with its dependency count, lock file or error', async () => {
    serve({ '/scans/7': scan({ status: 'completed', manifests: [
      { path: 'package.json', ecosystem: 'npm', dependencies: 12, error: null, lock: 'package-lock.json' },
      { path: 'app/pyproject.toml', ecosystem: 'pypi', dependencies: 0, error: 'invalid TOML' },
    ] }) });
    render(<ScanPage id="7" />);
    expect((await screen.findByText('package.json')).closest('li')).toHaveTextContent('package.json · 12 dependencies, versions from package-lock.json');
    expect(screen.getByText('app/pyproject.toml').closest('li')).toHaveTextContent('invalid TOML');
  });
});

describe('PackagePage', () => {
  it('asks for the version in the URL and says that it is not the latest', async () => {
    navigate('/packages/5?version=4.17.10');
    const calls = serve({
      '/packages/5/history': { items: [] }, '/packages/5/alternatives': { items: [], computed_at: null, note: '' },
      '/packages/5': pkg({ assessed_version: '4.17.10', used_by: [{ project_id: 1, name: 'shop', resolved_version: '4.17.10', dvi: 59 }] }),
    });
    render(<PackagePage id="5" />);
    expect(await screen.findByRole('note')).toHaveTextContent('This is the health of 4.17.10, the version your project uses.');
    expect(calls.some((c) => c.endsWith('/packages/5?version=4.17.10'))).toBe(true);
    expect(screen.getByRole('link', { name: /See the latest version/ })).toHaveAttribute('href', '/packages/5');
    expect(screen.getByRole('link', { name: 'shop (4.17.10, DVI 59)' })).toBeInTheDocument();
  });

  it('explains a jump in the history that a new scoring model can cause', async () => {
    navigate('/packages/5');
    serve({ '/packages/5/history': { items: [point('dvi-1.0'), point('dvi-1.1')] }, '/packages/5/alternatives': { items: [], computed_at: null, note: '' }, '/packages/5': pkg() });
    render(<PackagePage id="5" />);
    expect(await screen.findByText(/scoring model changed during this period \(dvi-1.0, dvi-1.1\)/)).toBeInTheDocument();
    expect(screen.queryByRole('note')).toBeNull();
  });

  it.each([
    [{ open_items: 12 }, ['Open issues and pull requests'], ['Open issues', 'Open pull requests']],
    [{ open_issues: 3, open_prs: 4 }, ['Open issues', 'Open pull requests'], ['Open issues and pull requests']],
    [{}, ['Open issues', 'Open pull requests'], ['Open issues and pull requests']],
  ])('shows the open issues and pull requests that GitHub reported: %j', async (signals, shown, hidden) => {
    navigate('/packages/5');
    serve({ '/packages/5/history': { items: [] }, '/packages/5/alternatives': { items: [], computed_at: null, note: '' }, '/packages/5': pkg({ signals }) });
    render(<PackagePage id="5" />);
    for (const label of shown) expect(await screen.findByText(label)).toBeInTheDocument();
    for (const label of hidden) expect(screen.queryByText(label)).toBeNull();
  });
});

describe('ScanForm lock files', () => {
  it('needs a manifest next to a lock file', async () => {
    render(<ScanForm />);
    const input = screen.getByLabelText('Choose manifest files');
    fireEvent.change(input, { target: { files: [new File(['{}'], 'package-lock.json')] } });
    expect(await screen.findByText(/Add the matching package.json/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Upload manifests' })).toBeDisabled();
    fireEvent.change(input, { target: { files: [new File(['{}'], 'package.json')] } });
    expect(await screen.findByText('package.json')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Upload manifests' })).toBeEnabled();
  });
});
