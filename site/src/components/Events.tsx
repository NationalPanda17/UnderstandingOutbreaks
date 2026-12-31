import { bound, countText } from '../lib/counts';
/** Shared pieces for event-based outbreaks: provenance, neutral status labels, automated summaries with marked quotes. */
import { href } from '../lib/app';
import { WHO_REGIONS, type Core, type EventIdx } from '../lib/data';
import { date, num, t } from '../lib/i18n';
import type { Prov } from '../lib/prov';
import { placeName } from '../lib/series';
import { diseaseName } from './Layout';
import { CiteButton } from './Cite';
import { SourceChip, useApp } from './SourceChip';

/** Grouping method as published in events/index.json (methods.grouping). Kept in step by a test. */
export const GROUPING = { version: '4', max_gap_days: 120, max_notice_countries: 10 };

export function eventProv(core: Core, e: EventIdx, snapshot: string | null): Prov {
  const event = e as EventIdx & { grouping_version?: string; methods?: { grouping?: {version?: string} } };
  const version = event.grouping_version ?? event.methods?.grouping?.version;
  return {
    title: t('event.provTitle', { disease: diseaseName(core, e.disease), places: eventPlaces(core, e) }),
    origin: 'site-derived', sourceIds: Array.from(new Set([...e.source_ids, ...(e.locations.length ? ['geonames', 'naturalearth'] : [])])),
    asOf: e.last_report, asOfKind: 'published', snapshotId: snapshot ?? core.manifest.snapshot_id,
    method: version ? { name: 'group_by_disease_place_gap', version,
      params: version === GROUPING.version ? { max_gap_days: GROUPING.max_gap_days, max_notice_countries: GROUPING.max_notice_countries } : undefined } : undefined,
    links: [{ label: t('event.originalNotice'), url: e.latest_url, kind: 'deep', sourceId: e.source_ids[e.source_ids.length - 1], external: true }],
    notes: [t('event.summaryNote'), ...(!version ? [t('event.methodUnknown')] : [])],
  };
}

/** Countries where, by a person's reading of the notices, the outbreak continues. Empty when nobody recorded it. */
export function ongoingIn(e: Pick<EventIdx, 'country_status' | 'status'>): string[] {
  return e.status === 'ongoing' ? Object.entries(e.country_status ?? {}).filter(([, v]) => v.status === 'ongoing').map(([c]) => c) : [];
}

/** Where an outbreak is: the countries where it continues when a person recorded them, otherwise every country named. */
export function eventPlaces(core: Core, e: EventIdx): string {
  const going = ongoingIn(e);
  if (going.length) return going.map((c) => placeName(core, c)).join(', ');
  if (e.geographic_scope === 'global') return t('event.global');
  if (!e.countries.length) return t(e.geographic_scope === 'multiple_countries' ? 'event.multiple' : WHO_REGIONS.includes(e.geographic_scope as any) ? 'event.' + e.geographic_scope : 'event.multiCountry');
  const names = e.countries.map((c) => placeName(core, c));
  return names.length > 4 ? `${names.slice(0, 4).join(', ')} +${names.length - 4}` : names.join(', ');
}

/** The event's stated figures as one sentence. Counts are given in the notice's own words, in quotation marks. */
export function eventStatement(core: Core, e: EventIdx): string {
  const head = `${diseaseName(core, e.disease)}, ${eventPlaces(core, e)}`;
  const src = core.sources[(e.cases ?? e.deaths)?.report_id?.split(':')[0] ?? '']?.short_name ?? '';
  if (!e.cases && !e.deaths) return t('citep.stmt.eventNone', { head, n: e.n_reports, first: date(e.first_report, 'long'), last: date(e.last_report, 'long') });
  if ([e.cases, e.deaths].some(c => c && !c.report_id)) {
    return [head, ...(['cases', 'deaths'] as const).filter(k => e[k]).map(k => t('outbreak.' + k) + ' ' + countText(e[k])), t('figure.archive')].join(' · ');
  }
  const quotes = [e.cases?.quote, e.deaths?.quote].filter(Boolean).filter((q, i, all) => all.indexOf(q) === i).map((q) => `“${q}”`).join('; ');
  const details = (['cases', 'deaths'] as const).flatMap(k => {
    const c = e[k];
    return c ? [[countText(c), t('outbreak.' + k), k === 'cases' && e.cases && t('def.' + e.cases.case_definition),
      c.scope?.join(', '), c.population, c.period_start, c.data_as_of && t('event.dataAsOf', { date: c.data_as_of }),
      t('event.countFrom', { date: c.as_of }), c.report_id, c.url].filter(Boolean).join(' · ')] : [];
  });
  if (!quotes || (e.cases && e.deaths && e.cases.report_id !== e.deaths.report_id)) {
    return [head, ...details, quotes].filter(Boolean).join('\n');
  }
  return t('citep.stmt.event', { head, source: src, date: date((e.cases ?? e.deaths)!.as_of, 'long'), quotes }) + '\n' + details.join('\n');
}

export function EventCite({ e, inline }: { e: EventIdx; inline?: boolean }) {
  const { core, route } = useApp();
  // a quoted figure is cited to the notices alone, not to the gazetteer and boundaries used to place it on a map
  return <CiteButton event={e} inline={inline} prov={{ ...eventProv(core, e, route.snapshot), sourceIds: e.source_ids }} title={`${diseaseName(core, e.disease)}, ${eventPlaces(core, e)}`} statement={eventStatement(core, e)} url={href(route, 'outbreak/' + e.event_id)} />;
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

type Count = NonNullable<EventIdx['cases']> | NonNullable<EventIdx['deaths']>;

/** What a figure refers to: the day it is for when the notice says so, the countries it covers, and the notice's date. */
export function CountBasis({ c, e, long }: { c: Count; e: Pick<EventIdx, 'countries'>; long?: boolean }) {
  const { core } = useApp();
  if (!c.report_id || !c.as_of) return <>{t('figure.archive')}</>;
  const style = long ? 'long' : undefined;
  const part = c.scope?.length && (e.countries.length !== c.scope.length || e.countries.some((x) => !c.scope!.includes(x)));
  return <>{c.population && <><span lang="en">{c.population}</span> · </>}{part && <><b class="scope">{t('event.scope', { places: c.scope!.map((x) => placeName(core, x)).join(', ') })}</b> · </>}{c.data_as_of && <>{t('event.dataAsOf', { date: date(c.data_as_of, style) })} · </>}{t('event.countFrom', { date: date(c.as_of, style) })}</>;
}

/** Figures that wait for a person's check: the notice's sentence, never the number on its own. */
export function Withheld({ e }: { e: Pick<EventIdx, 'counts_withheld'> }) {
  const w = e.counts_withheld ?? {};
  const list = (['cases', 'deaths'] as const).filter((k) => w[k]);
  if (!list.length) return null;
  return <div class="small" data-testid="withheld">{list.map((k, i) => <p key={k}>{t('event.withheld.' + k)}{!(i > 0 && w[k]!.quote === w[list[0]]!.quote) && <> {t('event.stated', { date: date(w[k]!.as_of, 'long') })} <q class="quote" lang="en">{w[k]!.quote}</q></>}</p>)}</div>;
}

/** Cases with no stated outcome, only when one sentence gives cases, deaths and recoveries. Null otherwise. */
export function openOutcomes(e: Pick<EventIdx, 'cases' | 'deaths'>): number | null {
  if (!e.cases || !e.deaths || [e.cases, e.deaths].some(c => bound(c) !== 'exact') || !e.cases.quote || !e.cases.report_id || e.cases.report_id !== e.deaths.report_id || e.cases.quote !== e.deaths.quote) return null;
  const m = e.cases.quote.match(/(\d[\d\s\u00a0\u202f,]*)\s+recover(?:ies|ed)\b/);
  if (m && /\b(?:at least|at most|around|approximately|about|up to|more than|less than)\s*$/i.test(e.cases.quote.slice(0, m.index))) return null;
  const rec = m ? parseInt(m[1].replace(/\D/g, ''), 10) : NaN;
  const n = e.cases.value - e.deaths.value - rec;
  return Number.isFinite(n) && n >= 0 ? n : null;
}

/** Beside a quoted case fatality ratio of an outbreak that has not ended: what it does not say. */
export function CfrNote({ e }: { e: EventIdx }) {
  const { route } = useApp();
  if (e.status === 'declared_over' || ![e.what?.quote, e.cases?.quote, e.deaths?.quote].some((q) => /case[- ]fatality|\bCFR\b/i.test(q ?? ''))) return null;
  const n = openOutcomes(e);
  return <p class="small notice" role="note" data-testid="cfr-note">{n === null ? t('cfr.noteNoN') : t('cfr.note', { n: num(n) })} <a href={href(route, 'glossary') + '#crude-cfr'}>{t('cfr.what')}</a></p>;
}

/** What happened, in the source's own words: one unchanged sentence with its source and date. When no sentence of the
 *  notice qualifies, the figure the notice states is quoted; failing that, the reader is told there is none. */
export function EventWhat({ e }: { e: EventIdx }) {
  const { core } = useApp();
  const link = (url: string, source: string | undefined, day: string) => <a class="ext" href={url} target="_blank" rel="noopener noreferrer">{t('event.what', { source: core.sources[source ?? '']?.short_name ?? '', date: date(day, 'long') })}</a>;
  if (e.what) return <span data-testid="event-what">{link(e.what.url, e.what.source_id, e.what.published)} <q class="quote" lang="en">{e.what.quote}</q></span>;
  if (e.cases?.quote) return <span data-testid="event-what">{t('event.stated', { date: date(e.cases.as_of, 'long') })} <q class="quote" lang="en">{e.cases.quote}</q>.</span>;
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
        {t(e.countries.length || ongoingIn(e).length ? 'event.sum.intro' : 'event.sum.introWide', { n: e.n_reports, source: src, disease: diseaseName(core, e.disease), places: eventPlaces(core, e), first: date(e.first_report, 'long'), last: date(e.last_report, 'long') })}{' '}
        {e.cases?.quote && e.cases.quote !== e.what?.quote && <>{t('event.sum.cases', { date: date(e.cases.as_of, 'long') })} <q class="quote" lang="en">{e.cases.quote}</q> </>}
        {e.deaths?.quote && e.deaths.quote !== e.cases?.quote && e.deaths.quote !== e.what?.quote && <>{t('event.sum.deaths')} <q class="quote" lang="en">{e.deaths.quote}</q> </>}
        {!e.cases && !e.deaths && <>{t('event.sum.noCounts')} </>}
        {t('status.' + e.status + '.explain')}
      </p>
      <Withheld e={e} />
      <CfrNote e={e} />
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
        {e.cases && <div><dt>{t('outbreak.cases')}</dt><dd><b>{countText(e.cases)}</b> {t('def.' + e.cases.case_definition)} <span class="muted"><CountBasis c={e.cases} e={e} /></span></dd></div>}
        {e.deaths && <div><dt>{t('outbreak.deaths')}</dt><dd><b>{countText(e.deaths)}</b> <span class="muted"><CountBasis c={e.deaths} e={e} /></span></dd></div>}
        {showScore && <div><dt>{t('rank.score')}</dt><dd>{e.rank.score.toFixed(3)}</dd></div>}
      </dl>
      {!e.cases && !e.deaths && Object.keys(e.counts_withheld ?? {}).length > 0 && <p class="small muted cap">{t('event.withheld.short')}</p>}
      <div style={{ marginTop: '4px' }} class="chipline"><SourceChip prov={eventProv(core, e, route.snapshot)} compact /> <EventCite e={e} inline /></div>
    </li>
  );
}

/** Events shown elsewhere on the page that no map can show, with their names, so a gap on the map is not read as "nothing there". */
export function Unplaced({ events }: { events: EventIdx[] }) {
  const { core, route } = useApp();
  const list = events.filter((e) => !e.locations.some((l) => l.lon !== null));
  if (!list.length) return null;
  return (
    <details class="more" data-testid="unplaced"><summary>{t('map.unplaced', { n: list.length })}</summary>
      <p class="small muted">{t('map.unplacedAnd')}</p>
      <ul class="list small">{list.map((e) => <li key={e.event_id}><a href={href(route, 'outbreak/' + e.event_id)}>{diseaseName(core, e.disease)}</a>, {eventPlaces(core, e)} · {date(e.last_report)}</li>)}</ul>
    </details>
  );
}
