/** The newest weekly or monthly counts of a disease whose headline figure is yearly. They are shown beside the headline, never
 *  in its place: they cover fewer countries and can count something wider (cholera together with acute watery diarrhoea). */
import { href } from '../lib/app';
import { getOptional, type PType } from '../lib/data';
import { date, num, periodLabel, t } from '../lib/i18n';
import { seriesProv } from '../lib/prov';
import { placeName } from '../lib/series';
import { ChartCard } from './ChartCard';
import { useState } from 'preact/hooks';
import { diseaseName, useAsync } from './Layout';
import { SourceChip, useApp } from './SourceChip';

export interface RecentPlace { skey: string; period_type: string; from: string; to: string; n_periods: number; value: number; year_before: number | null }
export interface RecentFile { disease: string; places: Record<string, RecentPlace>; source_ids: string[]; method: { name: string; version: string };
  total?: { skey: string; period_type: string; p: string[]; v: number[]; n: number[]; incomplete_from: string } }

export const loadRecent = (disease: string) => getOptional<RecentFile>(`recent/${disease}.json`);
/** "4 weeks from Nov 2" or "October 2026" */
export const recentSpan = (r: RecentPlace) => (r.period_type === 'W' && r.n_periods > 1 ? t('recent.weeks', { n: r.n_periods, from: date(r.from) }) : periodLabel(r.to, r.period_type));
/** Newest reports first, then by country: counts for different spans are not ranked against each other. */
export function recentRows(f: RecentFile, name: (iso3: string) => string): [string, RecentPlace][] {
  return Object.entries(f.places).sort((a, b) => b[1].to.localeCompare(a[1].to) || name(a[0]).localeCompare(name(b[0])));
}

const FIRST = 15;
export function RecentReports({ disease }: { disease: string }) {
  const { core, route } = useApp();
  const file = useAsync(() => (core.diseaseById[disease]?.has_recent ? loadRecent(disease) : Promise.resolve(null)), [disease]);
  const [all, setAll] = useState(false);
  const f = file.data;
  if (!f) return null;
  const rows = recentRows(f, (k) => placeName(core, k));
  const title = disease === 'cholera' ? t('recent.titleAwd') : t('recent.title', { disease: diseaseName(core, disease) });
  const prov = seriesProv(core, title, Array.from(new Set(rows.map(([, r]) => r.skey))).map((skey) => ({ skey })), route.snapshot, { origin: 'site-derived', method: f.method });
  return (
    <>
      {f.total && <ChartCard id="disease-recent" title={title} prov={seriesProv(core, title, [{ skey: f.total.skey }], route.snapshot, { origin: 'site-derived', method: { name: 'sum_reporting_countries', version: '1' } })}
        series={[{ id: 'recent', label: t('disease.globalLabel', { n: Math.max(...f.total.n) }), p: f.total.p, v: f.total.v, n: f.total.n, ptype: f.total.period_type as PType, incompleteFrom: f.total.incomplete_from }]}
        yLabel={t('metric.cases')} means={t('recent.means')} />}
      {f.total && disease === 'cholera' && <div class="notice" role="note" data-testid="recent-note">{t('recent.awdNote')}</div>}
      <section class="card" data-testid="recent-reports">
        <header><h2>{t('recent.byCountry')}</h2><SourceChip compact prov={prov} /></header>
        <p class="sub">{t('recent.sub', { n: rows.length })}</p>
        <div class="tablewrap" tabIndex={0}><table class="data">
          <thead><tr><th scope="col">{t('table.place')}</th><th scope="col">{t('table.period')}</th><th scope="col" class="n">{t('metric.cases')}</th><th scope="col" class="n">{t('recent.yearBefore')}</th></tr></thead>
          <tbody>{(all ? rows : rows.slice(0, FIRST)).map(([k, r]) => <tr key={k}><th scope="row"><a href={href(route, 'place/' + k, { d: disease })}>{placeName(core, k)}</a></th><td>{recentSpan(r)}</td><td class="n">{num(r.value)}</td><td class="n">{r.year_before === null ? '–' : num(r.year_before)}</td></tr>)}</tbody>
        </table></div>
        {rows.length > FIRST && <button type="button" class="btn small" onClick={() => setAll(!all)}>{all ? t('recent.fewer') : t('recent.all', { n: rows.length })}</button>}
      </section>
    </>
  );
}
