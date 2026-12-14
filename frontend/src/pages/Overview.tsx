import { getOverview, getProjects } from '../api/endpoints';
import { LineChart } from '../components/charts';
import { ScanForm } from '../components/ScanForm';
import { ErrorState, Inline, Loading, RiskBar, ScanStatusChip, Stat } from '../components/ui';
import { useApi, useTitle } from '../lib/hooks';
import { fmtNum, relativeTime } from '../lib/format';
import { Link } from '../lib/router';
import { KIND_LABEL } from './Alerts';

export function Overview() {
  useTitle('Overview');
  const o = useApi((s) => getOverview(s), []);
  const p = useApi((s) => getProjects(s), []);
  const d = o.data;
  const names = new Map((p.data?.items ?? []).map((x) => [x.id, x.name]));
  const first = d !== null && d.projects === 0;

  return (
    <div class="page">
      <section class="hero" aria-labelledby="hero-h">
        <div class="section" style={{ gap: 8 }}>
          <h1 id="hero-h">Your dependencies have a lifecycle.</h1>
          <p class="lead">
            {first
              ? 'Graveyard of Dependencies reads your package.json, requirements.txt or pyproject.toml and scores every dependency from 0 to 100 from release, commit, contributor, issue and advisory data. Each score comes with the evidence behind it, so you can see which packages are slowing down before they stop.'
              : "Know when it's ending. Scan a GitHub repository or upload manifests to get an explainable health score for every package."}
          </p>
        </div>
        <ScanForm showExample={first} />
      </section>

      {o.error && <ErrorState error={o.error} onRetry={o.reload} />}
      {!d && !o.error && <Loading />}

      {d && !first && (
        <>
          <dl class="stats" aria-label="Summary">
            <Stat label="Projects" value={fmtNum(d.projects)} />
            <Stat label="Packages scored" value={fmtNum(d.packages)} />
            <Stat label="Average DVI" value={d.avg_dvi === null ? '—' : Math.round(d.avg_dvi)} note={d.avg_dvi === null ? 'No scored packages yet' : 'out of 100'} />
            <Stat label="Critical or dormant" value={fmtNum((d.counts.critical ?? 0) + (d.counts.dormant ?? 0))} note="packages needing attention" />
          </dl>

          <div class="split">
            <section class="card" aria-labelledby="dist-h">
              <div class="card__head">
                <h2 id="dist-h">Risk distribution</h2>
                <span class="small muted">All scored packages</span>
              </div>
              <RiskBar counts={d.counts} />
            </section>
            <section class="card" aria-labelledby="trend-h">
              <div class="card__head">
                <h2 id="trend-h">Average DVI, last 90 days</h2>
              </div>
              {d.trend.filter((t) => t.avg_dvi !== null).length >= 2 ? (
                <LineChart
                  ariaLabel={`Average DVI across ${d.trend.length} days`}
                  points={d.trend.map((t) => ({ t: Date.parse(t.date), y: t.avg_dvi, label: `${t.date}: ${t.avg_dvi === null ? 'no data' : Math.round(t.avg_dvi)}` }))}
                />
              ) : (
                <p class="muted">The trend needs scans on at least two different days.</p>
              )}
            </section>
          </div>

          <div class="split">
            <section class="card" aria-labelledby="rs-h">
              <div class="card__head">
                <h2 id="rs-h">Recent scans</h2>
                <Link class="link small" href="/projects">
                  All projects
                </Link>
              </div>
              {d.recent_scans.length === 0 ? (
                <p class="muted">No scans yet.</p>
              ) : (
                <ul class="list">
                  {d.recent_scans.map((s) => (
                    <li key={s.id}>
                      <Link class="link mono" href={s.status === 'completed' || s.status === 'partially_completed' ? `/projects/${s.project_id}` : `/scans/${s.id}`}>
                        {names.get(s.project_id) ?? `Scan ${s.id}`}
                      </Link>
                      <span class="chips">
                        <ScanStatusChip status={s.status} />
                        <span class="small muted">{relativeTime(s.finished_at ?? s.created_at)}</span>
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </section>
            <section class="card" aria-labelledby="al-h">
              <div class="card__head">
                <h2 id="al-h">Unread alerts</h2>
                <Link class="link small" href="/alerts">
                  All alerts
                </Link>
              </div>
              {d.alerts.length === 0 ? (
                <p class="muted">Nothing unread. Enable monitoring on a project to get alerts when a dependency changes.</p>
              ) : (
                <ul class="list">
                  {d.alerts.map((a) => (
                    <li key={a.id} style={{ alignItems: 'flex-start' }}>
                      <span style={{ flex: '1 1 260px', minWidth: 0 }}>
                        <span class="small muted">{KIND_LABEL[a.kind] ?? a.kind}</span>
                        <br />
                        <Inline text={a.message} />
                      </span>
                      <span class="small muted">{relativeTime(a.created_at)}</span>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>
        </>
      )}
    </div>
  );
}
