import { useEffect, useRef } from 'preact/hooks';
import type { VNode } from 'preact';
import { Layout } from './components/Layout';
import { Alerts } from './pages/Alerts';
import { Check } from './pages/Check';
import { Graveyard } from './pages/Graveyard';
import { Overview } from './pages/Overview';
import { PackagePage } from './pages/Package';
import { ProjectPage } from './pages/Project';
import { Projects } from './pages/Projects';
import { ScanPage } from './pages/Scan';
import { Settings } from './pages/Settings';
import { matchPath, useLocation, Link } from './lib/router';
import { useTitle } from './lib/hooks';

type P = Record<string, string>;
const ROUTES: [string, (p: P) => VNode][] = [
  ['/', () => <Overview />],
  ['/scans/:id', (p) => <ScanPage key={p.id} id={p.id} />],
  ['/projects', () => <Projects />],
  ['/projects/:id', (p) => <ProjectPage key={p.id} id={p.id} />],
  ['/packages/:id', (p) => <PackagePage key={p.id} id={p.id} />],
  ['/graveyard', () => <Graveyard />],
  ['/check', () => <Check />],
  ['/alerts', () => <Alerts />],
  ['/settings', () => <Settings />],
];

function NotFound() {
  useTitle('Page not found');
  return (
    <div class="page">
      <h1>Page not found</h1>
      <p class="muted">There is nothing at this address.</p>
      <p><Link class="btn" href="/">Back to overview</Link></p>
    </div>
  );
}

export function App() {
  const { path } = useLocation();
  const first = useRef(true);
  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    window.scrollTo(0, 0);
    document.getElementById('main')?.focus({ preventScroll: true });
  }, [path]);
  let view: VNode = <NotFound />;
  for (const [pattern, render] of ROUTES) {
    const m = matchPath(pattern, path);
    if (m) {
      view = render(m);
      break;
    }
  }
  return <Layout>{view}</Layout>;
}
