import { test,expect,vi } from 'vitest';
import { resolveFigure } from '../src/lib/figure';

test('archived inputs replay without borrowing newer metadata, using reviewed release IDs only',async()=>{
  const old='20261226T170402Z';
  const core={manifest:{snapshot_id:'now',snapshots:[{id:old},{id:'now'}]},places:{USA:{population:111}},sources:{},seriesByKey:{}} as any;
  const digest='b'.repeat(64);
  const inputs='snapshots/figures-'+digest+'.json';
  const files:Record<string,unknown>={
    ['snapshots/'+old+'.json']:{snapshot_id:old,figure_inputs:{schema:'uo.figure-inputs/1',path:inputs,sha256:digest},
      citation_metadata:{removed:{source_id:'s',disease:'sample',unit:'cases',period_type:'W'}},
      reference_populations:{USA:{population:200,population_year:2020}},reference_areas:{USA:10},
      figure_sources:{s:{publisher:'historic',landing_url:'https://example.org'}}},
    'revisions/index.json':{snapshots:[old,'now'],countries_with_changes:{sample:['USA']},base_exceptions:{}},
    'revisions/sample/USA.json':{disease:'sample',iso3:'USA',changes:{removed:{'2026-01-01':[[0,19],[1,null]]}}},
    [inputs]:{schema:'uo.figure-inputs/1',files:{
      'overview/sample.json':{skey:'removed',global:{p:['2026-01-01'],v:[42],n:[3]}},
      'reporting/sample.json':{skey:'removed',window:['2026-01-01','2026-01-08'],places:{USA:{expected:2,present:1,completeness:0.5}}},
      'subnational/sample/USA.json':{years:[2026],units:[{name_in_source:'District A',values:[0],definitions:['suspected']}],source_ids:['s']},
      'subnational/sample/weekly/USA.json':{periods:['2026-01-01','2026-01-08','2026-01-15','2026-01-22'],units:[{id:'a',name:'A',values:[1,2,3,4],population:10000}],source_ids:['s']},
      'weekly/latest.json':{from:'2026-01-12',to:'2026-01-18',movers:[{skey:'removed',iso3:'USA',period:'2026-01-08',value:12,prev_value:10,prev_period:'2026-01-01'}]}
    }}
  };
  vi.stubGlobal('fetch',async (url:string)=>{
    const path=Object.keys(files).find(k=>url.endsWith(k));
    return {ok:!!path,json:async()=>path&&files[path]};
  });
  try {
    const read=(key:string)=>resolveFigure(core,key,old);
    expect(await read('removed.USA@2026-01-01')).toMatchObject({value:19,metadata:'archived'});
    expect(await read('removed.USA@2026-01-02')).toBeNull();
    expect(await resolveFigure(core,'removed.USA@2026-01-01','now')).toBeNull();
    expect(await read('removed.global@2026-01-01')).toMatchObject({value:42,source_authority:'historic',metadata:'archived'});
    expect(await read('density/population/USA')).toMatchObject({value:20,population_year:2020});
    expect(await read('reporting/sample/USA/2026-01-01/2026-01-08')).toMatchObject({value:50,numerator:1,denominator:2});
    expect(await read('region/sample/USA/District A/2026')).toMatchObject({value:0,case_definition:'suspected'});
    expect(await read('region/sample/USA/a/2026-01-22/rate')).toMatchObject({value:100,numerator:10,denominator:10000});
    expect(await read('briefing/removed/USA/2026-01-08')).toMatchObject({value:12,comparison_value:10,release_start:'2026-01-12'});
    expect(await read('briefing/removed/USA/2026-01-09')).toBeNull();
    expect(await read('region/sample/USA/a/2026-01-15/rate')).toBeNull();
    expect(await read('region/../USA/a/2026-01-22/rate')).toBeNull();
  } finally {vi.unstubAllGlobals();}
});
