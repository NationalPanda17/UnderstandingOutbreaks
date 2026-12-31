/** Recent reports by other organizations, from ReliefWeb: titles and links only. Reading matter beside the notices; no figure on
 *  this site comes from them. */
import { useState } from 'preact/hooks';
import { getOptional } from '../lib/data';
import { date, t } from '../lib/i18n';
import { placeName } from '../lib/series';
import { Ext, diseaseName, useAsync } from './Layout';
import { useApp } from './SourceChip';

export interface LinkedReport { id: string; title: string; url: string; published: string; publishers: string[]; countries: string[]; format: string | null; languages: string[] }
export interface ReportsFile { disease: string; checked_at: string | null; window_days: number; total: number; reports: LinkedReport[]; source_ids: string[] }

/** Reports about any of these places; every report when no place is given. */
export const reportsFor = (all: LinkedReport[], places?: string[]) => (places?.length ? all.filter((r) => r.countries.some((c) => places.includes(c))) : all);

const FIRST = 6;
export function LinkedReports({ disease, places }: { disease: string; places?: string[] }) {
  const { core, route } = useApp();
  // Earlier versions of this list are not kept, so a page that shows the site as it was on a past day leaves it out.
  const show = !route.snapshot && !!core.diseaseById[disease]?.has_reports;
  const file = useAsync(() => (show ? getOptional<ReportsFile>(`reports/${disease}.json`) : Promise.resolve(null)), [disease, show]);
  const [all, setAll] = useState(false);
  const f = file.data;
  const rows = f && f.disease === disease ? reportsFor(f.reports, places) : [];
  if (!show || !f || !rows.length) return null;
  return (
    <section class="card" data-testid="linked-reports">
      <h2>{t('reports.title', { disease: diseaseName(core, disease) })}</h2>
      <p class="sub">{t('reports.note', { days: f.window_days })}</p>
      <ul class="list small">
        {(all ? rows : rows.slice(0, FIRST)).map((r) => (
          <li key={r.id}>
            <span lang={r.languages[0]}><Ext url={r.url}>{r.title}</Ext></span>
            <div class="muted">{date(r.published)} · {r.publishers.join(', ')}{r.countries.length > 0 && r.countries.length <= 3 ? ' · ' + r.countries.map((c) => placeName(core, c)).join(', ') : ''}</div>
          </li>
        ))}
      </ul>
      {rows.length > FIRST && <button type="button" class="btn small" onClick={() => setAll(!all)}>{all ? t('reports.fewer') : t('reports.all', { n: rows.length })}</button>}
      <p class="small muted">{t('reports.source')} <Ext url={core.sources.reliefweb.landing_url}>ReliefWeb</Ext>{f.checked_at ? ' · ' + t('reports.checked', { date: date(f.checked_at.slice(0, 10)) }) : ''}</p>
    </section>
  );
}
