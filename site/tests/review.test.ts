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
    expect(openOutcomes(ebola)).toBeNull(); // legacy qualifiers unavailable
    const exact = { ...ebola, cases:{ ...ebola.cases!, qualifier:'exact' }, deaths:{ ...ebola.deaths!, qualifier:'exact' } };
    expect(openOutcomes(exact)).toBe(2900);                       // 13,392 − 6,710 deaths − 3,782 recoveries
    expect(draw(h(CfrNote, { e: exact })).textContent).toContain('2,900');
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
    expect(row('Kenya')).toContain(t('cstatus.undated')); // No current outcome inferred without a reviewed milestone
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
  const c = (data_as_of: string | null, value: number, o = {}) => ({ counts: { cases: { data_as_of, value, qualifier: 'exact', population: 'same reviewed cohort', period_start:'2026-01-01', case_definition: 'confirmed', scope: ['COD'], review: { action: 'confirmed' }, ...o } } });
  it('subtracts only totals that count the same thing', () => {
    expect(newlyReported([c('2026-11-03', 10668), c('2026-11-17', 11613)])).toEqual([{ from: '2026-11-03', to: '2026-11-17', n: 945, days: 14 }]);
    expect(newlyReported([c('2026-05-27', 906, { case_definition: 'suspected' }), c('2026-06-06', 515)])).toEqual([]);
    expect(newlyReported([c('2026-11-03', 5), c('2026-11-17', 9, { scope: ['COD', 'UGA'] })])).toEqual([]);
    expect(newlyReported([c('2026-11-03', 5, {population:null}), c('2026-11-17', 9, {population:null})])).toEqual([]);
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
  const r = (value: number, metric_value: number) => ({ value, metric_value, n_periods: 4, detections_paired: value }) as any;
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

describe('qualified measures and dated status', () => {
  it('preserves the DON637 bound in legacy cards and new citations', async () => {
    const { eventStatement } = await import('../src/components/Events');
    const { countText, bound } = await import('../src/lib/counts');
    expect(draw(h(EventRow, { e: yf })).querySelector('dl')?.textContent).toContain('at least 43');
    expect(eventStatement(core, yf)).toContain('at least 43');
    expect(countText({ value: 0, qualifier: 'exact' })).toBe('0');
    expect(countText(null)).toBe('–');
    const three = { value: 3, quote: 'China notified WHO of 3 confirmed cases.' };
    expect([countText(three), bound(three)]).toEqual(['3', 'unknown']);   // plain in text, still marked in downloads
    expect(countText({ value: 1500, quote: 'More than 1,500 cases were reported.' })).toBe('at least 1,500');
    expect(countText({ value: 40, quote: 'Nearly 40 cases were reported.' })).toBe('about 40');
    expect(countText({ value: 4, qualifier: 'maximum' })).toBe('at most 4');
    expect(countText({ value: 4, qualifier: 'approximate' })).toBe('about 4');
    expect(openOutcomes({ ...ebola, deaths: { ...ebola.deaths!, qualifier: 'minimum' } })).toBeNull();
  });
  it('distinguishes unknown geography from an explicit global report', () => {
    expect(eventPlaces(core, { ...yf, countries: [] })).toBe('place not identified');
    expect(eventPlaces(core, { ...yf, countries: [], geographic_scope: 'who_afr' })).toBe('WHO African Region');
    const wide = draw(h(EventSummary, { e: { ...yf, countries: [], geographic_scope: 'who_afr' }, core })).textContent;
    expect(wide).toContain('about Yellow fever, first on'); expect(wide).not.toContain('concerning');
    expect(eventPlaces(core, { ...yf, countries: [], geographic_scope: 'global' })).toBe('global');
  });
  it('gives an earlier day the area only when that day had the same notices', async () => {
    const { eventAt } = await import('../src/lib/eventAt');
    const rep = (id: string, published: string) => ({ report_id: id, published, source_id: 'test', counts: {} });
    const e = { first_report: '2026-01-01', geographic_scope: 'global', reports: [rep('a', '2026-01-01'), rep('b', '2026-02-01')],
      history: [{ snapshot_id: '20260102T000000Z', status: 'reported', cases: null, deaths: null, n_reports: 1, last_report: '2026-01-01' },
        { snapshot_id: '20260202T000000Z', status: 'reported', cases: null, deaths: null, n_reports: 2, last_report: '2026-02-01' }] };
    expect(eventAt(e, '20260103T000000Z').event.geographic_scope).toBe('unknown');
    expect(eventAt(e, '20260203T000000Z').event.geographic_scope).toBe('global');
  });
  it('never treats the Kenya milestone as closure', async () => {
    const { statusKey } = await import('../src/lib/counts');
    const v = { status: 'countdown', milestone: '2026-12-23' };
    expect(['22', '23', '24'].map(day => statusKey(v, '2026-12-' + day))).toEqual(['countdown', 'unverified', 'unverified']);
    expect(statusKey({ ...v, status: 'ended' }, '2026-12-25')).toBe('ended');
  });
});

it('refreshes an open conditional status after midnight while a pinned date stays fixed', async () => {
  const { act } = await import('preact/test-utils');
  const { useStatusDay } = await import('../src/lib/statusDay');
  const host = document.createElement('div');
  function Days() { return h('p', null, useStatusDay() + '/' + useStatusDay('20261222T170000Z')); }
  vi.useFakeTimers();
  try {
    vi.setSystemTime(new Date('2026-12-22T23:59:59Z'));
    act(() => { render(h(Days, {}),host); });
    expect(host.textContent).toBe('2026-12-22/2026-12-22');
    act(() => { vi.advanceTimersByTime(1500); });
    expect(host.textContent).toBe('2026-12-23/2026-12-22');
  } finally {
    render(null, host);
    vi.useRealTimers();
  }
});

it('does not backfill newer geographic or review metadata when the old row only saved a value', () => {
  const event = { reports: [{ published:'2026-12-01', report_id:'test', counts:{ cases:{
    value:4, population:'new', scope:['AAA'], qualifier:'exact', quote:'four cases',
    review:{action:'confirmed',date:'2026-12-22'}
  } } }], history:[{snapshot_id:'20261202T000000Z',cases:4, status:'reported', n_reports:1}],
    country_status:{AAA:{status:'ended',report_id:'test',reviewed:'2026-12-22'}} };
  const result = eventAt(event as any,'20261203T000000Z').event;
  expect(result.cases.value).toBe(4);
  expect(result.cases.population).toBeUndefined();
  expect(result.cases.scope).toBeUndefined();
  expect(result.cases.review).toBeUndefined();
  expect(result.country_status).toEqual({});
});

it('does not attach later revisions to an earlier dated report in a release', () => {
  const base = { reports: [
    { published:'2026-12-01', report_id:'a', counts:{ cases:{value:18, quote:'18 cases', review:{action:'confirmed',date:'2026-12-20'}} } },
    { published:'2026-12-01', report_id:'b', counts:{ cases:{value:4, quote:'4 cases'} } }
  ], history:[{snapshot_id:'20261202T000000Z',cases:4, status:'reported', n_reports:1, report_ids:['b'],
    country_status:{AAA:{status:'countdown',milestone:'2026-12-23', report_id:'b'}}}],
    country_status:{AAA:{status:'ended',report_id:'b',reviewed:'2026-12-24'}} };
  const result = eventAt(base as any,'20261203T000000Z').event;
  expect(result.reports.map((r:any)=>r.report_id)).toEqual(['b']);
  expect(result.country_status.AAA.status).toBe('countdown');
  expect(result.cases.value).toBe(4);
});

it('keeps the qualifying clause and measure context on both export paths', async () => {
  const { bound, eventMeasures, statusSentence } = await import('../src/lib/counts');
  expect(statusSentence({status_quote:'ongoing outbreaks affecting A,', last_report:'2026-12-18',
    what:{published:'2026-12-18',quote:'Reported ongoing outbreaks affecting A, B and C.'}})).toContain('B and C.');
  const row = eventMeasures(yf);
  expect(row.deaths_qualifier).toBe('minimum');
  expect(row.deaths_report_id).toBe(yf.deaths?.report_id);
  expect(row.deaths_source).toBe(yf.deaths?.url);
  expect(bound({value:43, quote:'At least 43 deaths among 43 cases.'})).toBe('unknown');
  expect(bound({value:43, quote:'About 43.5% were reported.'})).toBe('unknown');
  expect(bound({value:1230, quote:'At most 1,230 cases.'})).toBe('maximum');
});

it('does not replay a newly qualified sentence as historical wording', async () => {
  const { bound } = await import('../src/lib/counts');
  const release = '20261202T000000Z';
  const { event } = eventAt({ history:[{snapshot_id:release, cases:4, report_ids:['a'], measure_metadata:{
    cases:{report_id:'a', review:{action:'confirmed', date:'2026-12-02'}} }}],
    reports:[{report_id:'a', published:'2026-12-01', counts:{cases:{value:4, sentence:'at least 4 cases'}}}]
  } as any, release);
  expect(event.cases.value).toBe(4);
  expect(bound(event.cases)).toBe('unknown');
  expect(event.cases.quote).toBeUndefined();
});

it('does not subtract rejected, pending, or undated-start counts', () => {
  const reading = (value:number, action:string, period_start?:string) => ({counts:{cases:{
    value, review:{action}, population:'cohort', qualifier:'exact', scope:['COD'], period_start,
    case_definition:'confirmed', data_as_of:'2026-12-0'+value}}});
  for (const action of ['pending','rejected']) {
    expect(newlyReported([reading(1,'confirmed','2026-01-01'), reading(2,action,'2026-01-01')])).toEqual([]);
  }
  expect(newlyReported([reading(1,'confirmed'), reading(2,'confirmed')])).toEqual([]);
});

it('does not turn a lower bound on recoveries into exact open outcomes', () => {
  const quote='10 cases with 3 deaths and at least 4 recoveries.';
  const c={quote,qualifier:'exact',report_id:'same'};
  expect(openOutcomes({cases:{...ebola.cases!, ...c, value:10}, deaths:{...ebola.deaths!, ...c, value:3}})).toBeNull();
});

it('never plots a pending numeric candidate as a checked observation', () => {
  const reports = ['pending','confirmed'].map((action,i) => ({
    report_id:action,published:'2026-12-0'+(i+1),source_id:'who_don',title:'TEST DATA',
    counts:{cases:{value:i ? 123 : 987, review:{action}, case_definition:'confirmed', qualifier:'exact', quote:'test'}}
  }));
  const marks = draw(h(NoticeDots,{reports,sources:core.sources as any})).querySelectorAll('g[role=img]');
  expect(marks[0].getAttribute('aria-label')).not.toContain('987');
  expect(marks[1].getAttribute('aria-label')).toContain('123');
});

describe('vaccination coverage', () => {
  it('shows a gap and a reason where WHO gives 0, never 0%', async () => {
    const { CoverageCard, yearRanges } = await import('../src/components/Coverage');
    expect(yearRanges([2000, 2001, 2002, 2003, 2008])).toBe('2000–2003, 2008');
    const ind = (key: string) => ({ key, url: 'https://data.who.int/' + key, file_url: 'https://example.org', file_modified: 'Tue, 15 Jul 2025 12:47:06 GMT' });
    const f = { years: [2022, 2023, 2024], checked_at: null, source_ids: ['who_immunization_coverage'], snapshot_id: 's', indicators: [ind('dtp3'), ind('mcv2')],
      places: { COD: { dtp3: { values: [65, 60, 65], zero_years: [] }, mcv2: { values: [null, null, null], zero_years: [2022, 2023, 2024] } } } };
    const el = draw(h(CoverageCard, { f, iso3: 'COD', name: 'DR Congo', snapshot: 's' }));
    expect(el.textContent).toContain('65%'); expect(el.textContent).toContain('no figure is shown for 2022–2024'); expect(el.textContent).toContain('Jul 15, 2025');
    expect(el.textContent).not.toMatch(/(^|[^0-9])0%/);
    expect(draw(h(CoverageCard, { f, iso3: 'FRA', name: 'France', snapshot: 's' })).textContent).toBe('');
  });
});
