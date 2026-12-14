// Dev-only: screenshots key pages with headless Chrome against `vite preview` + the DEMO FIXTURE mock API.
import puppeteer from 'puppeteer-core';
import { mkdirSync } from 'node:fs';

const BASE = process.env.BASE ?? 'http://127.0.0.1:4173';
const OUT = new URL('../screenshots/', import.meta.url).pathname;
mkdirSync(OUT, { recursive: true });
const widths = (process.env.WIDTHS ?? '1440,390').split(',').map(Number);
const pages = (process.env.PAGES ?? 'overview,projects,project,project-graph,package,package-bad,graveyard,check,alerts,settings,scan').split(',');
const ROUTES = {
  overview: '/', projects: '/projects', project: '/projects/1', 'project-graph': '/projects/1?tab=graph', 'project-scans': '/projects/1?tab=scans',
  package: '/packages/100', 'package-bad': '/packages/102', 'package-thin': '/packages/155', graveyard: '/graveyard', check: '/check', alerts: '/alerts', settings: '/settings',
};
const browser = await puppeteer.launch({ executablePath: '/usr/bin/google-chrome', headless: 'new', args: ['--no-sandbox', '--disable-gpu'] });
for (const w of widths) {
  const page = await browser.newPage();
  const h = w <= 400 ? 800 : 900;
  await page.setViewport({ width: w, height: h, deviceScaleFactor: 1 });
  const errors = [];
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()));
  page.on('pageerror', (e) => errors.push(String(e)));
  for (const name of pages) {
    let route = ROUTES[name];
    if (name === 'scan') {
      const r = await fetch('http://127.0.0.1:8765/api/v1/projects/scan', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ repo_url: 'demo-fixture/empty-repo-fail' }) }).then((x) => x.json());
      route = `/scans/${r.scan_id}`;
    }
    if (!route) continue;
    await page.goto(BASE + route, { waitUntil: 'networkidle0' });
    await new Promise((r) => setTimeout(r, name === 'scan' ? 4500 : name === 'project-graph' ? 800 : 400));
    const overflow = await page.evaluate(() => ({ sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth }));
    if (overflow.sw > overflow.cw) console.log(`OVERFLOW ${name}@${w}: scrollWidth ${overflow.sw} > ${overflow.cw}`);
    await page.screenshot({ path: `${OUT}${name}-${w}.png`, fullPage: true });
  }
  if (errors.length) console.log(`console errors @${w}:`, [...new Set(errors)].slice(0, 5));
  await page.close();
}
await browser.close();
console.log('done ->', OUT);
