/** Shared pieces for event-based outbreaks: provenance, neutral status labels, automated summaries with marked quotes. */
import { href } from '../lib/app';
import type { Core, EventIdx } from '../lib/data';
import { date, num, t } from '../lib/i18n';
import type { Prov } from '../lib/prov';
import { placeName } from '../lib/series';
import { diseaseName } from './Layout';
import { CiteButton } from './Cite';
import { SourceChip, useApp } from './SourceChip';

/** Grouping method as published in events/index.json (methods.grouping). Kept in step by a test. */
export const GROUPING = { version: '4', max_gap_days: 120, max_notice_countries: 10 };

export function eventProv(core: Core, e: EventIdx, snapshot: string | null): Prov {
  return {
    title: t('event.provTitle', { disease: diseaseName(core, e.disease), places: eventPlaces(core, e) }),
    origin: 'site-derived', sourceIds: Array.from(new Set([...e.source_ids, ...(e.locations.length ? ['geonames', 'naturalearth'] : [])])),
    asOf: e.last_report, asOfKind: 'published', snapshotId: snapshot ?? core.manifest.snapshot_id,
    method: { name: 'group_by_disease_place_gap', version: GROUPING.version, params: { max_gap_days: GROUPING.max_gap_days, max_notice_countries: GROUPING.max_notice_countries } },
    links: [{ label: t('event.originalNotice'), url: e.latest_url, kind: 'deep', sourceId: e.source_ids[e.source_ids.length - 1], external: true }],
    notes: [t('event.summaryNote')],
  };
}

export function eventPlaces(core: Core, e: EventIdx): string {
  if (!e.countries.length) return t('event.multiCountry');
  const names = e.countries.map((c) => placeName(core, c));
  return names.length > 4 ? `${names.slice(0, 4).join(', ')} +${names.length - 4}` : names.join(', ');
}

/** The event's stated figures as one sentence. Counts are given in the notice's own words, in quotation marks. */
export function eventStatement(core: Core, e: EventIdx): string {
  const head = `${diseaseName(core, e.disease)}, ${eventPlaces(core, e)}`;
  const src = core.sources[e.source_ids[e.source_ids.length - 1]]?.short_name ?? '';
  if (e.counts_suppressed || (!e.cases && !e.deaths)) return t('citep.stmt.eventNone', { head, n: e.n_reports, first: date(e.first_report, 'long'), last: date(e.last_report, 'long') });
  const quotes = [e.cases?.quote, e.deaths?.quote].filter(Boolean).map((q) => `“${q}”`).join('; ');
  return t('citep.stmt.event', { head, source: src, date: date((e.cases ?? e.deaths)!.as_of, 'long'), quotes });
}

export function EventCite({ e, inline }: { e: EventIdx; inline?: boolean }) {
  const { core, route } = useApp();
  // a quoted figure is cited to the notices alone, not to the gazetteer and boundaries used to place it on a map
  return <CiteButton inline={inline} prov={{ ...eventProv(core, e, route.snapshot), sourceIds: e.source_ids }} title={`${diseaseName(core, e.disease)}, ${eventPlaces(core, e)}`} statement={eventStatement(core, e)} url={href(route, 'outbreak/' + e.event_id)} />;
}

export function StatusBadge({ e }: { e: EventIdx }) {
  return <span class="badge" title={t('status.' + e.status + '.explain')}>{t('status.' + e.status)}</span>;
}

/** Countries of an outbreak that continues elsewhere, where notices state that it has ended. */
export function OverIn({ e }: { e: EventIdx }) {
  const { core } = useApp();
  if (!e.countries_over?.length || e.status === 'declared_over') return null;
  return <span class="muted overin">{t('event.overIn', { places: e.countries_over.map((c) => placeName(core, c)).join(', ') })}</span>;
}

/** What happened, in the source's own words: one unchanged sentence with its source and date. When no sentence of the
 *  notice qualifies, the figure the notice states is quoted; failing that, the reader is told there is none. */
export function EventWhat({ e }: { e: EventIdx }) {
  const { core } = useApp();
  const link = (url: string, source: string | undefined, day: string) => <a class="ext" href={url} target="_blank" rel="noopener noreferrer">{t('event.what', { source: core.sources[source ?? '']?.short_name ?? '', date: date(day, 'long') })}</a>;
  if (e.what) return <span data-testid="event-what">{link(e.what.url, e.what.source_id, e.what.published)} <q class="quote" lang="en">{e.what.quote}</q></span>;
  if (e.cases) return <span data-testid="event-what">{t('event.stated', { date: date(e.cases.as_of, 'long') })} <q class="quote" lang="en">{e.cases.quote}</q>.{e.counts_suppressed && <> {t('event.countsHidden.' + e.counts_suppressed)}</>}</span>;
  // Data written before the field existed (earlier briefings, a cached copy) has not been read for a sentence: say nothing.
  if (e.what === undefined) return null;
  return <span class="muted" data-testid="event-what">{t('event.noQuote')}</span>;
}

/** Conservative, template-built summary. Quoted source phrases are visibly marked; nothing is presented as the source's own words otherwise. */
export function EventSummary({ e, core }: { e: EventIdx; core: Core }) {
  const src = e.source_ids.map((s) => core.sources[s]?.short_name ?? s).join(', ');
  return (
    <div data-testid="event-summary">
      {e.what && <p class="what"><EventWhat e={e} /></p>}
      <p>
        {t('event.sum.intro', { n: e.n_reports, source: src, disease: diseaseName(core, e.disease), places: eventPlaces(core, e), first: date(e.first_report, 'long'), last: date(e.last_report, 'long') })}{' '}
        {e.cases && <>{t('event.sum.cases', { date: date(e.cases.as_of, 'long') })} <q class="quote" lang="en">{e.cases.quote}</q>. </>}
        {e.deaths && <>{t('event.sum.deaths')} <q class="quote" lang="en">{e.deaths.quote}</q>. </>}
        {e.counts_suppressed && <>{t('event.countsHidden.' + e.counts_suppressed)} </>}
        {!e.cases && !e.deaths && <>{t('event.sum.noCounts')} </>}
        {t('status.' + e.status + '.explain')}
      </p>
      <p class="small muted"><span class="badge">{t('event.automated')}</span> {t('event.summaryNote')} <a class="ext" href={e.latest_url} target="_blank" rel="noopener noreferrer">{t('event.originalNotice')}</a></p>
    </div>
  );
}

export function EventRow({ e, showScore }: { e: EventIdx; showScore?: boolean }) {
  const { core, route } = useApp();
  return (
    <li class="eventrow">
      <div class="row">
        <a href={href(route, 'outbreak/' + e.event_id)}><b>{diseaseName(core, e.disease)}</b></a> <span class="where">{eventPlaces(core, e)}<OverIn e={e} /></span>
        <StatusBadge e={e} />
      </div>
      <div class="what"><EventWhat e={e} /></div>
      <dl class="facts">
        <div><dt>{t('outbreak.lastReport')}</dt><dd>{date(e.last_report)} <span class="muted">{t('event.nReports', { n: e.n_reports })}</span></dd></div>
        {e.cases && !e.counts_suppressed && <div><dt>{t('outbreak.cases')}</dt><dd><b>{num(e.cases.value)}</b> {t('def.' + e.cases.case_definition)} <span class="muted">{t('event.countFrom', { date: date(e.cases.as_of) })}</span></dd></div>}
        {e.deaths && !e.counts_suppressed && <div><dt>{t('outbreak.deaths')}</dt><dd><b>{num(e.deaths.value)}</b> <span class="muted">{t('event.countFrom', { date: date(e.deaths.as_of) })}</span></dd></div>}
        {showScore && <div><dt>{t('rank.score')}</dt><dd>{e.rank.score.toFixed(3)}</dd></div>}
      </dl>
      {(e.cases || e.deaths) && !e.counts_suppressed && <p class="small muted cap" title={t('event.autoExplain')}>{t('event.autoCheck')}</p>}
      <div style={{ marginTop: '4px' }} class="chipline"><SourceChip prov={eventProv(core, e, route.snapshot)} compact /> <EventCite e={e} inline /></div>
    </li>
  );
}
