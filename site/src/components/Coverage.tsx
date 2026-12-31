/** Vaccination coverage of a country: WHO/UNICEF estimates as published on data.who.int. Background only, never used in a calculation. */
import { getOptional } from '../lib/data';
import { date, num, t } from '../lib/i18n';
import type { Prov } from '../lib/prov';
import type { SeriesData } from '../lib/transforms';
import { Chart, PALETTE } from './Chart';
import { SeriesTable } from './ChartCard';
import { Ext, useAsync } from './Layout';
import { SourceChip, useApp } from './SourceChip';

interface Dose { values: (number | null)[]; zero_years: number[] }
export interface CoverageFile {
  years: number[]; checked_at: string | null; source_ids: string[]; snapshot_id: string;
  indicators: { key: string; url: string; file_url: string; file_modified: string | null }[]; places: Record<string, Record<string, Dose>>;
}

/** "2000–2003, 2008": years in a row are joined. */
export function yearRanges(years: number[]): string {
  const out: [number, number][] = [];
  for (const y of years) { const last = out[out.length - 1]; if (last && last[1] === y - 1) last[1] = y; else out.push([y, y]); }
  return out.map(([a, b]) => (a === b ? String(a) : `${a}–${b}`)).join(', ');
}

const load = () => getOptional<CoverageFile>('vaccine_coverage.json');
export function Coverage({ iso3, name }: { iso3: string; name: string }) {
  const { core } = useApp();
  const file = useAsync(load, []);
  return file.data ? <CoverageCard f={file.data} iso3={iso3} name={name} snapshot={core.manifest.snapshot_id} /> : null;
}

export function CoverageCard({ f, iso3, name, snapshot }: { f: CoverageFile; iso3: string; name: string; snapshot: string }) {
  const own = f.places[iso3];
  if (!own) return null;
  const doses = f.indicators.filter((i) => own[i.key]);
  const end = f.years.length - 1; const year = f.years[end];
  const title = t('cover.title', { name });
  const series: SeriesData[] = doses.map((i) => ({ id: i.key, label: t('cover.' + i.key), p: f.years.map((y) => `${y}-01-01`), v: own[i.key].values, ptype: 'Y' }));
  const modified = f.indicators.map((i) => i.file_modified).filter(Boolean).map((m) => new Date(m!).toISOString().slice(0, 10)).sort().pop();
  const prov: Prov = { title, origin: 'source-reported', sourceIds: f.source_ids, asOf: f.checked_at?.slice(0, 10) ?? null, snapshotId: snapshot,
    links: doses.map((i) => ({ label: `data.who.int: ${t('cover.' + i.key)}`, url: i.url, external: true })) };
  return (
    <section class="card" id="place-coverage" data-testid="coverage">
      <header><h2>{title}</h2><SourceChip prov={prov} /></header>
      <p class="sub">{t('cover.lead', { year })}</p>
      <div class="figures">
        {doses.map((i, n) => {
          const v = own[i.key].values[end];
          return <div key={i.key}><span class="k"><span aria-hidden="true" style={{ display: 'inline-block', width: '10px', height: '10px', marginRight: '6px', background: PALETTE[n] }} />{t('cover.' + i.key)}</span>
            {v === null ? <b class="words">{t('cover.none')}</b> : <b>{num(v / 100, { style: 'percent', maximumFractionDigits: 0 })}</b>}<span class="s">{year}</span></div>;
        })}
      </div>
      {series.some((s) => s.v.some((v) => v !== null)) && <Chart series={series} ariaLabel={title} yLabel={t('cover.unit')} domain={{ y1: 92 }} height={260} />}
      {doses.filter((i) => own[i.key].zero_years.length).map((i) => <p class="small" key={i.key}>{t('cover.zeros', { dose: t('cover.' + i.key), years: yearRanges(own[i.key].zero_years) })}</p>)}
      <p class="small muted">{t('cover.note')} {modified && t('cover.newer', { date: date(modified) })} <Ext url="https://immunizationdata.who.int/">{t('cover.newerLink')}</Ext></p>
      <details><summary>{t('cover.table')}</summary><SeriesTable series={series} /></details>
    </section>
  );
}
