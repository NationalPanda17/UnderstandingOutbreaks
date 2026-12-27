/** Every data table has a name and column headers that a screen reader can announce. */
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { nameTables, watchTables } from '../src/lib/a11y';

const nameOf = (el: Element) => el.getAttribute('aria-label') ?? (el.getAttribute('aria-labelledby') ?? '').split(' ').map((id) => document.getElementById(id)?.textContent ?? '').join(' ');
const put = (html: string) => { document.body.innerHTML = `<main id="main">${html}</main>`; return document.getElementById('main')!; };
const TABLE = '<div class="tablewrap" tabindex="0"><table class="data"><thead><tr><th scope="col">Place</th></tr></thead></table></div>';
afterEach(() => { document.body.innerHTML = ''; });

describe('table names', () => {
  it('takes the nearest heading above the table in the same card, for the table and its scrolling box', () => {
    const m = put(`<h1>Influenza</h1><section class="card"><h2>Highest</h2>${TABLE}<h2>After</h2></section><section class="card"><h2>Other</h2></section>`);
    nameTables(m);
    expect(nameOf(m.querySelector('table')!)).toBe('Highest');
    expect(nameOf(m.querySelector('.tablewrap')!)).toBe('Highest');
    expect(m.querySelector('.tablewrap')!.getAttribute('role')).toBe('region');
  });
  it('falls back to the page heading, also on a page without <main> (the embeds)', () => {
    const m = put(`<h1>Data quality</h1>${TABLE}`);
    nameTables(m);
    expect(nameOf(m.querySelector('table')!)).toBe('Data quality');
    document.body.innerHTML = `<div id="app"><div class="wrap"><h1>Embed</h1>${TABLE}</div></div>`;
    nameTables(document.getElementById('app')!);
    expect(nameOf(document.querySelector('table')!)).toBe('Embed');
  });
  it('ignores the headings of other boxes above the table, such as a help text that opens', () => {
    const m = put(`<h1>Page</h1><section><h2>Places</h2><details><summary>How to read this</summary><h3>Help</h3></details>${TABLE}</section><section><h2>Elsewhere</h2></section>${TABLE}<details><summary>Changes</summary>${TABLE}</details>`);
    nameTables(m);
    expect(Array.from(m.querySelectorAll('table')).map(nameOf)).toEqual(['Places', 'Page', 'Changes']);
  });
  it('keeps a caption and a name that is already there', () => {
    const m = put(`<h1>Page</h1><div class="tablewrap" role="region" aria-label="Box"><table class="data"><caption>Results</caption></table></div><table class="data" aria-label="Own"></table>`);
    nameTables(m);
    const [a, b] = Array.from(m.querySelectorAll('table'));
    expect(a.hasAttribute('aria-labelledby')).toBe(false);
    expect(nameOf(m.querySelector('.tablewrap')!)).toBe('Box');
    expect(b.hasAttribute('aria-labelledby')).toBe(false);
    expect(nameOf(b)).toBe('Own');
  });
  it('gives each table its own name and never reuses an id', () => {
    const m = put(`<h1 id="tbl-h-1">Page</h1><section><h2>One</h2>${TABLE}</section><section><h2>Two</h2>${TABLE}</section>`);
    nameTables(m);
    expect(Array.from(m.querySelectorAll('table')).map(nameOf)).toEqual(['One', 'Two']);
    const ids = Array.from(document.querySelectorAll('[id]')).map((e) => e.id);
    expect(new Set(ids).size).toBe(ids.length);
  });
  it('names a table again when its heading was replaced, and tables that arrive later', async () => {
    const m = put(`<section><h2>Old</h2>${TABLE}</section>`);
    const stop = watchTables(m);
    expect(nameOf(m.querySelector('table')!)).toBe('Old');
    const h = document.createElement('h2'); h.textContent = 'New'; m.querySelector('h2')!.replaceWith(h);
    m.insertAdjacentHTML('beforeend', `<section><h2>Later</h2>${TABLE}</section>`);
    await vi.waitFor(() => expect(Array.from(m.querySelectorAll('table')).map(nameOf)).toEqual(['New', 'Later']));
    expect(Array.from(m.querySelectorAll('.tablewrap')).map(nameOf)).toEqual(['New', 'Later']);
    stop();
  });
});

it('every header cell in the source says what it heads', () => {
  const files = (dir: string): string[] => readdirSync(dir, { withFileTypes: true }).flatMap((e) => (e.isDirectory() ? files(join(dir, e.name)) : e.name.endsWith('.tsx') ? [join(dir, e.name)] : []));
  const bare = files(join(process.cwd(), 'src')).flatMap((f) => (readFileSync(f, 'utf8').match(/<th(?=[\s>/])[^>]*>/g) ?? []).filter((x) => !x.includes('scope=')).map((x) => `${f}: ${x}`));
  expect(bare).toEqual([]);
});
