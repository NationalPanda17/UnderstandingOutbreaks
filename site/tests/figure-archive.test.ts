/** Optional release audit. Use scripts/check_figure_archive.py to create a local reconstruction first. */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { test, expect, vi } from 'vitest';
import { resolveFigure } from '../src/lib/figure';
import { loadLocale } from '../src/lib/i18n';

const root = process.env.UO_FIGURE_FIXTURE;
test.skipIf(!root)('resolve all saved derived records from isolated release inputs',async()=>{
  await loadLocale('en');
  const read = (name:string) => JSON.parse(readFileSync(join(root!, name),'utf8'));
  const snap = read('reconstruction.json');
  expect(snap.test_data).toBe(true);
  const stamp = snap.snapshot_id;
  const pack = read(snap.figure_inputs.path);
  const core = {manifest:{snapshot_id:'synthetic-later-release',snapshots:[{id:stamp}]}} as any;
  const requested = new Set<string>();
  vi.stubGlobal('fetch',async (url:string)=>{
    requested.add(url);
    const file=url.endsWith('snapshots/'+stamp+'.json')?snap:url.endsWith(snap.figure_inputs.path)?pack:null;
    return {ok:!!file,json:async()=>file};
  });
  const totals:Record<string,number>={};
  async function verify(kind:string,id:string,expected:number) {
    const row=await resolveFigure(core,id,stamp);
    if (!row || row.value!==expected || row.metadata!=='archived' || row.snapshot_id!==stamp) {
      throw new Error('Replay mismatch '+id);
    }
    totals[kind]=(totals[kind]??0)+1;
  }
  try {
    for (const [path,data] of Object.entries<any>(pack.files)) {
      if (path.startsWith('events/')) {
        for (const r of data.reports) {
          const key = data.event_id+'/'+r.report_id+'/';
          for (const [k,c] of Object.entries<any>(r.counts)) await verify('notice',key+k,c.value);
          for (const [co,counts] of Object.entries<any>(r.country_counts)) {
            for (const [k,c] of Object.entries<any>(counts)) await verify('notice',key+co+'/'+k,c.value);
          }
        }
      } else if (path.startsWith('overview/')) {
        for (const [iso,row] of Object.entries<any>(data.latest)) {
          if (row.metric_value!=null) await verify('window',[data.skey,iso,data.map_metric,...row.window].join('/'),row.metric_value);
        }
        for (const [iso,values] of Object.entries<any>(data.grid.values)) {
          for (const [i,v] of values.entries()) if (v!=null) {
            await verify('grid',[data.skey,iso,data.map_metric,data.grid.periods[i]].join('/'),v);
          }
        }
        for (const [i,v] of data.global.v.entries()) if (v!=null) await verify('global',data.skey+'.global@'+data.global.p[i],v);
      } else if (path.startsWith('flags/')) {
        for (const f of data.flags) await verify('flag',['flag',f.series_id,f.period,f.method_version].join('/'),f.value);
      } else if (path.startsWith('weekly/')) {
        for (const m of data.movers) await verify('briefing',['briefing',m.skey,m.iso3,m.period].join('/'),m.value);
      } else if (path.startsWith('reporting/')) {
        for (const [iso,p] of Object.entries<any>(data.places)) if(p.completeness!=null && p.expected) {
          await verify('reporting',['reporting',path.split('/')[1].slice(0,-5),iso,...data.window].join('/'),Math.round(p.completeness*100));
        }
      }
    }
    expect(requested.size).toBe(2);
    console.log('Archived input replay',stamp,JSON.stringify(totals));
  } finally { vi.unstubAllGlobals(); }
},60000);
