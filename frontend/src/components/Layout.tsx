import type { ComponentChildren } from 'preact';
import { useEffect, useState } from 'preact/hooks';
import { ALERTS_CHANGED, getNotifications } from '../api/endpoints';
import { onTokenChange, onUnauthorized, setToken } from '../api/auth';
import { useInterval } from '../lib/hooks';
import { Link, useLocation } from '../lib/router';
import { Icon } from './ui';

const NAV = [
  { href: '/', label: 'Overview', icon: 'overview' },
  { href: '/projects', label: 'Projects', icon: 'projects' },
  { href: '/graveyard', label: 'Graveyard', icon: 'graveyard' },
  { href: '/check', label: 'Check a package', icon: 'check' },
  { href: '/alerts', label: 'Alerts', icon: 'alerts' },
  { href: '/settings', label: 'Settings', icon: 'settings' },
];

function isActive(href: string, path: string) {
  if (href === '/') return path === '/';
  if (href === '/projects') return path.startsWith('/projects') || path.startsWith('/scans');
  if (href === '/graveyard') return path.startsWith('/graveyard');
  return path === href || path.startsWith(href + '/');
}

function useUnread(): number {
  const [n, setN] = useState(0);
  const load = () => {
    getNotifications(true)
      .then((r) => setN(r.items.length))
      .catch(() => {});
  };
  useEffect(() => {
    load();
    window.addEventListener(ALERTS_CHANGED, load);
    const off = onTokenChange(load);
    return () => {
      window.removeEventListener(ALERTS_CHANGED, load);
      off();
    };
  }, []);
  useInterval(load, 60_000);
  return n;
}

function NavList({ path, unread }: { path: string; unread: number }) {
  return (
    <nav class="nav" aria-label="Main">
      {NAV.map((i) => (
        <Link key={i.href} href={i.href} aria-current={isActive(i.href, path) ? 'page' : undefined}>
          <Icon name={i.icon} />
          {i.label}
          {i.href === '/alerts' && unread > 0 && (
            <span class="badge" aria-label={`${unread} unread`}>
              {unread > 99 ? '99+' : unread}
            </span>
          )}
        </Link>
      ))}
    </nav>
  );
}

const Mark = () => (
  <svg width="26" height="26" viewBox="0 0 32 32" aria-hidden="true">
    <rect width="32" height="32" rx="4" fill="#1e2227" />
    <path d="M9 25V13a7 7 0 0 1 14 0v12z" fill="none" stroke="#eceef1" stroke-width="2" />
    <path d="M13 17h6M16 14v6" stroke="#eceef1" stroke-width="2" />
  </svg>
);

function TokenPrompt() {
  const [show, setShow] = useState(false);
  const [val, setVal] = useState('');
  useEffect(() => onUnauthorized(() => setShow(true)), []);
  if (!show) return null;
  return (
    <form
      class="notice notice--bad token-bar"
      style={{ marginBottom: 24 }}
      onSubmit={(e) => {
        e.preventDefault();
        if (!val.trim()) return;
        setToken(val.trim());
        window.location.reload();
      }}
    >
      <div>
        <b>This server requires an API token.</b>
        <p>Enter the value of the server's API token setting. It is stored in this browser only and sent as a Bearer token.</p>
      </div>
      <div class="row">
        <div class="field grow">
          <label for="tok">API token</label>
          <input id="tok" class="input mono" type="password" autoComplete="off" value={val} onInput={(e) => setVal((e.target as HTMLInputElement).value)} />
        </div>
        <button class="btn btn--primary" type="submit">
          Save token
        </button>
      </div>
    </form>
  );
}

export function Layout({ children }: { children: ComponentChildren }) {
  const { path } = useLocation();
  const unread = useUnread();
  const [open, setOpen] = useState(false);
  useEffect(() => setOpen(false), [path]);
  useEffect(() => {
    if (!open) return;
    const k = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false);
    window.addEventListener('keydown', k);
    return () => window.removeEventListener('keydown', k);
  }, [open]);
  return (
    <>
      <a class="skip" href="#main" onClick={(e) => { e.preventDefault(); document.getElementById('main')?.focus(); }}>
        Skip to content
      </a>
      <div class="shell">
        <aside class="side">
          <Link href="/" class="brand" aria-label="Graveyard of Dependencies, overview">
            <Mark />
            <span>
              Graveyard of
              <br />
              Dependencies
            </span>
          </Link>
          <NavList path={path} unread={unread} />
          <p class="side__foot">Your dependencies have a lifecycle. Know when it's ending.</p>
        </aside>
        <div>
          <header class="topbar">
            <Link href="/" class="brand" style={{ padding: 0 }} aria-label="Graveyard of Dependencies, overview">
              <Mark />
              <span>Graveyard of Dependencies</span>
            </Link>
            <button class="btn btn--sm" type="button" aria-expanded={open} aria-controls="mobile-menu" onClick={() => setOpen(!open)}>
              <Icon name={open ? 'close' : 'menu'} size={16} />
              Menu{unread > 0 && !open ? ` (${unread > 99 ? '99+' : unread})` : ''}
            </button>
          </header>
          {open && (
            <div class="menu" id="mobile-menu">
              <NavList path={path} unread={unread} />
            </div>
          )}
          <main class="main" id="main" tabIndex={-1}>
            <TokenPrompt />
            {children}
          </main>
        </div>
      </div>
    </>
  );
}
