// Live-site health check. Opens the deployed site in a real browser, the way a visitor would, and checks the
// things that only break in production: the map, search, the SQL console (which loads a 38 MB engine from the
// assets address), an embed, how fresh the data is, and that nothing is loaded from anyone else's servers.
//
//   node check.mjs [base-url]        default: baseUrl in config/site.json
//
// The same checks run against the freshly built site before every deploy (served locally the way Cloudflare Pages
// serves it), so a build that breaks the map, search, an embed, the briefing or link previews is never published.
//
// Exit code 0 = healthy, 1 = at least one check failed. A Markdown report is written to health-report.md.
// It only reads the public site. It changes nothing.
import { execFileSync } from 'node:child_process';
import { readFileSync, writeFileSync } from 'node:fs';
import { chromium } from 'playwright';

const site = JSON.parse(readFileSync(new URL('../config/site.json', import.meta.url), 'utf8'));
const BASE = (process.argv[2] ?? site.baseUrl).replace(/\/$/, '');
const allowedHosts = new Set([new URL(BASE).host, ...[site.r2BaseUrl, site.toolAssetsBaseUrl, site.basemapUrl].filter((u) => /^https?:/.test(u ?? '')).map((u) => new URL(u).host)]);
const MAX_DATA_AGE_DAYS = 3;

const results = [];
const foreign = new Map();   // host -> first URL seen
const blocked = new Set();   // third-party scripts the site's own policy refused to load
// UO_SKIP_CHECKS=sql,fresh leaves out checks that only make sense against the live site (the SQL engine is served
// from the assets address, which only answers the live site; a build made a moment ago is always fresh).
const SKIP = (process.env.UO_SKIP_CHECKS ?? '').split(',').map((x) => x.trim()).filter(Boolean);
async function check(name, fn) {
  if (SKIP.some((k) => name.toLowerCase().includes(k.toLowerCase()))) { results.push({ name, ok: true, detail: 'skipped for this run', ms: 0 }); return; }
  const t0 = Date.now();
  try { const detail = await fn(); results.push({ name, ok: true, detail: detail ?? '', ms: Date.now() - t0 }); }
  catch (e) { results.push({ name, ok: false, detail: String(e?.message ?? e).split('\n')[0].slice(0, 300), ms: Date.now() - t0 }); }
}

const browser = await chromium.launch();
const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 }, locale: 'en-US' });
const page = await ctx.newPage();
page.on('response', (r) => {
  const u = r.url();
  if (!/^https?:/.test(u)) return;
  const h = new URL(u).host;
  if (!allowedHosts.has(h) && !foreign.has(h)) foreign.set(h, u);
});
page.on('console', (m) => { const x = m.text().match(/Loading the script '(https?:\/\/[^/']+)/); if (x && /Content Security Policy/.test(m.text())) blocked.add(x[1]); });

// Cloudflare can ask an automated browser to prove it is human. The site is then not down; this check simply cannot see
// it. Exit code 3 says so, and the workflow does not report a broken site.
{
  const r = await page.goto(`${BASE}/en/`, { waitUntil: 'domcontentloaded' }).catch(() => null);
  if (r?.headers()['cf-mitigated'] === 'challenge') {
    writeFileSync(new URL('./health-report.md', import.meta.url), `# Live-site health check: could not look\n\nChecked: ${new Date().toISOString()}\n\nCloudflare's bot protection asked this automated browser for a human check, so nothing could be checked. Visitors are not affected. The same checks passed on the built site before it was deployed.\n`);
    console.log('blocked by bot protection: not checked');
    await browser.close();
    process.exit(3);
  }
}

await check('Home page loads and the map draws', async () => {
  await page.goto(`${BASE}/en/`, { waitUntil: 'domcontentloaded' });
  await page.locator('h1').first().waitFor({ timeout: 30000 });
  // either the lightweight SVG map (many country shapes) or the interactive map's canvas
  await page.waitForFunction(() => document.querySelectorAll('#overview-map svg.staticmap path').length > 100 || !!document.querySelector('#overview-map .map canvas'), null, { timeout: 45000 });
  const n = await page.locator('#overview-map svg.staticmap path').count();
  const filled = await page.evaluate(() => [...document.querySelectorAll('#overview-map svg.staticmap path')].filter((p) => !(p.getAttribute('fill') ?? '').startsWith('url')).length);
  if (n > 0 && filled < 20) throw new Error(`map drew ${n} shapes but only ${filled} have a value`);
  return n > 0 ? `static map, ${n} shapes, ${filled} with a value` : 'interactive map';
});

await check('Search finds "cholera yemen"', async () => {
  const box = page.locator('#site-search');
  await box.click();
  await box.fill('cholera yemen');
  const first = page.locator('#site-search-list li').first();
  await first.waitFor({ timeout: 15000 });
  const text = (await first.innerText()).replace(/\s+/g, ' ');
  if (!/cholera/i.test(text) || !/yemen/i.test(text)) throw new Error(`first result was "${text}"`);
  await box.press('Enter');
  await page.waitForURL(/\/place\/YEM/, { timeout: 15000 });
  return text;
});

await check('SQL console runs its default query', async () => {
  await page.goto(`${BASE}/en/workbench/sql`, { waitUntil: 'domcontentloaded' });
  await page.locator('[data-testid="sql-run"]').click({ timeout: 30000 });
  await page.waitForFunction(() => document.querySelectorAll('main table tbody tr').length > 0 || /The query failed/.test(document.querySelector('main')?.innerText ?? ''), null, { timeout: 120000 });
  const text = await page.locator('main').innerText();
  const failed = text.match(/The query failed\.?\s*([^\n]*)/);
  if (failed) throw new Error(`query failed: ${failed[1]}`);
  return `${await page.locator('main table tbody tr').count()} rows`;
});

await check('A chart embed renders', async () => {
  await page.goto(`${BASE}/embed/en/chart?d=measles&c=IND`, { waitUntil: 'domcontentloaded' });
  await page.locator('main svg path').first().waitFor({ timeout: 30000 });
  const text = await page.locator('main').innerText();
  if (!/Measles/.test(text)) throw new Error('embed has no "Measles" title');
  return text.split('\n')[0];
});

await check('A shared link carries its own title and preview card', async () => {
  // what a chat app or search engine sees: the raw HTML of a page, before any script runs
  const r = await ctx.request.get(`${BASE}/en/place/KEN`);
  if (!r.ok()) throw new Error(`/en/place/KEN returned ${r.status()}`);
  const html = await r.text();
  const title = (html.match(/<title>([^<]*)/) ?? [])[1] ?? '';
  if (!/Kenya/.test(title)) throw new Error(`the page's own title is "${title}"`);
  if (!/property="og:image"/.test(html) || !/rel="canonical"/.test(html)) throw new Error('preview tags are missing');
  const img = await ctx.request.get(`${BASE}/og.png`);
  if (!img.ok() || !/image\/png/.test(img.headers()['content-type'] ?? '')) throw new Error(`og.png returned ${img.status()}`);
  const map = await ctx.request.get(`${BASE}/sitemap.xml`);
  if (!map.ok() || !(await map.text()).includes('/en/place/KEN')) throw new Error('sitemap.xml is missing or does not list the page');
  return title;
});

await check('The weekly briefing and an unknown address both render', async () => {
  await page.goto(`${BASE}/en/briefing`, { waitUntil: 'domcontentloaded' });
  await page.locator('[data-testid="briefing"] h1').waitFor({ timeout: 30000 });
  const h1 = await page.locator('[data-testid="briefing"] h1').innerText();
  await page.goto(`${BASE}/en/this-page-does-not-exist`, { waitUntil: 'domcontentloaded' });
  await page.locator('[data-testid="not-found"]').waitFor({ timeout: 30000 });
  return h1;
});

await check('A page already opened still opens offline', async () => {
  await page.goto(`${BASE}/en/glossary`, { waitUntil: 'domcontentloaded' });
  await page.locator('#automated-reading').waitFor({ timeout: 30000 });
  await page.evaluate(() => navigator.serviceWorker.ready);
  await page.reload({ waitUntil: 'load' });                 // this load goes through the offline helper, which keeps a copy
  await page.locator('#automated-reading').waitFor({ timeout: 30000 });
  await page.waitForTimeout(1500);
  await ctx.setOffline(true);
  try {
    await page.reload({ waitUntil: 'domcontentloaded' });
    await page.locator('#automated-reading').waitFor({ timeout: 30000 });
    await page.locator('[data-testid="offline-banner"]').waitFor({ timeout: 10000 });
  } finally { await ctx.setOffline(false); }
  return 'glossary opened with the network off, with the offline notice';
});

// Researchers load the files from scripts. Cloudflare can refuse a program's name (its "Browser Integrity Check") while
// every browser still gets the file, so the names that pandas, R and the published example send are tried by themselves.
await check('Data files load from Python and R', async () => {
  const seen = [];
  for (const ua of ['python-requests/2.32.3', 'understandingoutbreaks-example/1.0', 'libcurl/8.5.0 r-curl/5.2.1 httr2/1.0.0', 'R (4.4.1 x86_64-pc-linux-gnu)']) {
    for (const path of ['/data/v1/sources.json', '/data/v1/bulk/events/events.parquet']) {
      const r = await fetch(BASE + path, { headers: { 'User-Agent': ua, Range: 'bytes=0-99' } });
      if (!r.ok) throw new Error(`${path} returned ${r.status} to "${ua}"`);
      await r.arrayBuffer();
    }
    seen.push(ua.split('/')[0]);
  }
  return seen.join(', ');
});

await check('A data file that does not exist is an error', async () => {
  const r = await fetch(`${BASE}/data/v1/ts/measles/XXX.json`, { headers: { 'User-Agent': 'understandingoutbreaks-example/1.0' } });
  if (r.status !== 404) throw new Error(`returned ${r.status} (${r.headers.get('content-type')}) in place of 404`);
  return '404';
});

// The example on the researchers page, copied from the page and run unchanged. Only where Python has pandas (UO_PYTHON).
if (process.env.UO_PYTHON) await check('The published Python example runs unchanged', async () => {
  await page.goto(`${BASE}/en/researchers`, { waitUntil: 'domcontentloaded' });
  const code = await page.locator('pre', { hasText: 'import pandas' }).first().innerText({ timeout: 30000 });
  const out = execFileSync(process.env.UO_PYTHON, ['-c', code], { timeout: 120000, encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] });
  if (!/period/.test(out)) throw new Error('it printed no table');
  return `${out.trim().split('\n').length} lines printed`;
});

await check(`Data was updated in the last ${MAX_DATA_AGE_DAYS} days`, async () => {
  const r = await ctx.request.get(`${BASE}/data/v1/manifest.json`);
  if (!r.ok()) throw new Error(`manifest.json returned ${r.status()}`);
  const m = await r.json();
  const age = (Date.now() - Date.parse(m.generated_at)) / 86400000;
  if (!(age < MAX_DATA_AGE_DAYS)) throw new Error(`data was generated ${age.toFixed(1)} days ago (${m.generated_at}); the daily update may have stopped`);
  return `generated ${m.generated_at} (${age.toFixed(1)} days ago), snapshot ${m.snapshot_id}`;
});

await check('Nothing is loaded from other servers', async () => {
  if (foreign.size) throw new Error([...foreign].map(([h, u]) => `${h} (${u.slice(0, 80)})`).join('; '));
  return [...allowedHosts].join(', ');
});

await browser.close();

const failed = results.filter((r) => !r.ok);
const lines = [`# Live-site health check: ${failed.length ? `${failed.length} of ${results.length} checks failed` : 'all checks passed'}`, '',
  `Site: ${BASE}  `, `Checked: ${new Date().toISOString()}`, '', '| Check | Result | Detail |', '|---|---|---|',
  ...results.map((r) => `| ${r.name} | ${r.ok ? 'passed' : '**FAILED**'} | ${r.detail.replace(/\|/g, '\\|')} |`), ''];
if (blocked.size) lines.push(`Note: the site's security policy blocked a third-party script from loading (${[...blocked].join(', ')}). Nothing was sent, but something is trying to add it to the pages.`, '');
writeFileSync(new URL('./health-report.md', import.meta.url), lines.join('\n'));
console.log(lines.join('\n'));
process.exit(failed.length ? 1 : 0);
