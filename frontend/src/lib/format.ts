import type { Classification } from '../api/types';

const DASH = '—';

function toMs(v: string | number | Date | null | undefined): number | null {
  if (v === null || v === undefined || v === '') return null;
  const ms = v instanceof Date ? v.getTime() : typeof v === 'number' ? v : Date.parse(v);
  return Number.isFinite(ms) ? ms : null;
}

const plural = (n: number, unit: string) => `${n} ${unit}${n === 1 ? '' : 's'}`;

export function relativeTime(v: string | number | Date | null | undefined, now: number = Date.now()): string {
  const t = toMs(v);
  if (t === null) return DASH;
  const diff = now - t;
  const abs = Math.abs(diff);
  if (abs < 60_000) return 'just now';
  const min = Math.floor(abs / 60_000);
  const hr = Math.floor(abs / 3_600_000);
  const day = Math.floor(abs / 86_400_000);
  let s: string;
  if (min < 60) s = plural(min, 'minute');
  else if (hr < 24) s = plural(hr, 'hour');
  else if (day < 30) s = plural(day, 'day');
  else if (day < 365) s = plural(Math.floor(day / 30), 'month');
  else s = plural(Math.floor(day / 365), 'year');
  return diff >= 0 ? `${s} ago` : `in ${s}`;
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
export function fmtDate(v: string | number | Date | null | undefined): string {
  const t = toMs(v);
  if (t === null) return DASH;
  const d = new Date(t);
  return `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]} ${d.getUTCFullYear()}`;
}

export function fmtVersion(v: string | null | undefined): string {
  if (!v) return DASH;
  let s = v.trim().replace(/^[v=]+(?=\d)/i, '');
  if (!s) return DASH;
  if (s.length > 20) s = s.slice(0, 19) + '…';
  return s;
}

export function fmtNum(n: number | null | undefined): string {
  if (n === null || n === undefined || !Number.isFinite(n)) return DASH;
  return new Intl.NumberFormat('en-US').format(n);
}

export function fmtCompact(n: number | null | undefined): string {
  if (n === null || n === undefined || !Number.isFinite(n)) return DASH;
  const a = Math.abs(n);
  const f = (x: number, u: string) => (x >= 10 ? Math.round(x) : Math.round(x * 10) / 10) + u;
  if (a >= 1e9) return f(n / 1e9, 'B');
  if (a >= 1e6) return f(n / 1e6, 'M');
  if (a >= 1e3) return f(n / 1e3, 'k');
  return String(Math.round(n));
}

export function fmtPercent(n: number | null | undefined): string {
  if (n === null || n === undefined || !Number.isFinite(n)) return DASH;
  return `${Math.round(n)}%`;
}

export interface ClassMeta {
  key: Classification | 'none';
  label: string;
  color: string;
  hint: string;
}

const META: Record<Classification, ClassMeta> = {
  healthy: { key: 'healthy', label: 'Healthy', color: 'var(--c-healthy)', hint: 'DVI 80 to 100. Maintained, with no strong warning signs.' },
  stable: { key: 'stable', label: 'Stable', color: 'var(--c-stable)', hint: 'DVI 60 to 79. Maintained, with minor gaps.' },
  at_risk: { key: 'at_risk', label: 'At risk', color: 'var(--c-at-risk)', hint: 'DVI 40 to 59. Maintenance has slowed or evidence is mixed.' },
  critical: { key: 'critical', label: 'Critical', color: 'var(--c-critical)', hint: 'DVI 20 to 39. Strong signs of reduced maintenance.' },
  dormant: { key: 'dormant', label: 'Dormant', color: 'var(--c-dormant)', hint: 'DVI 0 to 19. Little or no maintenance activity; severe concern.' },
  insufficient_data: { key: 'insufficient_data', label: 'Insufficient data', color: 'var(--c-unknown)', hint: 'Too little observed data to classify this package.' },
};
const NONE: ClassMeta = { key: 'none', label: 'Not scored', color: 'var(--c-unknown)', hint: 'No health score is available for this dependency.' };

export function classMeta(c: Classification | null | undefined): ClassMeta {
  return (c && META[c]) || NONE;
}

export const CLASSIFICATIONS: Classification[] = ['healthy', 'stable', 'at_risk', 'critical', 'dormant', 'insufficient_data'];

export function classify(dvi: number | null | undefined): Classification | null {
  if (dvi === null || dvi === undefined || !Number.isFinite(dvi)) return null;
  if (dvi >= 80) return 'healthy';
  if (dvi >= 60) return 'stable';
  if (dvi >= 40) return 'at_risk';
  if (dvi >= 20) return 'critical';
  return 'dormant';
}

export function confidenceLabel(n: number | null | undefined): 'high' | 'medium' | 'low' | 'unknown' {
  if (n === null || n === undefined || !Number.isFinite(n)) return 'unknown';
  return n >= 75 ? 'high' : n >= 45 ? 'medium' : 'low';
}

/** Link target for a project's source reference. Only https URLs or owner/repo shorthand are linked. */
export function repoHref(ref: string | null | undefined): string | null {
  if (!ref) return null;
  if (/^https:\/\//i.test(ref)) return ref;
  if (/^[A-Za-z0-9][A-Za-z0-9-]{0,38}\/[A-Za-z0-9._-]{1,100}$/.test(ref)) return `https://github.com/${ref}`;
  return null;
}
