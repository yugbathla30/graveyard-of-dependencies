import type { ScanOut } from '../api/types';

export const DEFAULT_STAGES = ['validating', 'discovering', 'parsing', 'resolving', 'collecting', 'vulnerabilities', 'scoring', 'reporting'];
export const STAGE_LABEL: Record<string, string> = {
  validating: 'Validate input',
  discovering: 'Find manifests',
  parsing: 'Parse dependencies',
  resolving: 'Resolve versions and fetch registry data',
  collecting: 'Collect repository activity',
  vulnerabilities: 'Check known vulnerabilities',
  scoring: 'Score health',
  reporting: 'Build report',
};

type State = 'done' | 'current' | 'pending' | 'failed';
const STATE_TEXT: Record<State, string> = { done: 'Done', current: 'In progress', pending: 'Pending', failed: 'Failed' };

export function stageStates(scan: ScanOut, stages: string[]): State[] {
  const idx = stages.indexOf(scan.stage ?? '');
  if (scan.status === 'completed' || scan.status === 'partially_completed') return stages.map(() => 'done');
  if (scan.status === 'failed') {
    const f = idx >= 0 ? idx : 0;
    return stages.map((_, i) => (i < f ? 'done' : i === f ? 'failed' : 'pending'));
  }
  if (idx < 0) return stages.map(() => 'pending');
  return stages.map((_, i) => (i < idx ? 'done' : i === idx ? 'current' : 'pending'));
}

export function ScanProgress({ scan, onRetry }: { scan: ScanOut; onRetry?: () => void }) {
  const stages = scan.stages?.length ? scan.stages : DEFAULT_STAGES;
  const states = stageStates(scan, stages);
  const p = scan.progress;
  const showCount = p && p.total > 0;
  return (
    <div class="section">
      {scan.status === 'failed' && (
        <div class="notice notice--bad" role="alert">
          <b>The scan failed</b>
          <p>{scan.error || 'The scan stopped before it produced a result.'}</p>
          {onRetry && (
            <p style={{ marginTop: 12 }}>
              <button class="btn btn--primary btn--sm" type="button" onClick={onRetry}>
                Try again
              </button>
            </p>
          )}
        </div>
      )}
      <ol class="steps" aria-label="Scan stages">
        {stages.map((s, i) => (
          <li key={s} data-state={states[i]} aria-current={states[i] === 'current' ? 'step' : undefined}>
            <span class="steps__dot" aria-hidden="true">
              {states[i] === 'done' && (
                <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="2"><path d="M2.5 6.5l2.5 2.5 4.5-5" /></svg>
              )}
              {states[i] === 'failed' && (
                <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 3l6 6M9 3l-6 6" /></svg>
              )}
            </span>
            <span class="steps__label">{STAGE_LABEL[s] ?? s}</span>
            <span class="steps__state">
              {states[i] === 'current' && showCount ? `${p!.done} of ${p!.total}` : STATE_TEXT[states[i]]}
            </span>
          </li>
        ))}
      </ol>
      {scan.warnings?.length > 0 && (
        <div class="notice">
          <b>{scan.warnings.length === 1 ? '1 warning' : `${scan.warnings.length} warnings`}</b>
          <ul class="bullets">
            {scan.warnings.map((w, i) => (
              <li key={i}>{w}</li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
