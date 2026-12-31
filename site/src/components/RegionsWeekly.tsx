/** Weekly counts by first-level region: a map of the last four weeks (or any earlier four), how many regions report cases, which
 *  ones are new, and whether neighbouring regions have high rates together. It describes reports. It is not a risk map. */
import { useEffect, useMemo, useRef, useState } from 'preact/hooks';
import { getOptional } from '../lib/data';
import { caption, exportImage, imageMeta, serializeSvg } from '../lib/exporters';
import { date, num, periodLabel, smart, t } from '../lib/i18n';
import { provBlock, type Prov } from '../lib/prov';
import { placeName } from '../lib/series';
import { CiteButton } from './Cite';
import { diseaseName, Ext, HowToRead, useAsync } from './Layout';
import { MapLegend, quantileBreaks } from './mapUtil';
import { SourceChip, useApp } from './SourceChip';

export const WINDOW = 4;
export interface SpreadBlock { history: { to: string; with_cases: number; with_data: number }[]; newly_reporting: { id: string; name: string; cases: number; neighbours_before: string[] }[] }
interface ClusterGroup { regions: { id: string; name: string; cases: number; rate: number; p: number }[]; around: string[]; cases: number; rate: number }
export interface WeeklyFile { periods: string[]; incomplete_from: string; units: { id: string; name: string; values: (number | null)[]; population?: number | null }[]; unmatched_names: string[];
  spread: SpreadBlock; clusters: { tested: boolean; reason?: string; groups: ClusterGroup[]; rate?: number; cases?: number; from?: string; to?: string; method: { name: string; version: string } };
  note: string; date_basis: string; source_ids: string[]; method: { name: string; version: string }; population_source: { source: string; url: string; license: string; year: number } | null; fetches: { data: { retrieved_at: string } } }

/** The sum of the four weeks that end at index i, or null when one of them has no report. */
export function windowSum(v: (number | null)[], i: number, n = WINDOW): number | null {
  if (i - n + 1 < 0) return null;
  let s = 0;
  for (let k = i - n + 1; k <= i; k++) { const x = v[k]; if (x === null || x === undefined) return null; s += x; }
  return s;
}
export const lastComplete = (f: Pick<WeeklyFile, 'periods' | 'incomplete_from'>) => { let i = f.periods.length - 1; while (i >= 0 && f.periods[i] >= f.incomplete_from) i--; return i; };
const plusDays = (p: string, n: number) => new Date(Date.parse(p + 'T00:00:00Z') + n * 864e5).toISOString().slice(0, 10);

/** "12 of 51 reported cases", the same a year earlier, and the places that began to report. Shared by countries and regions. */
export function SpreadSummary({ s, unit, name, back }: { s: SpreadBlock; unit: 'regions' | 'countries'; name: (id: string, given: string) => string; back: number }) {
  const h = s.history; const now = h[h.length - 1]; const then = h[h.length - 1 - back];
  if (!now) return null;
  return (
    <div data-testid="spread">
      <p>{t(`spread.now.${unit}`, { n: now.with_cases, N: now.with_data })}{then ? ' ' + t('spread.then', { n: then.with_cases, N: then.with_data }) : ''}</p>
      {s.newly_reporting.length > 0 ? <>
        <p class="small">{t(`spread.new.${unit}`, { n: s.newly_reporting.length })}</p>
        <ul class="small">{s.newly_reporting.slice(0, 12).map((x) => <li key={x.id}><b>{name(x.id, x.name)}</b> ({num(x.cases)}). {x.neighbours_before.length ? t('spread.near', { list: x.neighbours_before.map((k) => name(k, k)).join(', ') }) : t('spread.nearNone')}</li>)}</ul>
        {s.newly_reporting.length > 12 && <p class="small muted">{t('spread.more', { n: s.newly_reporting.length - 12 })}</p>}
      </> : <p class="small muted">{t(`spread.none.${unit}`)}</p>}
      <p class="small muted">{t('spread.caveat')}</p>
    </div>
  );
}

function Clusters({ c }: { c: WeeklyFile['clusters'] }) {
  return (
    <div data-testid="clusters">
      <h3>{t('clusters.title')}</h3>
      {!c.tested ? <p class="small">{t('clusters.reason.' + (c.reason ?? 'too-few-weeks'))}</p> : !c.groups.length ? <p>{t('clusters.none')}</p> : (
        <ul>{c.groups.map((g) => <li key={g.regions[0].id}><b>{g.regions.map((r) => r.name).join(', ')}</b>: {t('clusters.group', { cases: num(g.cases), rate: smart(g.rate), overall: smart(c.rate ?? 0) })}{g.around.length > 0 && <> {t('clusters.around', { list: g.around.join(', ') })}</>}</li>)}</ul>
      )}
      <HowToRead><p>{t('clusters.how')}</p></HowToRead>
    </div>
  );
}

export function RegionsWeekly({ disease, iso3 }: { disease: string; iso3: string }) {
  const { core, route } = useApp();
  const file = useAsync(() => getOptional<WeeklyFile>(`subnational/${disease}/weekly/${iso3}.json`), [disease, iso3]);
  const [stat, setStat] = useState<any>(null);
  const [at, setAt] = useState<number | null>(null);
  const [count, setCount] = useState(false);
  const [table, setTable] = useState(false);
  const svgRef = useRef<SVGSVGElement | null>(null);
  const d = file.data;
  useEffect(() => { setAt(null); }, [disease, iso3]);
  useEffect(() => { if (d && !stat) import('./StaticMap').then(setStat).catch(() => undefined); }, [d]);
  const end = d ? lastComplete(d) : -1;
  const i = at ?? end;
  const rates = !!d?.population_source && !count;
  const model = useMemo(() => {
    if (!d || i < WINDOW - 1) return null;
    const val = (u: WeeklyFile['units'][number], k: number) => { const s = windowSum(u.values, k); return s === null ? null : rates ? (u.population ? (s / u.population) * 1e5 : null) : s; };
    const values: Record<string, number | null> = {}; const labels: Record<string, string> = {};
    for (const u of d.units) { const v = val(u, i); if (v === null) continue; values[u.id] = v; labels[u.id] = rates ? `${smart(v)} (${num(windowSum(u.values, i) as number)})` : num(v); }
    // one scale for every week, so weeks can be compared
    const every: number[] = [];
    for (let k = end; k >= WINDOW - 1; k -= WINDOW) for (const u of d.units) { const v = val(u, k); if (v !== null && v > 0) every.push(v); }
    return { values, labels, breaks: quantileBreaks(every) };
  }, [d, i, rates, end]);
  if (!d || !model) return null;
  const span = t('rweek.span', { from: date(d.periods[i - WINDOW + 1]), to: date(plusDays(d.periods[i], 6)) });
  const title = t('rweek.title', { disease: diseaseName(core, disease), name: placeName(core, iso3) });
  const metric = t(rates ? 'rweek.rate' : 'rweek.count');
  const prov: Prov = { title, origin: 'site-derived', sourceIds: d.source_ids, asOf: d.fetches.data.retrieved_at.slice(0, 10), snapshotId: route.snapshot ?? core.manifest.snapshot_id, method: d.method,
    notes: [d.note, ...(d.population_source ? [d.population_source.source] : [])] };
  const shown = d.units.filter((u) => u.id in model.values).sort((a, b) => (model.values[b.id] as number) - (model.values[a.id] as number));
  const hot = i === end ? d.clusters.groups.flatMap((g) => g.regions.map((r) => r.id)) : [];
  const doExport = async (kind: 'png' | 'svg') => {
    if (!svgRef.current) return;
    await exportImage(kind, serializeSvg(svgRef.current), imageMeta(core, prov, `${title}, ${span}`, metric), title, provBlock(core, prov), caption(core, prov, `${title}, ${span}`, metric),
      `${title}, ${span}. ${shown.slice(0, 5).map((u) => `${u.name}: ${smart(model.values[u.id] as number)}`).join('; ')}.`);
  };
  return (
    <section class="card" id="place-regions-weekly" data-testid="regions-weekly">
      <header><div><h2>{title}</h2><p class="sub">{span} · {metric}</p></div><SourceChip prov={prov} /></header>
      <p class="small muted">{d.note}</p>
      <div class="tools" role="group" aria-label={t('rweek.weeks')}>
        <button type="button" class="btn small" disabled={i <= WINDOW - 1} aria-label={t('mappage.prev')} onClick={() => setAt(Math.max(WINDOW - 1, i - 1))}>‹</button>
        <label>{t('rweek.weeks')} <input type="range" min={WINDOW - 1} max={end} value={i} aria-valuetext={span} onInput={(e) => setAt(parseInt((e.target as HTMLInputElement).value, 10))} /></label>
        <button type="button" class="btn small" disabled={i >= end} aria-label={t('mappage.next')} onClick={() => setAt(Math.min(end, i + 1))}>›</button>
        {d.population_source && <label><input type="checkbox" checked={count} onChange={(e) => setCount((e.target as HTMLInputElement).checked)} /> {t('rweek.showCounts')}</label>}
      </div>
      {!table && stat && <stat.RegionMap svgRef={svgRef} iso3={iso3} values={model.values} labels={model.labels} breaks={model.breaks} marked={hot} title={t('map.aria', { title: `${title}, ${span}` })} />}
      {!table && <MapLegend breaks={model.breaks} title={metric} />}
      {!table && hot.length > 0 && <p class="small">{t('clusters.outline')}</p>}
      {table && <div class="tablewrap" tabIndex={0}><table class="data">
        <thead><tr><th scope="col">{t('regions.col.region')}</th><th scope="col" class="n">{t('rweek.count')}</th>{d.population_source && <th scope="col" class="n">{t('rweek.rate')}</th>}</tr></thead>
        <tbody>{shown.map((u) => { const s = windowSum(u.values, i) as number; return <tr key={u.id}><th scope="row">{u.name}</th><td class="n">{num(s)}</td>{d.population_source && <td class="n">{u.population ? smart((s / u.population) * 1e5) : '–'}</td>}</tr>; })}</tbody>
      </table></div>}
      <p class="means">{t(rates ? 'rweek.meansRate' : 'rweek.means')}</p>
      <div class="btnrow">
        <button type="button" class="btn small" onClick={() => setTable(!table)}>{table ? t('action.viewMap') : t('action.viewData')}</button>
        <button type="button" class="btn small" disabled={table} onClick={() => doExport('png')}>{t('action.png')}</button>
        <button type="button" class="btn small" disabled={table} onClick={() => doExport('svg')}>{t('action.svg')}</button>
        <CiteButton rows={() => shown.map(u => ({
          record_id:['region',disease,iso3,u.id,d.periods[i],rates ? 'rate' : 'count'].join('/'),
          scope:u.name, iso3, value:model.values[u.id], unit:rates ? 'per_100000' : 'cases', population_year:rates ? d.population_source?.year : null, source_id:d.source_ids[0],
          numerator:windowSum(u.values,i), denominator:rates ? u.population : null,
          population_source:rates ? d.population_source?.url : null,
          period_start:d.periods[i-WINDOW+1], period_end:plusDays(d.periods[i],6)
        }))} prov={prov} title={`${title}, ${span}`} subtitle={metric} />
      </div>
      <h3>{t('spread.title.regions')}</h3>
      <SpreadSummary s={d.spread} unit="regions" name={(_, g) => g} back={52} />
      <Clusters c={d.clusters} />
      {d.population_source && <p class="small muted">{t('rweek.population')} <Ext url={d.population_source.url}>{d.population_source.source}</Ext></p>}
    </section>
  );
}

export function CountrySpread({ disease }: { disease: string }) {
  const { core, route } = useApp();
  const file = useAsync(() => (core.diseaseById[disease]?.has_spread ? getOptional<SpreadBlock & { skey: string; period_type: string; source_ids: string[]; method: { name: string; version: string } }>(`spread/${disease}.json`) : Promise.resolve(null)), [disease]);
  const s = file.data; const now = s?.history[s.history.length - 1];
  if (!s || !now) return null;
  const title = t('spread.title.countries');
  return (
    <section class="card">
      <header><div><h2>{title}</h2><p class="sub">{s.period_type === 'W' ? t('rweek.span', { from: date(plusDays(now.to, -21)), to: date(plusDays(now.to, 6)) }) : periodLabel(now.to, 'M')}</p></div>
        <SourceChip compact prov={{ title, origin: 'site-derived', sourceIds: s.source_ids, asOf: core.seriesByKey[s.skey]?.retrieved_at?.slice(0, 10) ?? null, snapshotId: route.snapshot ?? core.manifest.snapshot_id, series: [{ skey: s.skey }], method: s.method }} /></header>
      <SpreadSummary s={s} unit="countries" name={(id) => placeName(core, id)} back={s.period_type === 'W' ? 52 : 12} />
    </section>
  );
}
