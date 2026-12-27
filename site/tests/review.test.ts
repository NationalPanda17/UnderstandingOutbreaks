/** Checked counts, country states, earlier versions of an outbreak page, dated links, rankings and the notice timeline.
 *  The fixture holds two real events; its figures and quotations come from the notices named beside them. */
import { h, render } from 'preact';
import { beforeAll, describe, expect, it, vi } from 'vitest';
import type { Core, EventIdx } from '../src/lib/data';
import { pinSupport, parseRoute, reportUrl } from '../src/lib/app';
import { citeText, pinnedUrl } from '../src/lib/exporters';
import { eventAt, rowAt, whyNoCount } from '../src/lib/eventAt';
import { loadLocale, t } from '../src/lib/i18n';
import type { Prov } from '../src/lib/prov';
import { AppCtx } from '../src/components/SourceChip';
import { CfrNote, EventRow, EventSummary, Unplaced, eventPlaces, ongoingIn, openOutcomes } from '../src/components/Events';
import { CountryStatus, NoticeDots, newlyReported } from '../src/pages/OutbreakPages';
import { rankedPlaces } from '../src/pages/DiseasePages';
import fixture from './fixtures/events.json';

const ebola = (fixture as any)['ebola-cod-202605-69a17d'] as EventIdx & Record<string, any>;
const yf = (fixture as any)['yellow-fever-multi-202611-0b0ef2'] as EventIdx & Record<string, any>;
const names: Record<string, string> = { COD: 'DR Congo', UGA: 'Uganda', KEN: 'Kenya', NGA: 'Nigeria', FRA: 'France' };
const core = {
  manifest: { snapshot_id: '20261226T000000Z', snapshots: [], generated_at: '2026-12-26T00:00:00Z' }, diseases: [], diseaseById: { ebola: { id: 'ebola', names: {} } }, seriesByKey: {}, reconciliation: {},
  sources: { who_don: { id: 'who_don', name: 'WHO', short_name: 'WHO DON', attribution: 'WHO', license: 'x', terms_url: 'https://www.who.int' } },
  places: Object.fromEntries(Object.entries(names).map(([k, name]) => [k, { iso3: k, name, names: { en: name }, region: 'X' }])),
} as unknown as Core;
function draw(node: any): HTMLElement {
  const el = document.createElement('div');
  render(h(AppCtx.Provider, { value: { core, route: parseRoute(new URL('https://x.test/en/outbreak/a')) } as any }, node), el);
  return el;
}
beforeAll(async () => { await loadLocale('en'); });

describe('checked counts', () => {
  it('leaves people with no stated outcome out of the crude fatality ratio, and says how many', () => {
    expect(openOutcomes(ebola)).toBe(2900);                       // 13,392 − 6,710 deaths − 3,782 recoveries
    expect(draw(h(CfrNote, { e: ebola })).textContent).toContain('2,900');
    expect(openOutcomes({ cases: null, deaths: ebola.deaths })).toBeNull();
  });
  it('never prints a figure that nobody has checked', () => {
    const e = { ...ebola, cases: null, deaths: null, what: null, counts_withheld: { deaths: { value: 830, quote: 'a sentence with 830 in it', as_of: '2026-07-10' } } } as any;
    // a list row gives no number at all; the page gives the notice's sentence, marked as unchecked
    const row = draw(h(EventRow, { e })).textContent!;
    expect(row).not.toMatch(/830|13,392|6,710/); expect(row).toContain(t('event.withheld.short'));
    const page = draw(h(EventSummary, { e, core }));
    expect(page.querySelector('[data-testid="withheld"]')!.textContent).toContain(t('event.withheld.deaths'));
    expect(page.querySelector('[data-testid="withheld"] q')!.textContent).toContain('830');
  });
  it('still draws data written before figures were checked', () => {
    const { counts_withheld: _w, country_status: _s, who_statements: _q, ...old } = ebola as any;
    expect(draw(h(EventRow, { e: old })).textContent).toContain('13,392');
    expect(ongoingIn(old)).toEqual([]);
  });
});

describe('where an outbreak is', () => {
  it('is titled by the country where it continues, not by every country that ever had a case', () => {
    expect(ongoingIn(ebola)).toEqual(['COD']);
    expect(eventPlaces(core, ebola)).toContain('DR Congo');
    expect(eventPlaces(core, ebola)).not.toContain('Nigeria');
  });
  it('gives each of the five countries its own state and sentence', () => {
    const rows = draw(h(CountryStatus, { e: ebola })).querySelectorAll('tbody tr');
    expect(rows.length).toBe(5);
    const row = (n: string) => Array.from(rows).find((r) => r.querySelector('th')!.textContent!.includes(n))!.textContent!;
    expect(row('DR Congo')).toContain(t('cstatus.ongoing'));
    expect(row('Uganda')).toContain(t('cstatus.ended'));
    expect(row('Kenya')).toContain(t('cstatus.countdown'));       // 42 days not over: Kenya is not declared free
    expect(row('Kenya')).not.toContain(t('cstatus.ended'));
  });
  it('names events a map cannot place', () => {
    const e = { ...ebola, locations: [] } as any;
    expect(draw(h(Unplaced, { events: [e, ebola] })).querySelectorAll('li').length).toBe(1);
    expect(draw(h(Unplaced, { events: [ebola] })).innerHTML).toBe('');
  });
});

describe('an outbreak page as it was', () => {
  it.each([
    [ebola, '20261119T041612Z', 10668, 5198],
    [ebola, '20261204T091719Z', 11613, 5678],
    [ebola, '20261225T001016Z', 13392, 6710],
  ])('Ebola at %#', (e, snap, cases, deaths) => {
    const { event, row } = eventAt(e as any, snap as string);
    expect([row!.cases, row!.deaths]).toEqual([cases, deaths]);
    expect(event.cases?.value).toBe(cases); expect(event.deaths?.value).toBe(deaths);
    const day = `${(snap as string).slice(0, 4)}-${(snap as string).slice(4, 6)}-${(snap as string).slice(6, 8)}`;
    expect(event.reports.every((r: any) => r.published <= day)).toBe(true);      // nothing from later notices
    for (const v of Object.values(event.country_status ?? {}) as any[]) expect(v.published <= day).toBe(true);
  });
  it('a second event, at each version recorded', () => {
    for (const hrow of yf.history) {
      const { event } = eventAt(yf as any, hrow.snapshot_id);
      expect(event.reports.length).toBeGreaterThan(0);
      if (event.cases) expect(event.cases.value).toBe(hrow.cases);
      expect(event.history.at(-1).snapshot_id).toBe(hrow.snapshot_id);
    }
    expect(rowAt(yf.history, '20200101T000000Z')).toBeNull();
  });
});

describe('the notice timeline', () => {
  it('breaks where suspected counts end and confirmed counts begin, and says so', () => {
    const el = draw(h(NoticeDots, { reports: ebola.reports, sources: core.sources as any }));
    expect(el.querySelector('[data-testid="definition-break"]')).toBeTruthy();
    expect(el.textContent).toMatch(/suspected/i); expect(el.textContent).toMatch(/confirmed/i);
  });
  it('draws no break where one definition is used throughout', () => {
    const same = ebola.reports.filter((r: any) => r.counts?.cases?.case_definition === 'confirmed');
    expect(draw(h(NoticeDots, { reports: same, sources: core.sources as any })).querySelector('[data-testid="definition-break"]')).toBeNull();
  });
});

describe('newly reported cases', () => {
  const c = (data_as_of: string | null, value: number, o = {}) => ({ counts: { cases: { data_as_of, value, case_definition: 'confirmed', scope: ['COD'], review: { action: 'confirmed' }, ...o } } });
  it('subtracts only totals that count the same thing', () => {
    expect(newlyReported([c('2026-11-03', 10668), c('2026-11-17', 11613)])).toEqual([{ from: '2026-11-03', to: '2026-11-17', n: 945, days: 14 }]);
    expect(newlyReported([c('2026-05-27', 906, { case_definition: 'suspected' }), c('2026-06-06', 515)])).toEqual([]);
    expect(newlyReported([c('2026-11-03', 5), c('2026-11-17', 9, { scope: ['COD', 'UGA'] })])).toEqual([]);
    expect(newlyReported([c(null, 5), c('2026-11-17', 9), c('2026-11-20', 9, { review: undefined })])).toEqual([]);
  });
});

describe('a figure that was withdrawn later', () => {
  it('is called withdrawn, not unread, on the page of that date', () => {
    const e = { ...yf, history: [{ snapshot_id: '20261204T055658Z', status: 'reported', cases: null, deaths: null, n_reports: 1, not_checked: ['cases'] }] };
    const { event } = eventAt(e as any, '20261204T055658Z');
    expect(whyNoCount(event, 'cases')).toBe('history.notChecked'); expect(whyNoCount(event, 'deaths')).toBe('outbreak.notStated');
    expect(whyNoCount({ counts_withheld: { deaths: {} } }, 'deaths')).toBe('event.withheld.short');
  });
});

describe('dated links', () => {
  const prov = { title: 't', origin: 'site-derived', sourceIds: ['who_don'], asOf: '2026-12-18', snapshotId: '20261119T041612Z' } as Prov;
  it('promise an earlier version only where the page can show one', () => {
    expect(pinSupport(['place', 'COD'])).toBe('rebuilds'); expect(pinSupport(['outbreak', 'x'])).toBe('event');
    for (const p of [[], ['disease', 'measles'], ['briefing'], ['outbreaks'], ['map']]) expect(pinSupport(p)).toBe('latest');
    expect(pinSupport(['explorer'], new URLSearchParams('tab=events'))).toBe('latest'); expect(pinSupport(['explorer'], new URLSearchParams('d=mpox'))).toBe('rebuilds');
    expect(citeText(core, prov, 'x', undefined, 'S.', '/en/outbreak/x')).toContain('/en/outbreak/x?snapshot=20261119T041612Z');
    const live = citeText(core, prov, 'x', undefined, 'S.', '/en/disease/measles');
    expect(live).not.toContain('snapshot='); expect(live).toContain('latest data');
    window.history.replaceState(null, '', '/en/disease/measles?snapshot=1'); expect(pinnedUrl('2')).not.toContain('snapshot=');
    window.history.replaceState(null, '', '/en/explorer?tab=events'); expect(pinnedUrl('2')).not.toContain('snapshot=');
    window.history.replaceState(null, '', '/en/place/COD'); expect(pinnedUrl('2')).toContain('snapshot=2');
  });
  it('an error report names the page and the data version', () => {
    expect(reportUrl('/en/a', 'S1', { errorReportUrl: 'https://forge.test/r/issues/new' })).toMatch(/issues\/new\?title=Error%20on%20%2Fen%2Fa&body=.*S1/);
    expect(reportUrl('/en/a', 'S1', { contact: 'a@b.test' })).toMatch(/^mailto:a@b\.test\?subject=/);
    expect(reportUrl('/en/a', 'S1', {}, '')).toBe('');
  });
});

describe('areas that belong to no country', () => {
  it('are grey, dashed and named, and have no figure', async () => {
    const box = (x: number, y: number) => ({ type: 'Polygon', coordinates: [[[x, y], [x, y + 8], [x + 8, y + 8], [x + 8, y], [x, y]]] });
    vi.stubGlobal('fetch', async (u: string) => ({ ok: true, json: async () => ({ features: String(u).includes('disputed')
      ? [{ type: 'Feature', properties: { name: 'Abyei', kind: 'undetermined' }, geometry: box(28, 9) }, { type: 'Feature', properties: { name: 'Kosovo', kind: 'outlined' }, geometry: box(20, 42) }]
      : [{ type: 'Feature', properties: { iso3: 'SDN', name: 'Sudan' }, geometry: box(30, 18) }] }) }));
    const { StaticMap } = await import('../src/components/StaticMap');
    const el = draw(h(StaticMap as any, { title: 'm', values: { SDN: 5 }, breaks: [1, 2, 3] }));
    await vi.waitFor(() => expect(el.querySelectorAll('[data-disputed]').length).toBe(2));
    const grey = el.querySelector('[data-disputed="undetermined"]')!;
    expect(grey.getAttribute('fill')).toBe('#c6cacc'); expect(grey.textContent).toBe('Abyei: status not settled; no figure is shown');
    expect(el.querySelector('[data-disputed="outlined"]')!.getAttribute('fill')).toBe('none');
    vi.unstubAllGlobals();
  });
});

describe('rankings', () => {
  const r = (value: number, metric_value: number) => ({ value, metric_value }) as any;
  const latest = { FRA: r(500, 1), COD: r(19, 9), UGA: r(20, 5), KEN: r(0, 0) };
  const nameOf = (k: string) => names[k];
  it('leaves out places with fewer than 20 cases and names them', () => {
    expect(rankedPlaces({ disease: 'measles', map_metric: 'rate', latest }, nameOf)).toMatchObject({ top: [['UGA', {}], ['FRA', {}]], small: ['COD'] });
  });
  it('lists dengue by name', () => {
    expect(rankedPlaces({ disease: 'dengue', map_metric: 'rate', latest }, nameOf).top.map(([k]) => k)).toEqual(['FRA', 'UGA']);
  });
  it('leaves out places with fewer than 100 tested samples from a share of samples, and names them', () => {
    const share = { FRA: { ...r(3, 12), specimens: 400 }, COD: { ...r(30, 60), specimens: 50, few_samples: true }, UGA: { ...r(9, 9), specimens: 100 }, KEN: { ...r(0, 0), specimens: 60, few_samples: true }, NGA: { value: 1, metric_value: null, specimens: 20, few_samples: true } } as any;
    const out = rankedPlaces({ disease: 'influenza', map_metric: 'percent_positive', latest: share }, nameOf);
    expect(out.top.map(([k]) => k)).toEqual(['FRA', 'UGA']);      // three cases do not matter here, the samples do
    expect(out.small).toEqual(['COD', 'KEN']);                     // a share of 0% from few samples is named too
  });
});
