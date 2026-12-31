import { overviewRow } from '../lib/figure';
/** Disease list and disease detail. Event-only diseases get the same page with no time-series section. */
import { href } from '../lib/app';
import { getJSON, getOptional, type EventIdx, type Overview as Ov, type PType } from '../lib/data';
import { date, num, periodInSentence, periodLabel, smart, t } from '../lib/i18n';
import { mapMetricLabel, placeName, seriesLabel, measureLabel, samePeriodPastYears } from '../lib/series';
import type { SeriesData } from '../lib/transforms';
import { ChartCard } from '../components/ChartCard';
import { CiteButton, globalStatement } from '../components/Cite';
import { FeedLink } from '../components/FeedLink';
import { loadReporting, reportingShort } from '../components/ReportingHealth';
import { ContextLinks } from '../components/ContextLinks';
import { LinkedReports } from '../components/LinkedReports';
import { EventRow } from '../components/Events';
import { RecentReports } from '../components/Recent';
import { CountrySpread } from '../components/RegionsWeekly';
import { useState } from 'preact/hooks';
import { AgeBadge, Breakdown, DiseaseBadge, ErrorBox, Ext, Loading, diseaseName, useAsync, HowToRead } from '../components/Layout';
import { SourceChip, useApp } from '../components/SourceChip';
import { NotFound } from './Policies';
import { WatchButton } from './Watchlists';

export function Diseases() {
  const { core, route } = useApp();
  const events = useAsync(() => getJSON<{ events: EventIdx[] }>('events/index.json'), []);
  const count = (id: string) => (events.data?.events ?? []).filter((e) => e.disease === id).length;
  const type = route.params.get('type') ?? '';
  const list = core.diseases.filter((d) => !type || d.badge === type).filter((d) => d.has_timeseries || count(d.id) > 0 || events.loading);
  return (
    <>
      <h1>{t('diseases.title')}</h1>
      <p class="lead">{t('diseases.lead')}</p>
      <div class="tabs">
        <a href={href(route, 'diseases', { type: null })} aria-current={!type ? 'page' : undefined}>{t('filter.allTypes')}</a>
        <a href={href(route, 'diseases', { type: 'timeseries' })} aria-current={type === 'timeseries' ? 'page' : undefined}>{t('badge.timeseries')}</a>
        <a href={href(route, 'diseases', { type: 'events-only' })} aria-current={type === 'events-only' ? 'page' : undefined}>{t('badge.events-only')}</a>
      </div>
      <div class="grid three rows">
        {list.map((d) => (
          <section class="card" key={d.id}>
            <h2 style={{ fontSize: '1.05rem' }}><a href={href(route, 'disease/' + d.id)}>{diseaseName(core, d.id)}</a></h2>
            <p><DiseaseBadge d={d} /> <span class="small muted">{t('diseases.events', { n: count(d.id) })}</span></p>
          </section>
        ))}
        {count('other') > 0 && <section class="card"><h2 style={{ fontSize: '1.05rem' }}><a href={href(route, 'outbreaks', { d: 'other' })}>{t('disease.other')}</a></h2><p><span class="badge ev">{t('badge.events-only')}</span> <span class="small muted">{t('diseases.events', { n: count('other') })}</span></p><p class="small muted">{t('diseases.otherNote')}</p></section>}
      </div>
    </>
  );
}

/** Context for the headline figure: the same week (or month) in each of the last five years, as a small table with
 *  bars. It describes what was reported; the number of countries reporting is shown because it changes the total. */
function PastYears({ o, measure }: { o: Ov; measure: string }) {
  const i = o.global.p.indexOf(o.anchor);
  const past = samePeriodPastYears(o.global.p, o.global.v, o.anchor, o.period_type);
  if (i < 0 || past.filter((x) => x.value !== null).length < 2) return null;
  const rows = [{ period: o.anchor, year: parseInt(o.anchor.slice(0, 4), 10), value: o.global.v[i] as number | null, index: i }, ...past];
  const max = Math.max(1, ...rows.map((r) => r.value ?? 0));
  const known = rows.filter((r): r is typeof r & { value: number } => r.value !== null);
  const hi = known.reduce((a, b) => (b.value > a.value ? b : a)); const lo = known.reduce((a, b) => (b.value < a.value ? b : a));
  return (
    <section class="card pastyears" data-testid="past-years">
      <h2>{t('pastyears.title.' + o.period_type)}</h2>
      <p class="sub">{measure} · {t('pastyears.sub')}</p>
      <table class="data bars">
        <thead><tr><th scope="col">{t('table.period')}</th><th scope="col" class="n">{measure}</th><th scope="col" aria-hidden="true"></th><th scope="col" class="n">{t('pastyears.countries')}</th></tr></thead>
        <tbody>{rows.map((r, k) => (
          <tr key={r.year} class={k === 0 ? 'now' : undefined}>
            <th scope="row">{r.period ? periodLabel(r.period, o.period_type) : String(r.year)}{k === 0 && <> <span class="badge ts">{t('pastyears.latest')}</span></>}</th>
            <td class="n">{r.value === null ? t('pastyears.none') : num(r.value)}</td>
            <td class="barcell" aria-hidden="true">{r.value !== null && <span class="bar" style={{ width: Math.max(1, (r.value / max) * 100) + '%' }} />}</td>
            <td class="n">{r.index >= 0 && o.global.n?.[r.index] !== undefined ? num(o.global.n[r.index]) : '–'}</td>
          </tr>
        ))}</tbody>
      </table>
      {hi.year !== lo.year && <p>{t('pastyears.range', { n: known.length, hiYear: String(hi.year), hi: num(hi.value), loYear: String(lo.year), lo: num(lo.value) })}</p>}
      <HowToRead><p>{t('pastyears.note')}</p></HowToRead>
    </section>
  );
}

/** Diseases that countries count in too many different ways for a ranking to mean anything. */
const BY_NAME = new Set(['dengue']);
/** The places a table lists: the highest values, without places with fewer than 20 cases (a handful of cases in a small
 *  population makes a high rate by chance), which are named apart. For a share of samples it is the number tested that
 *  counts: places with fewer than 100 (`few_samples`, the same mark that hatches them on the map) are named apart. */
export function rankedPlaces(o: Pick<Ov, 'latest' | 'map_metric' | 'disease'>, nameOf: (iso3: string) => string, limit = 15) {
  const all = Object.entries(o.latest).filter(([, r]) => r.metric_value !== null && (o.map_metric !== 'percent_positive'
    || (r.n_periods * 2 >= (r.window_periods ?? 4) && (r.specimens ?? 0) >= 50 && r.detections_paired != null)));
  const share = o.map_metric === 'percent_positive';
  const few = (r: Ov['latest'][string]) => (share ? !!r.few_samples || (r.specimens ?? 0) < 100 : (r.value ?? 0) < 20);
  const big = all.filter(([, r]) => !few(r));
  const byName = BY_NAME.has(o.disease);
  big.sort((a, b) => (byName ? nameOf(a[0]).localeCompare(nameOf(b[0])) : (b[1].metric_value as number) - (a[1].metric_value as number) || a[0].localeCompare(b[0])));
  return { top: byName ? big : big.slice(0, limit), small: all.filter(([, r]) => few(r) && (share || (r.value ?? 0) > 0)).map(([k]) => k).sort((a, b) => nameOf(a).localeCompare(nameOf(b))) };
}

export function DiseasePage({ id }: { id: string }) {
  const { core, route } = useApp();
  const d = core.diseaseById[id];
  const ov = useAsync(() => (d?.has_timeseries ? getOptional<Ov>(`overview/${id}.json`) : Promise.resolve(null)), [id]);
  const events = useAsync(() => getJSON<{ events: EventIdx[] }>('events/index.json'), []);
  const regions = useAsync(() => getOptional<{ countries: Record<string, { years: [number, number]; latest_year: number | null; n_matched: number }> }>(`subnational/${id}/index.json`), [id]);
  const weekly = useAsync(() => getOptional<{ diseases: Record<string, Record<string, { to: string }>> }>('subnational/weekly.json'), []);
  const [panelOn, setPanelOn] = useState(false);
  const rep = useAsync(() => (d?.has_timeseries ? loadReporting(id) : Promise.resolve(null)), [id]);
  if (!d) return <NotFound />;
  const name = diseaseName(core, id);
  const mine = (events.data?.events ?? []).filter((e) => e.disease === id).sort((a, b) => (a.last_report < b.last_report ? 1 : -1));
  const o = ov.data;
  const meta = o ? core.seriesByKey[o.skey] : null;
  const global: SeriesData | null = o ? { id: 'global', label: t('disease.globalLabel', { n: Math.max(...o.global.n) }), p: o.global.p, v: o.global.v, n: o.global.n, ptype: o.period_type as PType, incompleteFrom: o.incomplete_from } : null;
  // Constant panel: the same countries in every period, so a change in who reported cannot move the line.
  const panel = o?.global_panel && o.global_panel.n_panel > 0 ? o.global_panel : null;
  const panelSeries: SeriesData | null = o && panel ? { id: 'panel', label: t('panel.label', { n: panel.n_panel }), p: panel.p, v: panel.v as number[], n: panel.n, ptype: o.period_type as PType, incompleteFrom: o.incomplete_from } : null;
  const nLatest = o ? o.global.n[o.global.p.indexOf(o.anchor)] : undefined;
  const { top, small } = o ? rankedPlaces(o, (k) => placeName(core, k)) : { top: [], small: [] };
  const byName = !!o && BY_NAME.has(id);
  const rec = core.reconciliation[id];
  const byWeek = weekly.data?.diseases[id] ?? {};
  const regionList: Record<string, { years: [number, number]; latest_year: number | null }> = { ...(regions.data?.countries ?? {}) };
  for (const [k, v] of Object.entries(byWeek)) if (!regionList[k]) { const y = parseInt(v.to.slice(0, 4), 10); regionList[k] = { years: [y, y], latest_year: y }; }
  return (
    <>
      <div class="row"><h1>{name}</h1><WatchButton item={{ kind: 'disease', disease: id }} /></div>
      <p><DiseaseBadge d={d} />{d.seasonal && <> <span class="badge">{t('disease.seasonal')}</span></>}{meta?.stale && <> <span class="badge stale">{t('badge.stale')}</span></>}</p>
      <p class="lead">{t(d.has_timeseries ? 'disease.leadTs' : 'disease.leadEvents', { name })}</p>
      {ov.loading && <Loading />}
      {o && global && meta && (
        <>
          {panelSeries && <p class="small"><label><input type="checkbox" checked={panelOn} onChange={(e) => setPanelOn((e.target as HTMLInputElement).checked)} data-testid="panel-toggle" /> {t('panel.toggle', { n: panel!.n_panel, pct: Math.round(panel!.min_coverage * 100) })}</label></p>}
          <ChartCard id="disease-global" title={t('disease.globalTitle', { name })} series={[panelOn && panelSeries ? panelSeries : global]}
            prov={{ title: t('disease.globalTitle', { name }), origin: 'site-derived', sourceIds: [meta.source_id], asOf: meta.retrieved_at?.slice(0, 10) ?? null, snapshotId: o.snapshot_id, series: [{ skey: o.skey }], method: { name: 'sum_reporting_countries', version: '1' }, caseDefinitions: [meta.case_definition] }}
            yLabel={t('metric.' + meta.metric)} means={t('disease.globalMeans')} embed={{ kind: 'chart', params: { d: id, global: '1' } }} tours={['epicurve', 'recentlow']} />
          <p class="small muted">{nLatest !== undefined && o.global.n_total ? t('total.nOfNPeriod', { n: nLatest, N: o.global.n_total, period: periodLabel(o.anchor, o.period_type) }) : ''} <AgeBadge period={o.anchor} ptype={o.period_type} /> {panelOn && panel && t('panel.explain', { n: panel.n_panel, pct: Math.round(panel.min_coverage * 100) })}
            {(() => { const i = o.global.p.indexOf(o.anchor); const v = i >= 0 ? o.global.v[i] : null; if (v === null || v === undefined) return null;
              return <> <CiteButton inline rows={() => [{ record_id: o.skey + '.global@' + o.anchor, scope: 'reporting_countries',
                period_start: o.anchor, period_type: o.period_type, value: v, reporters: nLatest, unit: meta.metric,
                source_id: meta.source_id, case_definition: meta.case_definition }]} title={t('disease.globalTitle', { name })} prov={{ title: t('disease.globalTitle', { name }), origin: 'site-derived', sourceIds: [meta.source_id], asOf: meta.retrieved_at?.slice(0, 10) ?? null, snapshotId: o.snapshot_id, series: [{ skey: o.skey }], method: { name: 'sum_reporting_countries', version: '1' }, caseDefinitions: [meta.case_definition] }}
                statement={globalStatement(name, periodLabel(o.anchor, o.period_type), num(v), `${measureLabel(meta.metric, meta.case_definition)}`, nLatest, o.global.n_total)} /></>; })()}</p>
          {!!o.global.same_places?.length && <ul class="plainlist" data-testid="same-places">{o.global.same_places.map((c) => (
            <li key={c.kind}>{t('same.' + o.period_type, { n: c.n, a: num(c.value), b: num(c.other_value), period: periodInSentence(c.period, o.period_type), other: periodInSentence(c.other, o.period_type) })}{c.share !== undefined && c.other_share !== undefined && <> {t('same.share', { a: Math.round(c.share * 100), b: Math.round(c.other_share * 100), period: periodInSentence(c.period, o.period_type), other: periodInSentence(c.other, o.period_type) })}</>}</li>
          ))}</ul>}
          {!!o.global.zeros_unconfirmed?.length && <p class="small" data-testid="zeros-unconfirmed">{t('zeros.unconfirmed', { n: o.global.zeros_unconfirmed.length, places: o.global.zeros_unconfirmed.map((k) => placeName(core, k)).join(', ') })}</p>}
          <Breakdown g={o.global} ptype={o.period_type} />
          <PastYears o={o} measure={measureLabel(meta.metric, meta.case_definition)} />
          {meta.case_definition === 'mixed' && <div class="notice warn" role="note">{t('warn.mixedSeries')}</div>}
          <RecentReports disease={id} />
          <CountrySpread disease={id} />
          <section class="card">
            <header><h2>{t(byName ? 'disease.values' : 'disease.top', { metric: mapMetricLabel(core, id, o.method.window_periods, o.period_type) })}</h2>
              <SourceChip compact prov={{ title: t('disease.top', { metric: mapMetricLabel(core, id, o.method.window_periods, o.period_type) }), origin: 'site-derived', sourceIds: o.source_ids, asOf: meta.retrieved_at?.slice(0, 10) ?? null, snapshotId: o.snapshot_id, series: [{ skey: o.skey }], method: { name: o.method.name, version: o.method.version, params: { window_periods: o.method.window_periods } } }} /></header>
            <p class="sub">{periodLabel(o.anchor, o.period_type)} · {t(o.map_metric === 'percent_positive' ? 'disease.positivity' : byName ? 'disease.alphabetical' : 'disease.topCaveat')}</p>
            <div class="tablewrap" tabIndex={0}><table class="data">
              <thead><tr><th scope="col">{t('table.place')}</th><th scope="col" class="n">{mapMetricLabel(core, id, o.method.window_periods, o.period_type)}</th>{o.map_metric === 'percent_positive' ? <><th scope="col" class="n">{t('metric.detections')}</th><th scope="col" class="n">{t('metric.specimens_processed')}</th></> : <th scope="col" class="n">{t('table.count')}</th>}{rep.data && <th scope="col" title={t('health.explain')}>{t('health.title')}</th>}</tr></thead>
              <tbody>{top.map(([k, r]) => <tr key={k}><th scope="row"><a href={href(route, 'place/' + k, { d: id })}>{placeName(core, k)}</a></th><td class="n">{smart(r.metric_value)}{' '}
                <CiteButton inline title={name + ' · ' + placeName(core,k)} rows={() => [overviewRow(core,o,k)]}
                  prov={{title:name, origin:'site-derived', asOf:null, sourceIds:o.source_ids, snapshotId:o.snapshot_id,
                    series:[{skey:o.skey,iso3:k}],method:o.method}} />{o.map_metric !== 'percent_positive' && <div class="small">{t('rate.fixed', { year: r.population_year ?? (o.snapshot_id === core.manifest.snapshot_id ? core.places[k]?.population_year : null) ?? '–' })}</div>}</td>{o.map_metric === 'percent_positive' ? <><td class="n">{num(r.detections_paired)}</td><td class="n">{num(r.specimens)}</td></> : <td class="n">{num(r.value)}</td>}{rep.data && <td class="small" data-testid="reporting-badge">{reportingShort(rep.data, k) ?? '–'}</td>}</tr>)}</tbody>
            </table></div>
            {small.length > 0 && <p class="small muted" data-testid="small-counts">{t(o.map_metric === 'percent_positive' ? 'disease.smallSamples' : 'disease.small', { places: small.map((k) => placeName(core, k)).join(', ') })}</p>}
            <p class="small"><a href={href(route, '', { d: id })}>{t('disease.seeMap')}</a></p>
          </section>
        </>
      )}

      <section class="card">
        <h2>{t('disease.events', { name })}</h2>
        <FeedLink kind="disease" id={id} name={name} />
        {!mine.length && !events.loading && <p class="muted">{t('disease.noEvents')}</p>}
        <ul class="list">{mine.slice(0, 12).map((e) => <EventRow key={e.event_id} e={e} />)}</ul>
        {mine.length > 12 && <p><a href={href(route, 'outbreaks', { d: id })}>{t('overview.allOutbreaks', { n: mine.length })}</a></p>}
      </section>

      {d.series.length > 0 && (
        <section class="card">
          <h2>{t('disease.seriesTitle')}</h2>
          <p class="sub">{t('disease.seriesSub')}</p>
          <ul class="list small">
            {d.series.filter((s) => route.mode === 'analyst' || s.skey === d.default_skey || s.n_places > 20).map((s) => (
              <li key={s.skey}><b>{seriesLabel(core, s, { withSource: true })}</b> · {t('ptype.' + s.period_type)} · {t('disease.nPlaces', { n: s.n_places })} <span class="badge">{t('origin.' + s.origin_type)}</span>{s.stale && <> <span class="badge stale">{t('badge.stale')}</span></>}{s.skey === d.default_skey && <> <span class="badge ts">{t('place.defaultSeries')}</span></>}
                <div class="muted">{s.case_definition_note} {s.surveillance_system_note}</div>
                {s.date_basis && <div class="muted">{t('datebasis.label')}: {t('datebasis.' + s.date_basis)}{s.date_basis_field ? ` (${t('datebasis.field', { field: s.date_basis_field })})` : ''}</div>}</li>
            ))}
          </ul>
          {rec && <p class="small">{t('disease.reconcile', { overlaps: num(rec.overlaps), n: num(rec.disagreements) })}</p>}
        </section>
      )}
      <section class="card">
        <h2>{t('disease.ids')}</h2>
        <dl class="small" style={{ display: 'grid', gridTemplateColumns: 'auto 1fr', gap: '4px 12px' }}>
          <dt>ICD-11</dt><dd>{d.icd11 ? <Ext url={`https://icd.who.int/browse/2024-01/mms/en#/?q=${d.icd11}`}>{d.icd11}</Ext> : t('disease.idBlank')}</dd>
          <dt>MeSH</dt><dd>{d.mesh ? <Ext url={`https://meshb.nlm.nih.gov/record/ui?ui=${d.mesh}`}>{d.mesh}</Ext> : t('disease.idBlank')}</dd>
        </dl>
        <p class="small muted">{t('disease.idsNote')}</p>
      </section>
      <LinkedReports disease={id} />
      <ContextLinks disease={id} />
      {regions.data && Object.keys(regionList).length > 0 && (
        <section class="card">
          <h2>{t('disease.regionsTitle')}</h2>
          <p class="small muted">{t('disease.regionsLead')}</p>
          <ul class="cols">{Object.entries(regionList).map(([k, v]) => [placeName(core, k), k, v] as const).sort((a, b) => a[0].localeCompare(b[0])).map(([nm, k, v]) =>
            <li key={k}><a href={href(route, 'place/' + k, { d: id }) + (byWeek[k] ? '#place-regions-weekly' : '#place-regions')}>{nm}</a> <span class="small muted">{v.years[0] === v.years[1] ? v.years[0] : `${v.years[0]}–${v.latest_year ?? v.years[1]}`}{byWeek[k] ? ` · ${t('rweek.badge', { date: date(byWeek[k].to) })}` : ''}</span></li>)}</ul>
        </section>
      )}
    </>
  );
}
