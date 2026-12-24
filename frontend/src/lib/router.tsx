import type { ComponentChildren } from 'preact';
import { useEffect, useState } from 'preact/hooks';

export type Query = Record<string, string>;
type QueryIn = Record<string, string | number | boolean | null | undefined>;

export function parseQuery(search: string): Query {
  const out: Query = {};
  const s = search.startsWith('?') ? search.slice(1) : search;
  if (!s) return out;
  for (const part of s.split('&')) {
    if (!part) continue;
    const i = part.indexOf('=');
    const k = i < 0 ? part : part.slice(0, i);
    const v = i < 0 ? '' : part.slice(i + 1);
    try {
      out[decodeURIComponent(k.replace(/\+/g, ' '))] = decodeURIComponent(v.replace(/\+/g, ' '));
    } catch {
      /* skip malformed pair */
    }
  }
  return out;
}

export function stringifyQuery(q: QueryIn): string {
  const parts: string[] = [];
  for (const [k, v] of Object.entries(q)) {
    if (v === undefined || v === null || v === '') continue;
    parts.push(`${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`);
  }
  return parts.length ? `?${parts.join('&')}` : '';
}

export function matchPath(pattern: string, path: string): Record<string, string> | null {
  const a = pattern.split('/').filter(Boolean);
  const b = path.split('/').filter(Boolean);
  if (a.length !== b.length) return null;
  const params: Record<string, string> = {};
  for (let i = 0; i < a.length; i++) {
    if (a[i].startsWith(':')) {
      try {
        params[a[i].slice(1)] = decodeURIComponent(b[i]);
      } catch {
        return null;
      }
    } else if (a[i] !== b[i]) return null;
  }
  return params;
}

/** Package page, at the version a project uses when that is known. */
export function packagePath(id: number, version?: string | null): string {
  return `/packages/${id}${stringifyQuery({ version })}`;
}

const EVENT = 'gd:navigate';

export interface Loc {
  path: string;
  search: string;
  query: Query;
}

function read(): Loc {
  const { pathname, search } = window.location;
  return { path: pathname, search, query: parseQuery(search) };
}

export function navigate(to: string, opts: { replace?: boolean } = {}): void {
  const cur = window.location.pathname + window.location.search;
  if (to === cur && !opts.replace) return;
  if (opts.replace) window.history.replaceState(null, '', to);
  else window.history.pushState(null, '', to);
  window.dispatchEvent(new Event(EVENT));
}

/** Merge a patch into the current query string (empty values remove the key) and replace the URL. */
export function setQuery(patch: QueryIn, opts: { replace?: boolean } = { replace: true }): void {
  const next: QueryIn = { ...parseQuery(window.location.search), ...patch };
  navigate(window.location.pathname + stringifyQuery(next), opts);
}

export function useLocation(): Loc {
  const [loc, setLoc] = useState<Loc>(read);
  useEffect(() => {
    const on = () => setLoc(read());
    window.addEventListener('popstate', on);
    window.addEventListener(EVENT, on);
    on();
    return () => {
      window.removeEventListener('popstate', on);
      window.removeEventListener(EVENT, on);
    };
  }, []);
  return loc;
}

export function Link({ href, children, onClick, ...rest }: preact.AnchorHTMLAttributes<HTMLAnchorElement> & { href: string; children?: ComponentChildren }) {
  return (
    <a
      href={href}
      {...rest}
      onClick={(e) => {
        onClick?.(e as never);
        if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
        if (rest.target && rest.target !== '_self') return;
        e.preventDefault();
        navigate(href);
      }}
    >
      {children}
    </a>
  );
}
