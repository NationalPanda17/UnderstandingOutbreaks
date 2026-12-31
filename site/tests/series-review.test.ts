import { beforeAll, expect, it } from 'vitest';
import { loadLocale, t } from '../src/lib/i18n';
import { rankedPlaces } from '../src/pages/DiseasePages';
import { moverText } from '../src/pages/Policies';
import { seriesRows } from '../src/lib/exporters';
import type { Core } from '../src/lib/data';

beforeAll(async () => { await loadLocale('en'); });

it('ranks eligible reporters by positivity, resolving ties by ISO and excluding missing or zero samples', () => {
  const row = { window: ['2026-10-26','2026-11-16'] as [string,string], n_periods: 4, window_periods: 4, metric_value: 64.78, value: 390, detections_paired: 390, specimens: 602, last_period: null, trend: { latest_complete: null } };
  const latest = { ZZZ: { ...row, specimens: 1204, detections_paired: 780 }, BHR: row, AAA: { ...row, n_periods: 1 }, BBB: { ...row, specimens: 0 }, CCC: { ...row, specimens: null } };
  expect(rankedPlaces({ disease: 'influenza', map_metric: 'percent_positive', latest }, k => k).top.map(([k]) => k)).toEqual(['BHR','ZZZ']);
});

it('shares the measured weeks and distinguishes missing inclusion evidence from review outcomes', () => {
  const m = { disease: 'covid19', iso3: 'BRA', period: '2026-11-09', prev_period: '2026-11-02', value: 22562, prev_value: 8551, skey: 'x', change_pct: 163.9, abs_change: 14011 };
  const meta = { period_type: 'W' as const, metric: 'cases', case_definition: 'confirmed' };
  const copy = moverText(m, meta);
  expect(copy).toContain('Nov 9');
  expect(copy).toContain('Nov 2');
  expect(copy).toContain('22,562');
  expect(copy).toContain('8,551');
  expect(copy).toContain('unknown');
  expect(moverText({ ...m, inclusion_reason: 'revised' }, meta)).toContain('Revised');
  expect(t('whosays.none')).toContain('risk assessment');
});

it('exports the reference year separately from the observation and snapshot', () => {
  const core = { places: { AFG: { population: 43844111, population_year: 2025 } }, manifest: { snapshot_id: 'snap' } } as unknown as Core;
  const data = [{id:'x', iso3:'AFG', label:'Afghanistan', ptype:'Y' as const, population:43844111, p:['1960-01-01'], v:[2.023077]}];
  const prov = { title:'Test', snapshotId:'snap', sourceIds:['example'], origin:'site-derived' as const, asOf:null };
  expect(seriesRows(core, data, { ...prov, transforms: ['perCapita'] })[0]).toMatchObject({ population_year:2025, period_start:'1960-01-01', rate_basis:'fixed_reference_population' });
  expect(seriesRows(core, data, prov)[0]).not.toHaveProperty('rate_basis');
});

import { toSeries } from '../src/lib/series';
import { buildSQL } from '../src/workbench/logic';
import { composeExportSVG } from '../src/lib/exporters';

it('does not label old counts with a current denominator', () => {
  const core = { manifest: { snapshot_id:'new' }, seriesByKey:{ k:{ period_type:'Y' } }, places:{ AFG:{ population:43844111, population_year:2025 } } } as unknown as Core;
  const ts = { snapshot_id:'old', disease:'cholera', iso3:'AFG', series:{ k:{p:['1960-01-01'],v:[887]} } };
  expect(toSeries(core,ts,'k','Afghanistan')?.population).toBeNull();
  expect(toSeries(core,{...ts,snapshot_id:'new'},'k','Afghanistan')?.population).toBe(43844111);
  const sql = buildSQL({ dataset:'timeseries', disease:'influenza', columns:['value','rate_per_100k'], filters:[],groupBy:[],aggregate:null,comparableOnly:true, excludeIncomplete:true,snapshot:'old',limit:10 },'base');
  expect(sql).not.toContain('a.value / t.population');
});

it('wraps long rate subtitles in the image and keeps the fixed year accessible', () => {
  const subtitle = 'Afghanistan, '.repeat(20) + 'Fixed population 2025';
  const out = composeExportSVG({width:620,height:280,svg:'<svg/>'}, {title:'Rates',subtitle,sourceLine:'WHO',licenseLine:'terms',asOf:null,shortUrl:'example'});
  expect(out).toContain('<desc>' + subtitle);
  expect(out.match(/font-size="13"/g)?.length).toBeGreaterThan(1);
});

import { moverRow } from '../src/pages/Policies';
import { shownMovers } from '../src/lib/series';
import { chartNumber, chartSeries, mapRateNotes } from '../src/lib/rates';
import { NO_TRANSFORMS } from '../src/lib/transforms';

it('reads stored weekly definitions independently of changed or retired series metadata', () => {
  const m = { disease:'covid19', iso3:'BRA', skey:'k', period:'2026-11-09', prev_period:'2026-11-02', value:22562,
    prev_value:8551, change_pct:163.9, abs_change:14011, period_type:'W' as const, metric:'cases', case_definition:'confirmed' };
  const later = {period_type:'Y' as const, metric:'deaths', case_definition:'unknown'};
  expect(shownMovers([m], () => undefined)).toEqual([m]);
  expect(shownMovers([{...m,period_type:'Y'}], () => 'W')).toEqual([]);
  expect(moverText(m, later)).toContain('confirmed cases');
  expect(moverText(m, later)).toContain('Nov 9');
  const core = {manifest:{snapshot_id:'new'},seriesByKey:{k:later}} as unknown as Core;
  const week = {from:'2026-12-21',to:'2026-12-27',snapshot_id:'old'};
  expect(moverRow(core,m,week)).toMatchObject({release_start:week.from, period_start:m.period,
    comparison_period:m.prev_period,period_type:'W',unit:'cases',source_url:null,publication_date:null});
  expect(moverRow(core,{...m,metric:undefined},week).unit).toBeNull();
});

it('annotates available frozen chart and map rates without substituting current populations', () => {
  const core = {manifest:{snapshot_id:'new'},places:{AFG:{population:43844111,population_year:2025}}} as unknown as Core;
  const s = {id:'x',iso3:'AFG',label:'Afghanistan',ptype:'Y' as const,population:43844111,
    populationSnapshot:'old',populationYear:2025,p:['1960-01-01'],v:[887]};
  const tr = {...NO_TRANSFORMS,perCapita:true};
  const chart = chartSeries(core,s,tr,'old');
  expect(chart.label).toContain('2025');
  expect(chartNumber(chart,chart.v[0]!)).toBe('2.023');
  expect(chart.v[0]).toBeCloseTo(2.023077,6);
  expect(chartSeries(core,s,tr,'new').v).toEqual([null]);
  const o = {snapshot_id:'old',map_metric:'rate_per_100k',latest:{AFG:{}}} as any;
  expect(mapRateNotes(core,o)?.AFG).not.toContain('2025');
  expect(mapRateNotes(core,{...o,snapshot_id:'new'})?.AFG).toContain('2025');
  expect(mapRateNotes(core,{...o,map_metric:'percent_positive'})).toBeUndefined();
});
