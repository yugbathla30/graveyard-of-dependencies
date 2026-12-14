import { fmtDate } from '../lib/format';
import { useWidth } from './ui';

export interface Pt {
  t: number; // epoch ms
  y: number | null;
  label?: string;
}

const MONTH = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const short = (t: number) => {
  const d = new Date(t);
  return `${d.getUTCDate()} ${MONTH[d.getUTCMonth()]}`;
};

export function LineChart({ points, height = 170, compact = false, ariaLabel }: { points: Pt[]; height?: number; compact?: boolean; ariaLabel: string }) {
  const [ref, w] = useWidth(640);
  const pts = points.filter((p) => p.y !== null && Number.isFinite(p.t)).sort((a, b) => a.t - b.t) as { t: number; y: number; label?: string }[];
  const h = compact ? 44 : height;
  const m = compact ? { l: 4, r: 4, t: 6, b: 6 } : { l: 30, r: 10, t: 10, b: 24 };
  const iw = Math.max(10, w - m.l - m.r);
  const ih = h - m.t - m.b;
  const t0 = pts[0]?.t ?? 0;
  const t1 = pts[pts.length - 1]?.t ?? 1;
  const x = (t: number) => m.l + (t1 === t0 ? iw / 2 : ((t - t0) / (t1 - t0)) * iw);
  const y = (v: number) => m.t + ih - (Math.max(0, Math.min(100, v)) / 100) * ih;
  const d = pts.map((p, i) => `${i ? 'L' : 'M'}${x(p.t).toFixed(1)} ${y(p.y).toFixed(1)}`).join(' ');
  return (
    <div ref={ref} style={{ width: '100%' }}>
      <svg class="chart" width={w} height={h} viewBox={`0 0 ${w} ${h}`} role="img" aria-label={ariaLabel}>
        {!compact &&
          [0, 20, 40, 60, 80, 100].map((v) => (
            <g key={v}>
              <line class="grid" x1={m.l} x2={w - m.r} y1={y(v)} y2={y(v)} />
              <text x={m.l - 6} y={y(v)} text-anchor="end" dominant-baseline="central">
                {v}
              </text>
            </g>
          ))}
        {pts.length > 1 && <path class="line" d={d} />}
        {pts.map((p, i) => (
          <circle key={i} class="dot" cx={x(p.t)} cy={y(p.y)} r={compact ? 2.5 : pts.length > 40 ? 2 : 3.5}>
            <title>{p.label ?? `${fmtDate(p.t)}: ${Math.round(p.y)}`}</title>
          </circle>
        ))}
        {!compact && pts.length > 0 && (
          <>
            <text x={m.l} y={h - 6}>{short(t0)}</text>
            {pts.length > 1 && (
              <text x={w - m.r} y={h - 6} text-anchor="end">
                {short(t1)}
              </text>
            )}
          </>
        )}
      </svg>
    </div>
  );
}

export function ReleaseTimeline({ dates }: { dates: string[] }) {
  const [ref, w] = useWidth(640);
  const ts = dates.map((d) => Date.parse(d)).filter(Number.isFinite).sort((a, b) => a - b);
  if (!ts.length) return null;
  const m = { l: 10, r: 10 };
  const now = Date.now();
  const t0 = ts[0];
  const t1 = Math.max(now, ts[ts.length - 1]);
  const x = (t: number) => m.l + ((t - t0) / Math.max(1, t1 - t0)) * (w - m.l - m.r);
  const y0 = new Date(t0).getUTCFullYear();
  const y1 = new Date(t1).getUTCFullYear();
  const span = y1 - y0;
  const step = span > 12 ? 4 : span > 6 ? 2 : 1;
  const years: number[] = [];
  for (let yr = y0 + 1; yr <= y1; yr += step) years.push(yr);
  const last = ts[ts.length - 1];
  return (
    <div ref={ref}>
      <svg class="chart" width={w} height={70} viewBox={`0 0 ${w} 70`} role="img" aria-label={`${ts.length} stable releases from ${fmtDate(t0)} to ${fmtDate(last)}`}>
        <line class="grid" x1={m.l} x2={w - m.r} y1={30} y2={30} />
        {years.map((yr) => {
          const tx = x(Date.UTC(yr, 0, 1));
          return (
            <g key={yr}>
              <line class="grid" x1={tx} x2={tx} y1={26} y2={34} />
              <text x={tx} y={52} text-anchor="middle">
                {yr}
              </text>
            </g>
          );
        })}
        {ts.map((t, i) => (
          <circle key={i} class="rel" cx={x(t)} cy={30} r={i === ts.length - 1 ? 5 : 3}>
            <title>{fmtDate(t)}</title>
          </circle>
        ))}
        <line x1={x(now)} x2={x(now)} y1={18} y2={42} stroke="var(--muted)" stroke-dasharray="2 3" />
        <text x={Math.min(x(now), w - 18)} y={12} text-anchor="end">today</text>
      </svg>
    </div>
  );
}
