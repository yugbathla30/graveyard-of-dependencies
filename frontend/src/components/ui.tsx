import type { ComponentChildren, Ref } from 'preact';
import { useEffect, useRef, useState } from 'preact/hooks';
import { classMeta, classify } from '../lib/format';
import { setQuery } from '../lib/router';
import { ApiError } from '../api/client';
import type { Classification, Counts } from '../api/types';

/* ---------- icons ---------- */
const ICONS: Record<string, string> = {
  overview: 'M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z',
  projects: 'M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z',
  graveyard: 'M6 21V10a6 6 0 0 1 12 0v11zM12 8v6M9.5 10.5h5',
  check: 'M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM20 20l-4-4',
  alerts: 'M6 9a6 6 0 1 1 12 0c0 6 2 7 2 7H4s2-1 2-7zM10 20a2 2 0 0 0 4 0',
  settings: 'M4 7h9M17 7h3M4 17h3M11 17h9M15 5v4M9 15v4',
  menu: 'M4 7h16M4 12h16M4 17h16',
  close: 'M6 6l12 12M18 6L6 18',
  up: 'M6 14l6-6 6 6',
  down: 'M6 10l6 6 6-6',
  plus: 'M12 5v14M5 12h14',
  minus: 'M5 12h14',
  fit: 'M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5',
};
export function Icon({ name, size = 18 }: { name: keyof typeof ICONS | string; size?: number }) {
  return (
    <svg class="icon" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
      <path d={ICONS[name] ?? ''} />
    </svg>
  );
}

/* ---------- status ---------- */
export function ClassChip({ value, label }: { value: Classification | null | undefined; label?: string }) {
  const m = classMeta(value);
  return (
    <span class="chip" style={{ '--c': m.color }} title={m.hint}>
      {label ?? m.label}
    </span>
  );
}

export function Chip({ children, tone }: { children: ComponentChildren; tone?: 'warn' | 'bad' | 'hot' | 'plain' }) {
  return <span class={`chip ${tone ? 'chip--' + tone : ''}`}>{children}</span>;
}

export function Ring({ value, size = 72, classification }: { value: number | null | undefined; size?: number; classification?: Classification | null }) {
  const has = typeof value === 'number' && Number.isFinite(value);
  const cls = classification === undefined ? classify(value as number) : classification;
  const color = has ? classMeta(cls).color : 'var(--c-unknown)';
  const sw = Math.max(4, Math.round(size / 11));
  const r = (size - sw) / 2;
  const c = 2 * Math.PI * r;
  const v = has ? Math.max(0, Math.min(100, value as number)) : 0;
  return (
    <svg class="ring" width={size} height={size} viewBox={`0 0 ${size} ${size}`} role="img" aria-label={has ? `DVI ${Math.round(v)} out of 100` : 'No DVI score'}>
      <circle class="ring__track" cx={size / 2} cy={size / 2} r={r} fill="none" stroke-width={sw} />
      {has && (
        <circle
          class="ring__arc"
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          stroke={color}
          stroke-width={sw}
          stroke-linecap="butt"
          stroke-dasharray={c}
          stroke-dashoffset={c * (1 - v / 100)}
          transform={`rotate(-90 ${size / 2} ${size / 2})`}
        />
      )}
      <text class="ring__num" x="50%" y="50%" text-anchor="middle" dominant-baseline="central" font-size={size * 0.34}>
        {has ? Math.round(v) : '—'}
      </text>
    </svg>
  );
}

export function ScoreBar({ value }: { value: number | null | undefined }) {
  if (value === null || value === undefined) return <div class="bar bar--none" aria-hidden="true" />;
  return (
    <div class="bar" aria-hidden="true">
      <div class="bar__fill" style={{ width: `${Math.max(0, Math.min(100, value))}%`, '--c': classMeta(classify(value)).color }} />
    </div>
  );
}

const ORDER: Classification[] = ['healthy', 'stable', 'at_risk', 'critical', 'dormant', 'insufficient_data'];
export function RiskBar({ counts, legend = true, small = false }: { counts: Partial<Counts> | null | undefined; legend?: boolean; small?: boolean }) {
  const total = ORDER.reduce((s, k) => s + (counts?.[k] ?? 0), 0);
  if (!total) return <div class={`risk__bar ${small ? 'risk__bar--sm' : ''}`} aria-label="No scored dependencies" role="img" />;
  const present = ORDER.filter((k) => (counts?.[k] ?? 0) > 0);
  return (
    <div class="risk">
      <div class={`risk__bar ${small ? 'risk__bar--sm' : ''}`} role="img" aria-label={present.map((k) => `${counts![k]} ${classMeta(k).label}`).join(', ')}>
        {present.map((k) => (
          <i key={k} style={{ flexGrow: counts![k], '--c': classMeta(k).color }} title={`${classMeta(k).label}: ${counts![k]}`} />
        ))}
      </div>
      {legend && (
        <ul class="legend">
          {present.map((k) => (
            <li key={k} style={{ '--c': classMeta(k).color }}>
              {classMeta(k).label} <b>{counts![k]}</b>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/* ---------- states ---------- */
export function Loading({ label = 'Loading' }: { label?: string }) {
  return (
    <p class="muted" role="status">
      {label}…
    </p>
  );
}

export function ErrorState({ error, onRetry }: { error: ApiError | Error; onRetry?: () => void }) {
  const status = error instanceof ApiError ? error.status : 0;
  return (
    <div class="notice notice--bad" role="alert">
      <b>{status === 404 ? 'Not found' : 'Could not load this page'}</b>
      <p>{error.message}</p>
      {onRetry && (
        <p style={{ marginTop: 12 }}>
          <button class="btn btn--sm" type="button" onClick={onRetry}>
            Retry
          </button>
        </p>
      )}
    </div>
  );
}

export function Empty({ title, children, action }: { title: string; children?: ComponentChildren; action?: ComponentChildren }) {
  return (
    <div class="empty">
      <h3>{title}</h3>
      {children && <p>{children}</p>}
      {action}
    </div>
  );
}

export function Stat({ label, value, note }: { label: string; value: ComponentChildren; note?: string }) {
  return (
    <div class="stat">
      <dt>{label}</dt>
      <dd>{value}</dd>
      {note && <small>{note}</small>}
    </div>
  );
}

/* ---------- pagination ---------- */
export function Pager({ page, pageSize, total, noun }: { page: number; pageSize: number; total: number; noun: string }) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  const go = (p: number) => setQuery({ page: p <= 1 ? '' : p });
  return (
    <div class="pager">
      <span class="tnum">
        Page {page} of {pages} · {total.toLocaleString('en-US')} {noun}
      </span>
      <div class="btns">
        <button class="btn btn--sm" type="button" aria-label="Previous page" disabled={page <= 1} onClick={() => go(page - 1)}>
          Previous
        </button>
        <button class="btn btn--sm" type="button" aria-label="Next page" disabled={page >= pages} onClick={() => go(page + 1)}>
          Next
        </button>
      </div>
    </div>
  );
}

/* ---------- confirm dialog (in-page, not window.confirm) ---------- */
export function ConfirmDialog({ title, children, confirmLabel, onConfirm, onCancel, busy, error }: {
  title: string; children: ComponentChildren; confirmLabel: string; onConfirm: () => void; onCancel: () => void; busy?: boolean; error?: string | null;
}) {
  const cancelRef = useRef<HTMLButtonElement>(null);
  const boxRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const prev = document.activeElement as HTMLElement | null;
    cancelRef.current?.focus();
    return () => prev?.focus?.();
  }, []);
  const onKey = (e: KeyboardEvent) => {
    if (e.key === 'Escape') {
      e.preventDefault();
      onCancel();
    } else if (e.key === 'Tab') {
      const f = Array.from(boxRef.current?.querySelectorAll<HTMLElement>('button:not([disabled])') ?? []);
      if (!f.length) return;
      const first = f[0];
      const last = f[f.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    }
  };
  return (
    <div class="overlay" onKeyDown={onKey} onClick={(e) => e.target === e.currentTarget && onCancel()}>
      <div class="dialog" role="alertdialog" aria-modal="true" aria-labelledby="dlg-title" aria-describedby="dlg-body" ref={boxRef}>
        <h2 id="dlg-title">{title}</h2>
        <div id="dlg-body" class="muted" style={{ color: 'var(--ink-2)' }}>
          {children}
        </div>
        {error && <p class="err">{error}</p>}
        <div class="actions">
          <button class="btn" type="button" ref={cancelRef} onClick={onCancel}>
            Keep project
          </button>
          <button class="btn btn--primary" type="button" onClick={onConfirm} disabled={busy}>
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}

/* ---------- misc ---------- */
export function useWidth(def = 640): [Ref<HTMLDivElement>, number] {
  const ref = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(def);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const set = () => setW(Math.max(160, Math.round(el.getBoundingClientRect().width) || def));
    set();
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(set);
    ro.observe(el);
    return () => ro.disconnect();
  }, [def]);
  return [ref, w];
}

export function Tabs({ tabs, current, onSelect }: { tabs: { id: string; label: string; href: string }[]; current: string; onSelect?: (id: string) => void }) {
  return (
    <nav class="tabs" role="tablist" aria-label="Project sections">
      {tabs.map((t) => (
        <a
          key={t.id}
          role="tab"
          href={t.href}
          aria-selected={t.id === current}
          tabIndex={t.id === current ? 0 : -1}
          onClick={(e) => {
            if (e.button !== 0 || e.metaKey || e.ctrlKey) return;
            e.preventDefault();
            onSelect?.(t.id);
          }}
          onKeyDown={(e) => {
            const i = tabs.findIndex((x) => x.id === current);
            const n = e.key === 'ArrowRight' ? i + 1 : e.key === 'ArrowLeft' ? i - 1 : e.key === 'Home' ? 0 : e.key === 'End' ? tabs.length - 1 : -1;
            if (n >= 0) {
              e.preventDefault();
              const next = tabs[(n + tabs.length) % tabs.length];
              onSelect?.(next.id);
              requestAnimationFrame(() => document.getElementById('tab-' + next.id)?.focus());
            }
          }}
          id={'tab-' + t.id}
        >
          {t.label}
        </a>
      ))}
    </nav>
  );
}

export function ScanStatusChip({ status }: { status: string }) {
  const map: Record<string, [string, string]> = {
    completed: ['Completed', 'var(--c-healthy)'],
    partially_completed: ['Partial results', 'var(--c-at-risk)'],
    failed: ['Failed', 'var(--c-dormant)'],
    running: ['Running', 'var(--ink-2)'],
    queued: ['Queued', 'var(--muted)'],
  };
  const [label, color] = map[status] ?? [status, 'var(--muted)'];
  return (
    <span class="chip" style={{ '--c': color }}>
      {label}
    </span>
  );
}

/** Renders `code` spans found in backend messages. */
export function Inline({ text }: { text: string }) {
  const parts = text.split('`');
  return (
    <>
      {parts.map((p, i) => (i % 2 ? <code key={i}>{p}</code> : p))}
    </>
  );
}

export function PageHead({ title, children, actions, crumb }: { title: ComponentChildren; children?: ComponentChildren; actions?: ComponentChildren; crumb?: ComponentChildren }) {
  return (
    <header class="ph">
      <div class="ph__text">
        {crumb && <div class="crumb">{crumb}</div>}
        <h1>{title}</h1>
        {children && <p>{children}</p>}
      </div>
      {actions && <div class="ph__actions">{actions}</div>}
    </header>
  );
}

/** Under a DVI chart: scores from different model versions are not comparable. Renders nothing for a single version. */
export function ModelChangeNote({ versions, subject }: { versions: (string | undefined)[]; subject: string }) {
  const models = [...new Set(versions.filter(Boolean))];
  if (models.length < 2) return null;
  return (
    <p class="small muted" style={{ marginTop: 12 }}>
      {`The scoring model changed during this period (${models.join(', ')}), so a jump may come from the formula and not from ${subject}.`}
    </p>
  );
}
