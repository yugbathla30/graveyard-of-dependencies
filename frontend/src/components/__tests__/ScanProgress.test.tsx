import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/preact';
import { ScanProgress } from '../ScanProgress';
import { scan } from './fixtures';

describe('ScanProgress', () => {
  it('renders all eight stages with done, current and pending states', () => {
    render(<ScanProgress scan={scan({ stage: 'resolving' })} />);
    const items = screen.getAllByRole('listitem').filter((li) => li.hasAttribute('data-state'));
    expect(items).toHaveLength(8);
    expect(items.map((i) => i.getAttribute('data-state'))).toEqual(['done', 'done', 'done', 'current', 'pending', 'pending', 'pending', 'pending']);
    expect(items[3]).toHaveAttribute('aria-current', 'step');
  });

  it('shows real counts only when total is greater than zero', () => {
    const { rerender } = render(<ScanProgress scan={scan({ progress: { done: 0, total: 0 } })} />);
    expect(screen.queryByText(/ of /)).toBeNull();
    expect(screen.queryByRole('progressbar')).toBeNull();
    expect(document.body.textContent).not.toMatch(/%/);
    rerender(<ScanProgress scan={scan({ progress: { done: 12, total: 40 } })} />);
    expect(screen.getByText('12 of 40')).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/%/);
  });

  it('marks every stage done when completed', () => {
    render(<ScanProgress scan={scan({ status: 'completed', stage: 'reporting' })} />);
    const states = screen.getAllByRole('listitem').filter((li) => li.hasAttribute('data-state')).map((i) => i.getAttribute('data-state'));
    expect(states.every((s) => s === 'done')).toBe(true);
  });

  it('lists warnings', () => {
    render(<ScanProgress scan={scan({ warnings: ['GitHub rate limit reached; repository data is partial'] })} />);
    expect(screen.getByText(/rate limit reached/)).toBeInTheDocument();
  });

  it('shows the error, a failed stage and a Try again button on failure', () => {
    const onRetry = vi.fn();
    render(<ScanProgress scan={scan({ status: 'failed', stage: 'discovering', error: 'No supported manifest found in the repository' })} onRetry={onRetry} />);
    expect(screen.getByRole('alert')).toHaveTextContent('No supported manifest found');
    const failed = screen.getAllByRole('listitem').filter((li) => li.getAttribute('data-state') === 'failed');
    expect(failed).toHaveLength(1);
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(onRetry).toHaveBeenCalled();
  });

  it('falls back to the default stage list when the API omits it', () => {
    render(<ScanProgress scan={scan({ stages: undefined as any, stage: 'queued' as any })} />);
    expect(screen.getAllByRole('listitem').filter((li) => li.hasAttribute('data-state'))).toHaveLength(8);
  });
});
