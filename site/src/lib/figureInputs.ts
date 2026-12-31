import { getJSON, getOptional, type Core, type TsFile } from './data';
import type { Row } from './exporters';

export interface FigureContext {
  manifest: { snapshot_id:string };
  sources: Record<string,{publisher:string;landing_url:string}>;
  places: Record<string,{population:number|null;population_year:number|null;area_km2?:number|null}>;
  seriesByKey: Record<string,{source_id:string;case_definition:string;metric:string;period_type:string;disease?:string}>;
}

export type Archive = {
  snapshot_id:string;
  figure_inputs?:{schema:string;path:string;sha256:string};
  citation_metadata?:TsFile['citation_metadata'];
  figure_sources?:FigureContext['sources'];
  reference_populations?:Record<string,{population:number;population_year:number|null}>;
  reference_areas?:Record<string,number>;
};
export type ReadInput = <T>(path:string)=>Promise<T|undefined>;

/** Resolve a manifest reference only. Replaying an archive must never fall back to today's files. */
export async function inputs(core:Core, release:string):Promise<{context:FigureContext;read:ReadInput}|null> {
  if (release === core.manifest.snapshot_id) return {context:core,read:getJSON};
  const saved = await getOptional<Archive>('snapshots/'+release+'.json');
  const ref = saved?.figure_inputs;
  if (!saved || saved.snapshot_id !== release || ref?.schema !== 'uo.figure-inputs/1'
      || !/^[0-9a-f]{64}$/.test(ref.sha256) || ref.path !== 'snapshots/figures-'+ref.sha256+'.json') return null;
  const pack = await getOptional<{schema:string;files:Record<string,object>}>(ref.path);
  if (!pack || pack.schema !== ref.schema || !pack.files) return null;
  const seriesByKey = Object.fromEntries(Object.entries(saved.citation_metadata ?? {}).map(([key,s]) =>
    [key, {...s,metric:s.unit}]));
  const places = Object.fromEntries(Object.entries(saved.reference_populations ?? {}).map(([code,p]) =>
    [code, {...p,area_km2:saved.reference_areas?.[code]}]));
  // Only the archived subset consumed by the shared projection helpers is available.
  const context = {manifest:{snapshot_id:release},sources:saved.figure_sources ?? {},seriesByKey,places};
  const read = async <T>(path:string) => {
    const file = pack.files[path];
    return file ? {...file,snapshot_id:release} as T : undefined;
  };
  return {context,read};
}

const density = /^density\/population\/([A-Z]{3})$/;
const health = /^reporting\/([a-z0-9_-]+)\/([A-Z]{3})\/(\d{4}-\d\d-\d\d)\/(\d{4}-\d\d-\d\d)$/;
const region = /^region\/([a-z0-9_-]+)\/([A-Z]{3})\/(.+)\/(\d{4}|\d{4}-\d\d-\d\d)(?:\/(rate|count))?$/;
const briefing = /^briefing\/([\w.-]+)\/([A-Z]{3})\/(\d{4}-\d\d-\d\d)$/;
export const additional = (id:string) => [density,health,region,briefing].some(p=>p.test(id));

interface Regions {
  periods:string[]; years:number[]; source_ids:string[]; method?:{name:string;version:string};
  release?:string; population_source?:{url:string;year:number};
  units:{id:string;name:string;name_in_source:string;values:(number|null)[];definitions?:string[];population?:number}[];
}

export async function additionalRow(core:FigureContext,id:string,read:ReadInput):Promise<Row|undefined> {
  const base={record_id:id,origin_type:'site-derived'};
  const den=density.exec(id);
  if (den) {
    const place=core.places[den[1]];
    if (!place?.population || !place.area_km2) return;
    return {...base,iso3:den[1],value:place.population/place.area_km2,unit:'people_per_km2',
      population_year:place.population_year,numerator:place.population,denominator:place.area_km2,
      source_id:'worldbank',calculation_method:'population_density',method_version:'1'};
  }
  const h=health.exec(id);
  if (h) {
    const file=await read<{snapshot_id:string;skey:string;window:string[];places:Record<string,{present:number;expected:number;completeness:number}>}>('reporting/'+h[1]+'.json');
    if (!file || file.snapshot_id!==core.manifest.snapshot_id || file.window[0]!==h[3] || file.window[1]!==h[4]) return;
    const r=file.places[h[2]];
    if (!r?.expected || r.completeness==null) return;
    return {...base,iso3:h[2],period_start:h[3],period_end:h[4],value:Math.round(100*r.completeness),
      source_id:core.seriesByKey[file.skey]?.source_id,numerator:r.present,denominator:r.expected,
      unit:'percent',calculation_method:'reporting_health'};
  }
  const b=briefing.exec(id);
  if (b) {
    const w=await read<{snapshot_id:string;from:string;to:string;movers:Row[]}>('weekly/latest.json');
    if (!w || w.snapshot_id!==core.manifest.snapshot_id) return;
    const [m,...rest]=w.movers.filter(m=>m.skey===b[1] && m.iso3===b[2] && m.period===b[3]);
    if (!m || rest.length) return;
    const meta=core.seriesByKey[b[1]];
    return {...base,iso3:b[2],period_start:m.period,period_type:m.period_type??meta?.period_type,
      release_start:w.from,release_end:w.to,value:m.value,comparison_value:m.prev_value,comparison_period:m.prev_period,
      inclusion_reason:m.inclusion_reason??'unknown',source_id:m.source_id??meta?.source_id,unit:m.metric??meta?.metric,
      case_definition:m.case_definition??meta?.case_definition,calculation_method:'weekly_changes'};
  }
  const g=region.exec(id);
  if (!g) return;
  const [,disease,iso3,name,period,kind]=g;
  const d=await read<Regions>('subnational/'+disease+'/'+(kind?'weekly/':'')+iso3+'.json');
  if (!d) return;
  const [u,...duplicates]=d.units.filter(u=>(kind?u.id:u.name_in_source)===name);
  if (!u || duplicates.length) return;
  const common={...base,iso3,source_id:d.source_ids[0],calculation_method:d.method?.name,method_version:d.method?.version};
  if (!kind) {
    const i=d.years.indexOf(Number(period));
    if (i<0) return;
    return {...common,scope:name,period_start:period,period_type:'Y',value:u.values[i],case_definition:u.definitions?.[i],
      source_release:d.release,unit:'cases'};
  }
  const i=d.periods.indexOf(period);
  if (i<3 || (kind==='rate' && !u.population)) return;
  const values=u.values.slice(i-3,i+1);
  if (values.length!==4 || values.some(x=>x==null)) return;
  const n=(values as number[]).reduce((a,b)=>a+b,0);
  const population=kind==='rate'?u.population:null;
  return {...common,scope:u.name,numerator:n,denominator:population,population_year:population?d.population_source?.year:null,
    population_source:population?d.population_source?.url:null,unit:population?'per_100000':'cases',
    value:population?n/population*100000:n,period_start:d.periods[i-3],
    period_end:new Date(Date.parse(period+'T00:00:00Z')+6*86400000).toISOString().slice(0,10)};
}
