import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/preact';
import { ScoreBreakdown } from '../ScoreBreakdown';
import type { ComponentScore } from '../../api/types';

const comps: ComponentScore[] = [
  { key: 'release_freshness', weight: 0.2, score: 84.4, explanation: 'Releases are on their usual cadence.', evidence: ['Last release 40 days ago (0.8x the usual 50-day interval)', '34 stable releases'] },
  { key: 'responsiveness', weight: 0.15, score: null, explanation: 'No issue or pull request data was available.', evidence: [] },
  { key: 'repository_status', weight: 0.05, score: 100, explanation: 'Repository is active.', evidence: [] },
];

describe('ScoreBreakdown', () => {
  it('shows score, weight, explanation and evidence per component', () => {
    render(<ScoreBreakdown components={comps} caps={[]} />);
    expect(screen.getByText('Release freshness')).toBeInTheDocument();
    expect(screen.getByText('84')).toBeInTheDocument();
    expect(screen.getByText('20% weight')).toBeInTheDocument();
    expect(screen.getByText('Releases are on their usual cadence.')).toBeInTheDocument();
    expect(screen.getByText(/Last release 40 days ago/)).toBeInTheDocument();
  });

  it('labels a missing component "No data" and draws no filled bar', () => {
    const { container } = render(<ScoreBreakdown components={comps} caps={[]} />);
    expect(screen.getByText('No data')).toBeInTheDocument();
    const item = screen.getByText('Issue and PR responsiveness').closest('li')!;
    expect(item.querySelector('.bar__fill')).toBeNull();
    expect(item).toHaveAttribute('data-missing', 'true');
    expect(container.querySelectorAll('li[data-missing="true"]')).toHaveLength(1);
  });

  it('shows the caps notice only when caps exist', () => {
    const { rerender } = render(<ScoreBreakdown components={comps} caps={[]} />);
    expect(screen.queryByRole('note')).toBeNull();
    rerender(<ScoreBreakdown components={comps} caps={['Score capped at 15 because the package is deprecated.']} />);
    expect(screen.getByRole('note')).toHaveTextContent('capped at 15');
  });
});
