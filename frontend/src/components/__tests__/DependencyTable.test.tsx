import { describe, it, expect } from 'vitest';
import { render, screen, fireEvent, within } from '@testing-library/preact';
import { DependencyTable } from '../DependencyTable';
import { navigate } from '../../lib/router';
import { row } from './fixtures';

const rows = [
  row({ package_id: 1, name: 'express', dvi: 82 }),
  row({ package_id: 2, name: 'left-pad', dvi: 12, classification: 'dormant', deprecated: true, outdated: false, vuln_count: 2 }),
  row({ package_id: null, name: 'internal-lib', resolved_version: null, latest_version: null, outdated: null, dvi: null, classification: null, confidence: null, skipped_reason: 'git', last_release: null, blast_radius: 0 }),
];

describe('DependencyTable', () => {
  it('renders a row per dependency with links to package pages', () => {
    navigate('/projects/1?tab=deps');
    render(<DependencyTable rows={rows} total={3} page={1} pageSize={50} />);
    expect(screen.getAllByRole('row')).toHaveLength(4);
    expect(screen.getByRole('link', { name: 'express' })).toHaveAttribute('href', '/packages/1?version=4.18.2');
    expect(screen.getByText('Healthy')).toBeInTheDocument();
    expect(screen.getByText('Dormant')).toBeInTheDocument();
    expect(screen.getByText('Deprecated')).toBeInTheDocument();
    expect(screen.getByText(/outdated/i)).toBeInTheDocument();
    expect(screen.getByText('2 vulnerabilities')).toBeInTheDocument();
  });

  it('says whether the version comes from a lock file or is assumed', () => {
    render(<DependencyTable rows={[row({ name: 'a', locked: true }), row({ name: 'b', locked: false }), row({ name: 'c' })]} total={3} page={1} pageSize={50} />);
    const titles = screen.getAllByText('4.18.2').map((e) => e.closest('td')!.title);
    expect(titles).toEqual(['From the lock file. Constraint ^4.18.0', 'Newest version that ^4.18.0 allows (no lock file)', 'Constraint ^4.18.0']);
  });

  it('shows skipped dependencies greyed with the reason and no link', () => {
    render(<DependencyTable rows={rows} total={3} page={1} pageSize={50} />);
    const tr = screen.getByText('internal-lib').closest('tr')!;
    expect(tr).toHaveClass('is-skipped');
    expect(within(tr).getByText(/Skipped: git dependency/)).toBeInTheDocument();
    expect(within(tr).queryByRole('link')).toBeNull();
  });

  it('clicking a sortable header writes the sort to the URL query and flips on second click', () => {
    navigate('/projects/1?tab=deps&page=3');
    const { rerender } = render(<DependencyTable rows={rows} total={3} page={3} pageSize={50} />);
    fireEvent.click(screen.getByRole('button', { name: /^DVI/ }));
    expect(window.location.search).toContain('sort=dvi');
    expect(window.location.search).not.toContain('page=3');
    expect(window.location.search).toContain('tab=deps');
    rerender(<DependencyTable rows={rows} total={3} page={1} pageSize={50} />);
    expect(screen.getByRole('columnheader', { name: /DVI/ })).toHaveAttribute('aria-sort', 'ascending');
    fireEvent.click(screen.getByRole('button', { name: /^DVI/ }));
    expect(window.location.search).toContain('sort=-dvi');
  });

  it('marks non-sortable columns as plain headers', () => {
    render(<DependencyTable rows={rows} total={3} page={1} pageSize={50} />);
    expect(screen.queryByRole('button', { name: /^Version/ })).toBeNull();
    expect(screen.getByRole('button', { name: /^Package/ })).toBeInTheDocument();
  });

  it('shows an empty state, with a clear-filters action when filters are active', () => {
    navigate('/projects/1?tab=deps&q=zzz');
    render(<DependencyTable rows={[]} total={0} page={1} pageSize={50} hasFilters />);
    expect(screen.getByText(/No dependencies match/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }));
    expect(window.location.search).not.toContain('q=zzz');
  });

  it('shows pagination and moves pages via the URL', () => {
    navigate('/projects/1?tab=deps');
    render(<DependencyTable rows={rows} total={120} page={1} pageSize={50} />);
    expect(screen.getByText(/Page 1 of 3/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Previous page' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Next page' }));
    expect(window.location.search).toContain('page=2');
  });
});
