import type { ComponentScore } from '../api/types';
import { ScoreBar } from './ui';

export const COMPONENT_LABEL: Record<string, string> = {
  release_freshness: 'Release freshness',
  commit_activity: 'Commit activity',
  contributor_diversity: 'Contributor diversity',
  responsiveness: 'Issue and PR responsiveness',
  maintainer_activity: 'Maintainer continuity',
  security: 'Security',
  repository_status: 'Repository status',
};

export function ScoreBreakdown({ components, caps }: { components: ComponentScore[]; caps: string[] }) {
  return (
    <div class="section">
      {caps.length > 0 && (
        <div class="notice" role="note">
          <b>Score cap applied</b>
          <ul class="bullets">
            {caps.map((c, i) => (
              <li key={i}>{c}</li>
            ))}
          </ul>
        </div>
      )}
      <ul class="parts">
        {components.map((c) => {
          const missing = c.score === null || c.score === undefined;
          return (
            <li class="part" key={c.key} data-missing={missing ? 'true' : 'false'}>
              <div class="part__head">
                <h3>{COMPONENT_LABEL[c.key] ?? c.key}</h3>
                <span class="small muted">
                  {Math.round(c.weight * 100)}% weight
                </span>
              </div>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr auto', gap: 12, alignItems: 'center' }}>
                <ScoreBar value={c.score} />
                <span class="part__score">{missing ? 'No data' : <>{Math.round(c.score as number)}</>}</span>
              </div>
              <p>{c.explanation}</p>
              {c.evidence.length > 0 && (
                <ul class="bullets">
                  {c.evidence.map((e, i) => (
                    <li key={i}>{e}</li>
                  ))}
                </ul>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
