import { expect, test } from 'vitest';
import { changeAt, savedCitation } from '../src/lib/figure';
const snapshots = ['20261216T202149Z','20261222T124008Z','20261226T170402Z'];
test('TEST DATA / replay versions separately with no current metadata', () => {
  const history: [number, number | null][] = [[0,221],[1,259],[2,null]];
  const records = snapshots.map(snapshot => changeAt(snapshots,history,snapshot));
  expect(records.map(r => r?.value)).toEqual([221,259,null]);
  expect(records.map(r => r?.change_type)).toEqual(['first_observed','revised','withdrawn']);
  expect(changeAt(snapshots,history,'missing')).toBeNull();
  expect(changeAt(snapshots,[[1,0]],snapshots[0])).toBeNull();
  expect(changeAt(snapshots,[[1,0]],snapshots[1])?.value).toBe(0);
  const saved = snapshots.slice(0,2).map((snapshot_id,i) => savedCitation({snapshot_id, record_id:'test.USA@2026-11-23', ...records[i]},'test','link'));
  expect(saved.map(s => JSON.parse(JSON.stringify(s)).figure.value)).toEqual([221,259]);
  expect(saved[1].figure.revision_reason).toBe('unknown');
});

test('TEST DATA / rejected clipboard fallback cleans up and restores keyboard focus', async () => {
  const { copyText } = await import('../src/lib/exporters');
  const btn = document.createElement('button');
  document.body.append(btn);
  btn.focus();
  const count = document.querySelectorAll('textarea').length;
  expect(await copyText('test')).toBe(false);
  expect(document.activeElement).toBe(btn);
  expect(document.querySelectorAll('textarea')).toHaveLength(count);
  btn.remove();
});

test('TEST DATA / saved bounded metadata survives offline independently of later revisions', () => {
  const row = { record_id:'test/deaths', snapshot_id:snapshots[0], qualifier:'minimum', value:43, source_authority:'test', scope:'test' };
  const json = JSON.stringify(savedCitation(row,'at least 43','link'));
  row.value = 44;
  expect(JSON.parse(json).figure).toMatchObject({value:43, qualifier:'minimum', source_authority:'test'});
});

test('TEST DATA / overview citations separate paired tests from fixed population', async () => {
  const { overviewRow } = await import('../src/lib/figure');
  const core = { manifest: {snapshot_id:'s'}, seriesByKey:{}, places:{BHR:{population:2000,population_year:2025}} } as any;
  const o = { map_metric:'percent_positive', snapshot_id:'s', skey:'flu', latest:{BHR:{
    value:410, detections_paired:390, specimens:602, metric_value:64.78, window:['2026-10-26','2026-11-16']
  }} } as any;
  expect(overviewRow(core,o,'BHR')).toMatchObject({ numerator:390, denominator:602, population_year:null });
  o.map_metric = 'rate_per_100k';
  expect(overviewRow(core,o,'BHR')).toMatchObject({ numerator:410, denominator:2000, population_year:2025 });
  o.snapshot_id = 'older';
  expect(overviewRow(core,o,'BHR').denominator).toBeNull();
});

test('TEST DATA / transformed IDs cannot resolve as raw measurements', async () => {
  const { citationId } = await import('../src/lib/figure');
  const raw = {record_id:'series.USA@2026-11-23'};
  expect(citationId(raw)).toBe(raw.record_id);
  expect(citationId({...raw, transforms:'perCapita'})).not.toBe(raw.record_id);
  expect(citationId({...raw, transforms:'movingAverage'})).not.toBe(citationId({...raw, transforms:'perCapita'}));
});

test('TEST DATA / saved metadata, map inputs and transform settings remain independent', async () => {
  const { overviewRow, citationId, resolveFigure } = await import('../src/lib/figure');
  const { vi } = await import('vitest');
  const core = {manifest:{snapshot_id:'new',snapshots:[{id:'old'},{id:'new'}]},
    seriesByKey:{k:{disease:'sample',metric:'cases',period_type:'W',source_id:'new',deep_link:'https://example.org/new'}},
    places:{USA:{population:400,population_year:2025}},sources:{new:{publisher:'latest'}}} as any;
  const period = '2026-01-12';
  const o = {snapshot_id:'new',map_metric:'percent_positive',skey:'k',latest:{},grid:{
    periods:[period],values:{USA:[50]},numerators:{USA:[10]},specimens:{USA:[20]}}} as any;
  expect(overviewRow(core,o,'USA',period)).toMatchObject({value:50,numerator:10,denominator:20});
  const row = {record_id:'k.USA@'+period,transforms:'rolling'};
  expect(citationId({...row, transform_params:'r2'})).not.toBe(citationId({...row, transform_params:'r3'}));
  const files: Record<string, unknown> = {
    'revisions/index.json':{snapshots:['old','new'],countries_with_changes:{},base_exceptions:{}},
    'ts/sample/USA.json':{snapshot_id:'new',iso3:'USA',disease:'sample',series:{k:{p:['2026-01-05',period],v:[2,4]}}},
    'snapshots/old.json':{snapshot_id:'old',reference_populations:{USA:{population:200,population_year:2020}},
      citation_metadata:{k:{source_authority:'earlier',unit:'cases',period_type:'W',source_id:'old',case_definition:'suspected'}}}
  };
  vi.stubGlobal('fetch',async (url:string) => {
    const k = Object.keys(files).find(name=>url.endsWith(name));
    return {ok:!!k,json:async()=>k && files[k]};
  });
  try {
    expect(await resolveFigure(core,row.record_id,'old')).toMatchObject({value:4,metadata:'archived',source_authority:'earlier'});
    expect(await resolveFigure(core,row.record_id+'/pc.r2','old')).toMatchObject({value:1500,denominator:200,population_year:2020});
    expect(await resolveFigure(core,row.record_id+'/pc.r2','new')).toMatchObject({value:750,denominator:400,population_year:2025});
    expect(await resolveFigure(core,'k/USA/2026-01-05/2026-01-12/fixed','old')).toMatchObject({value:3000,denominator:200,numerator:6});
    expect(await resolveFigure(core,'k/USA/2026-01-05/2026-01-12/sum','new')).toMatchObject({value:6,periods_reported:2});
    expect(await resolveFigure(core,'k/USA/2026-01-12/2026-01-12/sum','new')).toBeNull();
    expect(await resolveFigure(core,row.record_id+'/pc.r2000','new')).toBeNull();
  } finally { vi.unstubAllGlobals(); }
});

test('TEST DATA / notice-level citations require reviewed readings and matching country scope', async () => {
  const { reportRows } = await import('../src/lib/figure');
  const checked = { value:0, qualifier:'exact', review:{action:'confirmed'} };
  const r = { report_id:'test:123', published:'2026-12-01', counts:{ cases:checked, deaths:{value:4,review:{action:'rejected'}} },
    country_counts:{CCC:{cases:{...checked,scope:null}},AAA:{cases:{...checked, scope:['BBB']}},BBB:{cases:{...checked,scope:['BBB']}}}};
  const rows = reportRows({event_id:'event'} as any,r as any,'s');
  expect(rows.map(row => row.measure_id)).toEqual(['test:123|*|cases','test:123|BBB|cases']);
  expect(rows[0].value).toBe(0);
  expect(rows[1].scope).toBe('BBB');
});

import { readFileSync, existsSync } from 'node:fs';
import { join } from 'node:path';
const eventRoot = join(__dirname,'../public/data/v1/events');
test.skipIf(!existsSync(join(eventRoot,'index.json')))('release / every reviewed notice value has a distinct citation, excluding unchecked candidates', async () => {
  const { reportRows, resolvable } = await import('../src/lib/figure');
  const { loadLocale } = await import('../src/lib/i18n');
  await loadLocale('en');
  const read = (name:string) => JSON.parse(readFileSync(join(eventRoot,name+'.json'),'utf8'));
  const index = read('index');
  const seen = new Set();
  let eligible=0;
  for (const {event_id} of index.events) {
    const e=read(event_id);
    expect(e.snapshot_id).toBe(index.snapshot_id);
    for (const r of e.reports) {
      for (const counts of [r.counts,...Object.values(r.country_counts ?? {})]) {
        for (const c of Object.values(counts ?? {}) as any[]) {
          if (c.value != null && ['confirmed','corrected','added'].includes(c.review?.action)) eligible++;
        }
      }
      for (const row of reportRows(e,r,e.snapshot_id)) {
        expect(row.source_url).toBe(r.url);
        expect(row.publication_date).toBe(r.published);
        expect(row.value).toBeGreaterThanOrEqual(0);
        expect(resolvable(row)).toBe(true);
        expect(seen.has(row.measure_id)).toBe(false);
        seen.add(row.measure_id);
      }
    }
  }
  expect(seen.size).toBe(eligible);
});
