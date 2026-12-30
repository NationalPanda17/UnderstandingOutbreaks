import { additional, additionalRow, inputs, type ReadInput, type FigureContext, type Archive } from './figureInputs';
import { toSeries } from './series';
import { applyTransforms, transformsFromParam, transformsToParam } from './transforms';
import { bound, countText } from './counts';
import type { Overview, EventIdx, Flag } from './data';
import { t } from './i18n';
import { deepLink, getJSON, getOptional, reconstructAsOf, type TsFile, type Core } from './data';
import type { Row } from './exporters';

export function changeAt(snapshots: string[], history: [number, number | null][], release: string) {
  const target = snapshots.indexOf(release);
  if (target < 0) return null;
  const entries = history.filter(([index]) => index >= 0 && index <= target).sort(([a],[b]) => a-b);
  const last = entries.at(-1);
  if (!last) return null;
  const prior = entries.at(-2);
  return { value: last[1], change_snapshot: snapshots[last[0]], prior_value: prior?.[1] ?? null,
    change_type: last[1] === null ? 'withdrawn' : prior ? 'revised' : 'first_observed' };
}

export function savedCitation(row: Row, text: string, link: string) {
  return { schema: 'uo.figure/1', text, link, figure: {
    scope: row.iso3 || null, period_start: null, period_end: null, calculation_method: null,
    report_id: null, publication_date: null, qualifier: 'unknown', unit: null, case_definition: null,
    source_url: null, source_authority: null, change_type: 'unknown', revision_reason: 'unknown', ...row
  } };
}

// Resolve by identifiers only. A shared link cannot supply a numeric observation.
export async function resolveFigure(core: Core, record: string, release: string): Promise<Row | null> {
  if (!core.manifest.snapshots.some(s => s.id === release)) return null;
  const summary = summaryWindow.exec(record);
  if (!summary && resolvable({record_id:record})) {
    const archive = await inputs(core,release);
    if (!archive) return null;
    const row = await resolveDerived(archive.context,record,release,archive.read);
    if (!row || !Number.isFinite(row.value) || row.record_id !== record) return null;
    const source = archive.context.sources[String(row.source_id)];
    return { snapshot_id:release, source_authority:source?.publisher, source_url:source?.landing_url, ...row, metadata:release===core.manifest.snapshot_id?'release':'archived' };
  }
  const match = summary ? [record,summary[1],summary[2],summary[4],summary[5]] : /^([\w.-]+)\.([A-Z]{3})@(\d{4}-\d\d-\d\d)(?:\/([a-z0-9.]+))?$/.exec(record);
  if (!match) return null;
  const [, skey, iso3, period, params] = match;
  const current = release === core.manifest.snapshot_id;
  const meta = core.seriesByKey[skey];
  const prior = current ? null : await getOptional<Archive>('snapshots/'+release+'.json');
  const saved = prior?.snapshot_id===release ? prior.citation_metadata?.[skey] : undefined;
  const disease = saved?.disease ?? meta?.disease;
  if (!disease || !/^[a-z0-9_-]+$/.test(disease) || (current && (!meta || !core.places[iso3]))) return null;
  const index = await getJSON<{ snapshots: string[]; countries_with_changes: Record<string,string[]> }>('revisions/index.json');
  if (!index.snapshots.includes(release) || index.snapshots.at(-1) !== core.manifest.snapshot_id) return null;
  const file = index.countries_with_changes[disease]?.includes(iso3)
    ? await getJSON<{ iso3:string; disease:string; changes: Record<string,Record<string,[number,number|null][]>> }>(`revisions/${disease}/${iso3}.json`) : null;
  if (file && (file.disease !== disease || file.iso3 !== iso3)) return null;
  const history = file?.changes[skey]?.[period];
  const change = history && changeAt(index.snapshots, history, release);
  if (history && !change) return null;
  // A series removed from the current catalog may still have explicit revision entries.
  // Only reconstruct the retired series if both its own identity and value history survive.
  const retired = !meta || !core.places[iso3] || meta.disease !== disease;
  if (retired && (!saved || !history || !change || change.value == null || params)) return null;
  const latest = retired ? {snapshot_id:core.manifest.snapshot_id,iso3,disease,
    series:{[skey]:{p:[],v:[]}}} : await getJSON<TsFile>(`ts/${disease}/${iso3}.json`);
  if (latest.snapshot_id !== core.manifest.snapshot_id || latest.iso3 !== iso3 || latest.disease !== disease) return null;
  const ts = release === latest.snapshot_id ? latest : await reconstructAsOf(core,latest,release);
  const series = ts?.series[skey];
  const value = series?.v[series.p.indexOf(period)] ?? null;
  if (ts?.snapshot_id !== release || value === null || (change && change.value !== value)) return null;
  const archived = ts.citation_metadata?.[skey];
  const raw:Row = { record_id: record, snapshot_id: release, iso3, period_start: period, value, ...change,
    metadata: current ? 'release' : archived ? 'archived' : 'unavailable', calculation_method: 'published_series_value',
    ...(current ? { source_id: meta.source_id, source_authority: core.sources[meta.source_id]?.publisher,
      origin_type: meta.origin_type, source_url: deepLink(meta,core.places[iso3]), case_definition: meta.case_definition,
      unit: meta.metric, period_type: meta.period_type, chain_id: meta.chain_id } : archived ? {
        source_id:archived.source_id, source_authority:archived.source_authority, source_url:archived.source_url,
        unit:archived.unit, period_type:archived.period_type, origin_type:archived.origin_type,
        case_definition:archived.case_definition, chain_id:archived.chain_id } : {}) };
  if (!params) return raw;
  if (summary) {
    if (!current && archived?.period_type !== meta.period_type) return null;
    const series = toSeries(core,ts,skey,'');
    if (!series) return null;
    const {i,win,total,span} = summaryPeriods(series);
    if (!win.length || series.p[win[0]]!==summary[3] || series.p[i]!==period) return null;
    const fixed = params==='fixed';
    const population = fixed ? series.population : null;
    if (fixed && (!population || ['detections','specimens_processed'].includes(String(raw.unit)))) return null;
    if (!fixed && span===1) return null;
    return {...raw, value:population ? total/population*100000 : total, origin_type:'site-derived',
      input_id:skey+'.'+iso3, period_start:summary[3], period_end:period, periods_reported:win.length,
      unit:fixed?'per_100000':raw.unit, numerator:total, denominator:population,
      population_year:fixed?series.populationYear:null, change_type:'unknown', prior_value:null, change_snapshot:null,
      calculation_method:fixed?'fixed_reference_population':'sum_reported'};
  }
  const tr = transformsFromParam(params);
  if (tr.log || transformsToParam(tr) !== params || (!current && archived?.period_type !== meta.period_type)) return null;
  if (tr.perCapita && ['detections','specimens_processed'].includes(String(raw.unit))) return null;
  const input = toSeries(core,ts,skey,'');
  if (!input || (tr.excludeIncomplete && !input.incompleteFrom)) return null;
  const view = applyTransforms(input,tr);
  const calculated = view.v[view.p.indexOf(period)];
  if (calculated == null || !Number.isFinite(calculated)) return null;
  // Revisions apply to source observations, not necessarily to their rolling window or peak.
  return {...raw, value:calculated, origin_type:'site-derived', input_id:record.split('/')[0],
    calculation_method:params, method_version:'1', transform_params:params, input_unit:raw.unit,
    change_type:'unknown', prior_value:null, change_snapshot:null,
    unit:tr.rebase ? 'percent_of_peak' : tr.perCapita ? 'per_100000' : raw.unit,
    ...(tr.perCapita ? {population_year:input.populationYear, denominator:input.population,
      population_snapshot:release, rate_basis:'fixed_reference_population'} : {})};
}

export function noticeRows(event: EventIdx, snapshot: string): Row[] {
  const out: Row[] = [];
  for (const metric of ['cases','deaths'] as const) {
    const c = event[metric] as (NonNullable<EventIdx['cases'] | EventIdx['deaths']> & { case_definition?: string; sentence?: string }) | null;
    if (!c?.report_id || !c.review || !['confirmed', 'corrected', 'added'].includes(c.review.action) || !Number.isSafeInteger(c.value) || c.value < 0) continue;
    const source = c.report_id.split(':')[0];
    out.push({ measure_id: c.report_id + '|*|' + metric, record_id: [event.event_id,c.report_id,metric].join('/'), event_id: event.event_id,
    report_id: c.report_id, source_url: c.url ?? null, source_id: source, origin_type: 'source-reported',
    metric, unit: metric, value: c.value, display: countText(c), quote: c.sentence ?? c.quote, qualifier: bound(c),
    case_definition: c.case_definition ?? null, scope: c.scope?.join(';') || null, population: c.population ?? null,
    period_start: c.period_start ?? null, period_end: c.data_as_of ?? null, publication_date: c.as_of, review_status: c.review.action, snapshot_id: snapshot });
  }
  return out;
}

type ReportReading = Partial<Pick<EventIdx,'cases'|'deaths'>>;
interface NoticeReport {
  report_id:string; published:string; url:string;
  counts?:ReportReading; country_counts?:Record<string,ReportReading>;
}

export function reportRows(e:EventIdx, report:NoticeReport, snapshot:string): Row[] {
  const result: Row[] = [];
  const append = (counts:ReportReading, country?:string) => {
    const reading = {...e, cases:null, deaths:null} as EventIdx;
    for (const field of ['cases','deaths'] as const) {
      const c = counts[field];
      // In v1 the country key itself is part of the review decision. Never use map locations.
      if (!c || (country && !/^[A-Z]{3}$/.test(country))) continue;
      if (country && 'scope' in c && (c.scope?.length !== 1 || c.scope[0] !== country)) continue;
      Object.assign(reading, {[field]:{...c,report_id:report.report_id, as_of:report.published, url:report.url}});
    }
    for (const row of noticeRows(reading,snapshot)) {
      if (country) {
        row.scope = country;
        row.measure_id = [report.report_id,country,row.metric].join('|');
        row.record_id = [e.event_id,report.report_id,country,row.metric].join('/');
      }
      result.push({...row,calculation_method:'reported',metadata:e.preview ? 'pending_review' : 'release'});
    }
  };
  if (report.counts) append(report.counts);
  for (const [country,counts] of Object.entries(report.country_counts ?? {})) append(counts,country);
  return result;
}

export function citationId(row: Row) {
  const id = row.record_id || [row.series,row.iso3,row.period_start].filter(Boolean).join('/');
  return row.transforms ? [id, row.transform_params || row.transforms].join('/') : id;
}

export function citationDetails(row: Row) {
  const inputs = row.numerator != null && row.denominator != null ? [row.numerator, row.denominator].join(' / ') : null;
  return [row.record_id, row.period_start, row.period_end, row.display ?? row.value, row.unit,
    row.case_definition, row.scope, row.population, inputs, row.population_year && t('rate.fixed',{year:row.population_year}),
    row.publication_date, row.release_start, row.release_end, row.comparison_period, row.comparison_value,
    row.inclusion_reason, row.source_authority, row.source_url, row.snapshot_id].filter(x => x != null && x !== '').join(' · ');
}

export function overviewRow(core: FigureContext, o: Overview, iso3: string, period?: string): Row {
  const r = o.latest[iso3];
  const meta = core.seriesByKey[o.skey];
  const pct = o.map_metric === 'percent_positive';
  const place = o.snapshot_id === core.manifest.snapshot_id ? core.places[iso3] : undefined;
  const cell = period ? o.grid.periods.indexOf(period) : -1;
  const window = period ? [period] : r.window;
  const population = period ? place?.population : r.population ?? place?.population;
  const year = period ? o.grid.population_year?.[iso3] : r.population_year;
  return {
    record_id: [o.skey, iso3, o.map_metric, ...window].join('/'), iso3, scope:iso3, input_id:o.skey+'.'+iso3,
    period_start:window[0], period_end:window.at(-1), period_type:o.period_type,
    value:period ? o.grid.values[iso3]?.[cell] : r.metric_value,
    unit:o.map_metric, source_id:meta?.source_id, case_definition:meta?.case_definition,
    numerator:period ? o.grid.numerators?.[iso3]?.[cell] ?? null : pct ? r.detections_paired : r.value,
    denominator:pct ? (period ? o.grid.specimens?.[iso3]?.[cell] ?? null : r.specimens) : population ?? null,
    population_year:pct ? null : year ?? (population === place?.population ? place?.population_year : null) ?? null,
    calculation_method:period ? 'period_rate' : o.method?.name, method_version:period ? '1' : o.method?.version,
    origin_type:'site-derived', rate_basis:pct ? null : 'fixed_reference_population',
    periods_reported:period ? null : pct ? r.n_periods_paired : r.n_periods, scaled_from_periods:period ? null : r.scaled_from_periods
  };
}

export function flagRow(core: FigureContext, f: Flag): Row {
  const m = core.seriesByKey[f.skey];
  const pct = f.basis === 'percent_positive';
  return {record_id:['flag',f.series_id,f.period,f.method_version].join('/'), iso3:f.iso3, scope:f.iso3,
    period_start:f.period, period_type:m?.period_type, source_id:m?.source_id, case_definition:m?.case_definition,
    value:f.value, unit:pct?'percent':'count', threshold:f.threshold, threshold_unit:pct?'percent':'count',
    metric:pct?f.basis:m?.metric, numerator:f.detections, denominator:f.specimens, input_id:f.series_id,
    calculation_method:f.method, method_version:f.method_version, origin_type:'site-derived',
    baseline_from:f.baseline_periods[0], baseline_to:f.baseline_periods[1], status:f.status };
}

const summaryWindow = /^([\w.-]+)\/([A-Z]{3})\/(\d{4}-\d\d-\d\d)\/(\d{4}-\d\d-\d\d)\/(sum|fixed)$/;
export function summaryPeriods(s:import('./transforms').SeriesData) {
  const done = s.p.map((p,i) => (!s.incompleteFrom || p<s.incompleteFrom) && s.v[i]!=null ? i : -1).filter(i=>i>=0);
  const i = done.at(-1) ?? -1;
  const span = s.ptype==='W' ? 52 : s.ptype==='M' ? 12 : 1;
  const win = done.filter(k=>k>i-span);
  return { i,span,win,done,total:win.reduce((sum,k)=>sum+(s.v[k] as number),0) };
}

const notice = /^([a-z0-9-]+)\/([^/]+)\/(?:[A-Z]{3}\/)?(cases|deaths)$/;
const mapped = /^([\w.-]+)\/([A-Z]{3})\/(rate_per_100k|percent_positive)\/(\d{4}-\d\d-\d\d)(?:\/(\d{4}-\d\d-\d\d))?$/;
const flag = /^flag\/([\w.-]+)\.[A-Z]{3}\/\d{4}-\d\d-\d\d\/[\w.-]+$/;
const globalSum = /^([\w.-]+)\.global@(\d{4}-\d\d-\d\d)$/;

export function resolvable(row:Row) {
  return row.metadata !== 'pending_review' && !row.transforms && (additional(String(row.record_id)) || [notice,mapped,flag,globalSum,summaryWindow].some(pattern => pattern.test(String(row.record_id))));
}

// Only identifiers select a release record. Neither values nor metadata are accepted from query parameters.
async function resolveDerived(core:FigureContext, id:string, snapshot:string, read:ReadInput): Promise<Row | undefined> {
  if (additional(id)) return additionalRow(core,id,read);
  const event = notice.exec(id);
  if (event) {
    const e = await read<EventIdx & {snapshot_id:string;reports:NoticeReport[]}>('events/'+event[1]+'.json');
    if (!e || e.snapshot_id !== snapshot || e.event_id !== event[1] || e.preview) return;
    const report = e.reports.find(r => r.report_id === event[2]);
    const row = noticeRows(e,snapshot).find(r => r.record_id === id)
      ?? (report && reportRows(e,report,snapshot).find(r => r.record_id === id));
    if (row) return {...row, calculation_method:'reported'};
    return;
  }
  const f = flag.exec(id), map = mapped.exec(id), sum = globalSum.exec(id);
  const key = (f || map || sum)?.[1];
  const meta = key && core.seriesByKey[key];
  if (!meta) return;
  if (f) {
    const data = await read<{snapshot_id:string;flags:Flag[]}>('flags/'+meta.disease+'.json');
    if (!data || data.snapshot_id !== snapshot) return;
    return data.flags.map(v => flagRow(core,v)).find(r => r.record_id === id);
  }
  const o = await read<Overview>('overview/'+meta.disease+'.json');
  if (!o || o.snapshot_id !== snapshot || o.skey !== key) return;
  if (map) {
    if (map[5] && !o.latest[map[2]]) return;
    return overviewRow(core,o,map[2],map[5] ? undefined : map[4]);
  }
  if (sum) {
    const i = o.global.p.indexOf(sum[2]);
    if (i < 0) return;
    return {record_id:id, period_start:sum[2], period_type:o.period_type, value:o.global.v[i],
      scope:'reporting_countries', reporters:o.global.n[i], source_id:meta.source_id, unit:meta.metric,
      origin_type:'site-derived', calculation_method:'sum_reporting_countries', method_version:'1', case_definition:meta.case_definition};
  }
}
