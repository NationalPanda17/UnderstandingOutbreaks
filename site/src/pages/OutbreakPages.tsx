/** Outbreak list (all event sources, transparent ranking) and auto-generated outbreak detail pages. */
import { useEffect, useMemo, useState } from 'preact/hooks';
import { absoluteUrl, href, navigate, setParams } from '../lib/app';
import { getJSON, getOptional, type EventIdx } from '../lib/data';
import { citeText, copyText, exportBundle } from '../lib/exporters';
import { date, num, periodLabel, snapLabel, t } from '../lib/i18n';
import { placeName } from '../lib/series';
import { CHART, FONT } from '../lib/theme';
import { ContextLinks } from '../components/ContextLinks';
import { EventCite, EventRow, EventSummary, StatusBadge, eventPlaces, eventProv, eventStatement } from '../components/Events';
import { FeedLink } from '../components/FeedLink';
import { ErrorBox, Ext, HowToRead, Loading, diseaseName, useAsync } from '../components/Layout';
import { LazyMap } from '../components/LazyMap';
import { SourceChip, useApp } from '../components/SourceChip';
import { GLOSSARY } from './InfoPages';
import { NotFound } from './Policies';
import { WatchButton } from './Watchlists';

export function Outbreaks() {
  const { core, route } = useApp();
  const analyst = route.mode === 'analyst';
  const idx = useAsync(() => getJSON<{ events: EventIdx[]; methods: any }>('events/index.json'), []);
  const fd = route.params.get('d') ?? ''; const fc = route.params.get('c') ?? ''; const fs = route.params.get('status') ?? ''; const fsrc = route.params.get('src') ?? '';
  const sort = route.params.get('sort') ?? 'rank';
  const only = route.params.get('all') !== '1';
  const events = useMemo(() => {
    let e = idx.data?.events ?? [];
    if (fd) e = e.filter((x) => x.disease === fd);
    if (fc) e = e.filter((x) => x.countries.includes(fc));
    if (fs) e = e.filter((x) => x.status === fs);
    if (fsrc) e = e.filter((x) => x.source_ids.includes(fsrc));
    if (only && !fs) e = e.filter((x) => x.rank.active);
    return e.slice().sort((a, b) => (sort === 'recent' ? (a.last_report < b.last_report ? 1 : -1) : b.rank.score - a.rank.score));
  }, [idx.data, fd, fc, fs, fsrc, sort, only]);
  if (idx.error) return <ErrorBox error={idx.error} />;
  const all = idx.data?.events ?? [];
  const diseases = Array.from(new Set(all.map((e) => e.disease))).sort();
  const countries = Array.from(new Set(all.flatMap((e) => e.countries))).sort((a, b) => placeName(core, a).localeCompare(placeName(core, b)));
  const prov = { title: t('outbreaks.title'), origin: 'site-derived' as const, sourceIds: Array.from(new Set(events.flatMap((e) => e.source_ids))), asOf: all.map((e) => e.last_report).sort().pop() ?? null, snapshotId: route.snapshot ?? core.manifest.snapshot_id, method: { name: 'active_rank', version: idx.data?.methods?.ranking?.version ?? '2', params: idx.data?.methods?.ranking?.weights } };
  return (
    <>
      <h1>{t('outbreaks.title')}</h1>
      <p class="small"><a href={href(route, 'spread')}>{t('spread.title')}</a>: {t('spread.isReportingShort')}</p>
      <p class="lead">{t('outbreaks.lead')}</p>
      <FeedLink kind="all" />
      <div class="tools" role="group" aria-label={t('overview.filters')}>
        <label>{t('filter.disease')} <select value={fd} onChange={(e) => setParams({ d: (e.target as HTMLSelectElement).value || null })}><option value="">{t('filter.any')}</option>{diseases.map((d) => <option key={d} value={d}>{diseaseName(core, d)}</option>)}</select></label>
        <label>{t('filter.place')} <select value={fc} onChange={(e) => setParams({ c: (e.target as HTMLSelectElement).value || null })}><option value="">{t('filter.any')}</option>{countries.map((c) => <option key={c} value={c}>{placeName(core, c)}</option>)}</select></label>
        <label>{t('filter.sort')} <select value={sort} onChange={(e) => setParams({ sort: (e.target as HTMLSelectElement).value })}><option value="rank">{t('sort.rank')}</option><option value="recent">{t('sort.recent')}</option></select></label>
        <label><input type="checkbox" checked={!only} onChange={(e) => setParams({ all: (e.target as HTMLInputElement).checked ? '1' : null })} /> {t('outbreaks.includeOld')}</label>
        {analyst && <>
          <label>{t('filter.status')} <select value={fs} onChange={(e) => setParams({ status: (e.target as HTMLSelectElement).value || null })}><option value="">{t('filter.any')}</option>{['reported', 'ongoing', 'declared_over', 'no_recent_update'].map((s) => <option key={s} value={s}>{t('status.' + s)}</option>)}</select></label>
          <label>{t('filter.source')} <select value={fsrc} onChange={(e) => setParams({ src: (e.target as HTMLSelectElement).value || null })}><option value="">{t('filter.any')}</option>{Array.from(new Set(all.flatMap((e) => e.source_ids))).map((s) => <option key={s} value={s}>{core.sources[s]?.short_name}</option>)}</select></label>
        </>}
      </div>
      <section class="card">
        <header><h2>{t('outbreaks.count', { n: events.length })}</h2><SourceChip prov={prov} /></header>
        <p class="sub">{t('outbreaks.rankNote')} <a href={href(route, 'methodology')}>{t('nav.methodology')}</a></p>
        {analyst && idx.data && <p class="small muted">{t('rank.formula')} <code>{JSON.stringify(idx.data.methods.ranking.weights)}</code></p>}
        {idx.loading && <Loading />}
        <EventTimeline events={events.slice(0, 30)} total={events.length} />
        <ul class="list">{events.slice(0, 150).map((e) => <EventRow key={e.event_id} e={e} showScore={analyst} />)}</ul>
        {analyst && (
          <div class="btnrow"><button type="button" class="btn small" onClick={() => exportBundle(core, prov, events.flatMap((e) => (e.locations.length ? e.locations : [{ iso3: '', precision: '', lon: null, lat: null, name: '' }]).map((l) => ({ event_id: e.event_id, disease: e.disease, countries: e.countries.join(';'), first_report: e.first_report, last_report: e.last_report, status: e.status, status_basis: e.status_basis, cases: e.cases?.value ?? null, cases_definition: e.cases?.case_definition ?? '', deaths: e.deaths?.value ?? null, n_reports: e.n_reports, location_name: l.name, location_precision: l.precision, lon: l.lon, lat: l.lat, location_method: 'gazetteer_match v1', rank_score: e.rank.score, source_id: e.source_ids.join(';'), source_url: e.latest_url, origin_type: 'site-derived', snapshot_id: prov.snapshotId }))), 'csv', 'outbreak-events')}>{t('action.downloadCsv')}</button></div>
        )}
      </section>
    </>
  );
}

/** A strip of the listed events on one time axis: each bar runs from an event's first official notice to its
 *  latest one. It shows when notices were published, nothing about how large or how serious an event is. */
function EventTimeline({ events, total }: { events: EventIdx[]; total: number }) {
  const { core, route } = useApp();
  if (events.length < 2) return null;
  const DAY = 86400000;
  const end = Date.now();
  const earliest = Math.min(...events.map((e) => Date.parse(e.first_report)));
  const start = Math.max(earliest, end - 730 * DAY);  // at most two years, so recent events are not squeezed
  const pos = (ms: number) => Math.min(100, Math.max(0, ((ms - start) / (end - start)) * 100));
  const ticks: { at: number; label: string }[] = [];
  const d0 = new Date(start); const cur = new Date(Date.UTC(d0.getUTCFullYear(), d0.getUTCMonth() + 1, 1));
  const step = (end - start) / DAY > 400 ? 6 : (end - start) / DAY > 150 ? 3 : 1;
  while (cur.getTime() < end) { if (cur.getUTCMonth() % step === 0) ticks.push({ at: pos(cur.getTime()), label: periodLabel(cur.toISOString().slice(0, 10), 'M') }); cur.setUTCMonth(cur.getUTCMonth() + 1); }
  return (
    <details class="more evtl" open data-testid="event-timeline">
      <summary>{t('evtl.title', { n: events.length })}</summary>
      <p class="small muted">{t('evtl.means')}{total > events.length ? ' ' + t('evtl.first', { n: events.length, total }) : ''}</p>
      <div class="evtl-axis" aria-hidden="true">{ticks.map((k) => <span key={k.label + k.at} style={{ insetInlineStart: k.at + '%' }}>{k.label}</span>)}</div>
      <ol class="evtl-rows">
        {events.map((e) => {
          const a = pos(Date.parse(e.first_report)); const b = pos(Date.parse(e.last_report));
          const clipped = Date.parse(e.first_report) < start;
          const label = `${diseaseName(core, e.disease)} — ${eventPlaces(core, e)}`;
          return (
            <li key={e.event_id}>
              <a href={href(route, 'outbreak/' + e.event_id)} aria-label={t('evtl.row', { label, first: date(e.first_report, 'long'), last: date(e.last_report, 'long'), n: e.n_reports })}>
                <span class="evtl-name">{label}</span>
                <span class="evtl-track" aria-hidden="true">
                  <span class={'evtl-bar' + (clipped ? ' clipped' : '')} style={{ insetInlineStart: a + '%', width: Math.max(0.8, b - a) + '%' }} />
                  <span class="evtl-dot" style={{ insetInlineStart: b + '%' }} />
                </span>
              </a>
            </li>
          );
        })}
      </ol>
    </details>
  );
}

/** One dot per official notice on a time axis. Height is the case count the notice states (read automatically);
 *  a hollow dot on the baseline means no count was read. An out-of-line dot usually exposes a misread figure. */
function NoticeDots({ reports, sources }: { reports: any[]; sources: Record<string, { short_name: string }> }) {
  const [tip, setTip] = useState<number | null>(null);
  if (reports.length < 2) return null;
  const W = 720, H = 190, L = 46, R = 14, T = 16, B = 34;
  const t0 = Date.parse(reports[0].published), t1 = Date.parse(reports[reports.length - 1].published);
  const span = Math.max(1, t1 - t0);
  const vals = reports.map((r) => (r.counts?.cases?.value as number | undefined) ?? null);
  const max = Math.max(1, ...vals.filter((v): v is number => v !== null));
  const x = (r: any) => L + ((Date.parse(r.published) - t0) / span) * (W - L - R);
  const y = (v: number | null) => (v === null ? H - B : H - B - (v / max) * (H - B - T));
  const cur = tip !== null ? reports[tip] : null;
  return (
    <div class="noticedots" data-testid="notice-dots">
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" role="group" aria-label={t('timeline.aria')} font-family={FONT}>
        <line x1={L} y1={H - B} x2={W - R} y2={H - B} stroke={CHART.rule} />
        <line x1={L} y1={T} x2={L} y2={H - B} stroke={CHART.grid} />
        <text x={L - 6} y={T + 4} text-anchor="end" font-size={CHART.text} fill={CHART.axis}>{num(max)}</text>
        <text x={L - 6} y={H - B + 4} text-anchor="end" font-size={CHART.text} fill={CHART.axis}>0</text>
        <text x={L} y={H - 8} font-size={CHART.text} fill={CHART.axis}>{date(reports[0].published)}</text>
        <text x={W - R} y={H - 8} text-anchor="end" font-size={CHART.text} fill={CHART.axis}>{date(reports[reports.length - 1].published)}</text>
        {reports.map((r, i) => (
          <g key={r.report_id} tabIndex={0} role="img" aria-label={`${date(r.published, 'long')}: ${r.title}. ${vals[i] !== null ? t('timeline.stated', { n: num(vals[i]) }) + ' “' + r.counts.cases.quote + '”' : t('timeline.noCount')}`}
            onFocus={() => setTip(i)} onBlur={() => setTip(null)} onMouseEnter={() => setTip(i)} onMouseLeave={() => setTip(null)} style={{ outline: 'none' }}>
            <circle cx={x(r)} cy={y(vals[i])} r={tip === i ? 7 : 5} fill={vals[i] === null ? CHART.paper : CHART.accent} stroke={tip === i ? CHART.ink : CHART.accent} stroke-width={tip === i ? 2.5 : 1.5} />
          </g>
        ))}
      </svg>
      <p class="small" aria-live="polite" style={{ minHeight: '3.2em' }}>
        {cur ? <><b>{date(cur.published, 'long')}</b> · {sources[cur.source_id]?.short_name} · {cur.title}. {cur.counts?.cases ? <>{t('timeline.stated', { n: num(cur.counts.cases.value) })} <q class="quote">{cur.counts.cases.quote}</q></> : t('timeline.noCount')}</> : <span class="muted">{t('timeline.hint')}</span>}
      </p>
      <HowToRead><p>{t('timeline.means')}</p></HowToRead>
    </div>
  );
}

/** How a reading was obtained: by the program (the default), or checked, corrected or added by a person. */
function ReadingBadge({ c }: { c: any }) {
  const r = c?.review;
  if (!r) return <span class="badge auto" title={t('event.autoExplain')}>{t('event.autoCheck')}</span>;
  return <span class="badge ts" title={r.note || undefined}>{t('review.' + r.action, { date: r.date ? date(r.date) : '' })}{r.action === 'corrected' && <> ({t('review.was', { n: num(r.previous_value) })})</>}</span>;
}

/** Figures a notice states as a total for one country, each with the sentence it was read from. Only present when
 *  a notice about several countries has such a sentence; figures in tables stay on the notice. */
function CountryFigures({ e }: { e: any }) {
  const { core } = useApp();
  const rows = Object.entries((e.country_counts ?? {}) as Record<string, any>);
  if (!rows.length) return null;
  return (
    <div data-testid="country-figures">
      <h3>{t('ccounts.title')}</h3>
      <div class="tablewrap" tabIndex={0}><table class="data">
        <thead><tr><th scope="col">{t('table.place')}</th><th scope="col" class="n">{t('outbreak.cases')}</th><th scope="col" class="n">{t('outbreak.deaths')}</th><th scope="col">{t('ccounts.sentence')}</th></tr></thead>
        <tbody>{rows.map(([iso3, c]) => { const any = c.cases ?? c.deaths; return (
          <tr key={iso3}>
            <th scope="row">{placeName(core, iso3)}</th>
            <td class="n">{c.cases ? num(c.cases.value) : '–'}</td>
            <td class="n">{c.deaths ? num(c.deaths.value) : '–'}</td>
            <td class="small"><q class="quote">{any.quote}</q> <span class="muted">{t('chip.asOf', { date: date(any.as_of) })}</span> <ReadingBadge c={any} /> <Ext url={any.url}>{t('event.originalNotice')}</Ext></td>
          </tr>
        ); })}</tbody>
      </table></div>
      <p class="small muted">{t('ccounts.note')}</p>
    </div>
  );
}

/** A one-page, printable summary of an event for someone writing about it: the key facts, what each notice said and
 *  when, the sources' own words for every figure, the sources and how to cite. Nothing here is new information; it
 *  gathers what the outbreak page shows into a form that can be printed or saved. */
export function StoryKit({ id }: { id: string }) {
  const { core, route } = useApp();
  const [copied, setCopied] = useState(false);
  const ev = useAsync(() => getOptional<any>(`events/${id}.json`), [id]);
  if (ev.loading) return <Loading />;
  if (!ev.data) return <NotFound />;
  const e = ev.data;
  const brief: EventIdx = { ...(e as any), n_reports: e.reports.length, latest_url: e.reports[e.reports.length - 1].url, latest_title: e.reports[e.reports.length - 1].title };
  const prov = { ...eventProv(core, brief, route.snapshot), sourceIds: e.source_ids as string[] };
  const title = `${diseaseName(core, e.disease)} — ${eventPlaces(core, brief)}`;
  const page = absoluteUrl(href(route, 'outbreak/' + id));
  const cite = citeText(core, prov, title, undefined, eventStatement(core, brief), href(route, 'outbreak/' + id));
  const reports = (e.reports as any[]).slice().reverse();
  const cc = Object.entries((e.country_counts ?? {}) as Record<string, any>);
  return (
    <article class="prose kit" data-testid="story-kit">
      <p class="kicker">{t('kit.kicker')}</p>
      <h1>{title}</h1>
      <p class="lead">{t('kit.lead', { n: e.reports.length, first: date(e.first_report, 'long'), last: date(e.last_report, 'long') })}</p>
      <p class="chipline"><SourceChip prov={prov} />
        <button type="button" class="btn small" onClick={() => window.print()}>{t('briefing.print')}</button>
        <a class="btn small" href={href(route, 'outbreak/' + id)}>{t('kit.back')}</a>
      </p>

      <h2>{t('kit.facts')}</h2>
      <dl class="kitfacts">
        <dt>{t('filter.disease')}</dt><dd>{diseaseName(core, e.disease)}{e.name_in_source && e.name_in_source !== diseaseName(core, e.disease) && <> <span class="muted">({t('kit.sourceCalls', { name: e.name_in_source })})</span></>}</dd>
        <dt>{t('kit.where')}</dt><dd>{e.countries.length ? (e.countries as string[]).map((c) => placeName(core, c)).join(', ') : t('event.scope.none')}</dd>
        <dt>{t('kit.firstNotice')}</dt><dd>{date(e.first_report, 'long')}</dd>
        <dt>{t('outbreak.lastReport')}</dt><dd>{date(e.last_report, 'long')} ({t('outbreak.daysAgo', { n: e.days_since_last_report })})</dd>
        <dt>{t('outbreak.status')}</dt><dd>{t('status.' + e.status)}. {t('status.' + e.status + '.explain')}{e.status_quote && <> <q class="quote">{e.status_quote}</q></>}</dd>
        <dt>{t('outbreak.cases')}</dt><dd>{e.cases ? <><b>{num(e.cases.value)}</b> ({t('def.' + e.cases.case_definition)}), {t('chip.asOf', { date: date(e.cases.as_of, 'long') })}. {t('briefing.states')} <q class="quote">{e.cases.quote}</q> <ReadingBadge c={e.cases} /></> : t('outbreak.notStated')}</dd>
        <dt>{t('outbreak.deaths')}</dt><dd>{e.deaths ? <><b>{num(e.deaths.value)}</b>, {t('chip.asOf', { date: date(e.deaths.as_of, 'long') })}. {t('briefing.states')} <q class="quote">{e.deaths.quote}</q> <ReadingBadge c={e.deaths} /></> : t('outbreak.notStated')}</dd>
        {cc.map(([iso3, c]) => <div key={iso3} style={{ display: 'contents' }}><dt>{placeName(core, iso3)}</dt><dd>{[c.cases && `${num(c.cases.value)} ${t('outbreak.cases').toLocaleLowerCase()}`, c.deaths && `${num(c.deaths.value)} ${t('outbreak.deaths').toLocaleLowerCase()}`].filter(Boolean).join(', ')}. <q class="quote">{(c.cases ?? c.deaths).quote}</q> <ReadingBadge c={c.cases ?? c.deaths} /></dd></div>)}
      </dl>
      <p class="notice" role="note">{t('kit.check')}</p>

      <h2>{t('kit.timeline', { n: reports.length })}</h2>
      <ol class="kitline">
        {reports.map((r) => (
          <li key={r.report_id}>
            <b>{date(r.published, 'long')}</b> · {core.sources[r.source_id]?.short_name}: <Ext url={r.url}>{r.title}</Ext>
            {(r.counts?.cases || r.counts?.deaths) && <div class="small">{t('outbreak.stated')} {r.counts.cases && <q class="quote">{r.counts.cases.quote}</q>} {r.counts.deaths && <q class="quote">{r.counts.deaths.quote}</q>}</div>}
            {(r.route_quotes?.length > 0 || r.onset_quotes?.length > 0) && <div class="small">{[...(r.route_quotes ?? []), ...(r.onset_quotes ?? [])].slice(0, 2).map((q: string) => <q class="quote" key={q}>{q}</q>)}</div>}
          </li>
        ))}
      </ol>

      <h2>{t('kit.sources')}</h2>
      <ul>{(e.source_ids as string[]).map((s) => { const src = core.sources[s]; return src ? <li key={s}><b>{src.name}</b> ({src.publisher}). <Ext url={src.landing_url}>{src.landing_url}</Ext> · {t('trace.license')}: {src.license}</li> : null; })}</ul>

      <h2>{t('kit.cite')}</h2>
      <pre class="citebox" data-testid="kit-cite" tabIndex={0} aria-label={t('citep.textLabel')}>{cite}</pre>
      <p class="btnrow"><button type="button" class="btn small" onClick={async () => { if (await copyText(cite)) { setCopied(true); setTimeout(() => setCopied(false), 1800); } }}>{copied ? t('action.copied') : t('citep.copyText')}</button></p>

      <h2>{t('kit.limits')}</h2>
      <ul>{[1, 2, 3, 4].map((k) => <li key={k}>{t('kit.limit' + k)}</li>)}</ul>
      <p class="small muted">{t('kit.page')} {page}</p>
    </article>
  );
}

/** An address that once showed an outbreak page and no longer does. It says so and points to the corrections log,
 *  instead of answering "page not found" as if the page had never existed. Any other address gets the usual page. */
function Withdrawn({ id }: { id: string }) {
  const { route } = useApp();
  const w = useAsync(() => getOptional<{ events: Record<string, { last_snapshot: string }> }>('events/withdrawn.json'), []);
  if (w.loading) return <Loading />;
  const hit = w.data?.events?.[id];
  if (!hit) return <NotFound />;
  return (
    <div class="prose" data-testid="withdrawn">
      <h1>{t('withdrawn.title')}</h1>
      <p class="lead">{t('withdrawn.lead', { date: snapLabel(hit.last_snapshot) })}</p>
      <p>{t('withdrawn.why')}</p>
      <p><a href={href(route, 'changelog')}>{t('withdrawn.log')}</a> · <a href={href(route, 'outbreaks')}>{t('withdrawn.all')}</a></p>
    </div>
  );
}

export function Outbreak({ id }: { id: string }) {
  const { core, route } = useApp();
  const analyst = route.mode === 'analyst';
  const ev = useAsync(() => getOptional<any>(`events/${id}.json`), [id]);
  const idx = useAsync(() => getJSON<{ events: EventIdx[] }>('events/index.json'), []);
  // An id retired by a merge (two events found to be one outbreak) forwards to the event that replaced it.
  const replacement = !ev.loading && !ev.data ? idx.data?.events.find((x) => x.supersedes?.includes(id))?.event_id : undefined;
  useEffect(() => { if (replacement) navigate(href(route, 'outbreak/' + replacement)); }, [replacement]);
  if (ev.loading || (!ev.data && (idx.loading || replacement))) return <Loading />;
  if (!ev.data) return <Withdrawn id={id} />;
  const e = ev.data;
  const brief = idx.data?.events.find((x) => x.event_id === id) ?? (e as EventIdx & { n_reports: number });
  const briefE: EventIdx = { ...(brief as any), n_reports: e.reports.length, latest_url: e.reports[e.reports.length - 1].url, latest_title: e.reports[e.reports.length - 1].title };
  const prov = eventProv(core, briefE, route.snapshot);
  const names: Record<string, string> = {}; for (const s of Object.values(core.sources)) names['src:' + s.id] = s.short_name;
  const points = (e.locations as any[]).filter((l) => l.lon !== null).map((l, i) => ({ id: String(i), lon: l.lon, lat: l.lat, label: l.name, precision: l.precision, sources: l.source_ids ?? ['geonames'], radius: l.precision === 'country' ? 11 : l.precision === 'admin1' ? 8 : 6, color: l.precision === 'country' ? '#b89c4a' : l.precision === 'admin1' ? '#7a5c00' : '#3b2e00', sub: l.note }));
  const title = `${diseaseName(core, e.disease)} — ${eventPlaces(core, briefE)}`;
  return (
    <>
      <div class="row"><h1>{title}</h1><WatchButton item={{ kind: 'event', event: id }} /></div>
      <p><StatusBadge e={briefE} /> <span class="badge ev">{t('badge.event')}</span> <SourceChip prov={prov} /></p>
      <div class="grid side">
        <div class="grid">
          <section class="card">
            <h2>{t('outbreak.summary')}</h2>
            <EventSummary e={briefE} core={core} />
            <div class="readouts">
              <div>{t('outbreak.status')}<b>{t('status.' + e.status)}</b><span class="small">{t('statusbasis.' + e.status_basis)}</span></div>
              <div>{t('outbreak.cases')}<b>{e.cases ? num(e.cases.value) : '–'}</b><span class="small">{e.cases ? <>{GLOSSARY.includes(e.cases.case_definition) ? <a href={href(route, 'glossary') + '#' + e.cases.case_definition} title={t('glossary.what')}>{t('def.' + e.cases.case_definition)}</a> : t('def.' + e.cases.case_definition)} · {t('chip.asOf', { date: date(e.cases.as_of) })} · {e.cases.review ? t('review.' + e.cases.review.action, { date: e.cases.review.date ? date(e.cases.review.date) : '' }) : <a href={href(route, 'glossary') + '#automated-reading'} title={t('glossary.what')}>{t('event.auto')}</a>}</> : t('outbreak.notStated')}</span></div>
              <div>{t('outbreak.deaths')}<b>{e.deaths ? num(e.deaths.value) : '–'}</b><span class="small">{e.deaths ? t('chip.asOf', { date: date(e.deaths.as_of) }) : t('outbreak.notStated')}</span></div>
              <div>{t('outbreak.lastReport')}<b>{date(e.last_report)}</b><span class="small">{t('outbreak.daysAgo', { n: e.days_since_last_report })}</span></div>
            </div>
            {e.status !== 'declared_over' && Object.keys(e.countries_over ?? {}).length > 0 && <div data-testid="over-in">{Object.entries(e.countries_over as Record<string, any>).map(([c, v]) => <p class="small" key={c}>{t('outbreak.overIn', { place: placeName(core, c) })} <q class="quote">{v.quote}</q> <Ext url={v.url}>{t('event.originalNotice')}</Ext></p>)}</div>}
            {e.status_quote && <p class="small">{t('outbreak.statusQuote')} <q class="quote">{e.status_quote}</q></p>}
            <CountryFigures e={e} />
            <HowToRead><p>{t('outbreak.countsNote')}</p></HowToRead>
            <div class="btnrow"><EventCite e={{ ...briefE, cases: e.cases, deaths: e.deaths, counts_suppressed: e.counts_suppressed }} /></div>
          </section>
          <section class="card">
            <h2>{t('outbreak.timeline')}</h2>
            <NoticeDots reports={e.reports as any[]} sources={core.sources} />
            <ol class="list">
              {(e.reports as any[]).slice().reverse().map((r) => (
                <li key={r.report_id}>
                  <div class="row"><b>{date(r.published, 'long')}</b><span class="badge">{core.sources[r.source_id]?.short_name}</span></div>
                  <div><Ext url={r.url}>{r.title}</Ext> <span class="small muted">({t('outbreak.sourceTitle')})</span></div>
                  {(r.counts?.cases || r.counts?.deaths) && <div class="small muted">{t('outbreak.stated')} {r.counts.cases && <q class="quote">{r.counts.cases.quote}</q>} {r.counts.deaths && <q class="quote">{r.counts.deaths.quote}</q>}</div>}
                  {analyst && <div class="small muted"><code>{r.report_id}</code> · <code>{r.raw_record_ref}</code> · {t('outbreak.modified')} {r.last_modified}</div>}
                </li>
              ))}
            </ol>
          </section>
          {(e.history?.length > 1 || analyst) && (
            <section class="card">
              <h2>{t('outbreak.revisions')}</h2>
              <p class="sub">{t('pin.vintage')}</p>
              <div class="tablewrap" tabIndex={0}><table class="data"><thead><tr><th>{t('trace.snapshot')}</th><th>{t('outbreak.status')}</th><th class="n">{t('outbreak.cases')}</th><th class="n">{t('outbreak.deaths')}</th><th class="n">{t('outbreak.reports')}</th></tr></thead>
                <tbody>{(e.history as any[]).slice().reverse().map((h) => <tr key={h.snapshot_id}><th scope="row" title={h.snapshot_id}>{snapLabel(h.snapshot_id)}</th><td>{t('status.' + h.status)}</td><td class="n">{num(h.cases)}</td><td class="n">{num(h.deaths)}</td><td class="n">{h.n_reports}</td></tr>)}</tbody></table></div>
            </section>
          )}
        </div>
        <div class="grid">
          <section class="card">
            <h2>{t('outbreak.locations')}</h2>
            {points.length ? <LazyMap points={points} pointMode="markers" names={names} ariaLabel={t('map.aria', { title })} view={{ lng: points[0].lon, lat: points[0].lat, z: 2.4 }} /> : <p class="muted">{t('outbreak.noLocation')}</p>}
            <HowToRead><p>{t('outbreak.precisionNote')}</p></HowToRead>
            <p class="btnrow"><a class="btn small" href={href(route, 'spread/' + id)} data-testid="open-spread">{t('spread.open')}</a><a class="btn small" href={href(route, 'outbreak/' + id + '/kit')} data-testid="open-kit">{t('kit.open')}</a></p>
            <div class="tablewrap" tabIndex={0}><table class="data"><thead><tr><th>{t('table.place')}</th><th>{t('map.precision')}</th>{analyst && <th>{t('trace.method')}</th>}</tr></thead>
              <tbody>{(e.locations as any[]).map((l, i) => <tr key={i}><th scope="row">{l.name}{l.precision !== 'country' && <span class="muted">, {placeName(core, l.iso3)}</span>}</th><td>{t('precision.' + l.precision)}</td>{analyst && <td class="small"><code>{l.method} v{l.method_version}</code> {l.gazetteer_ref}</td>}</tr>)}</tbody></table></div>
          </section>
          {e.linked_series?.length > 0 && (
            <section class="card"><h2>{t('outbreak.linked')}</h2>
              <ul class="list small">{(e.linked_series as any[]).map((l) => <li key={l.iso3}><a href={href(route, 'place/' + l.iso3, { d: l.disease })}>{diseaseName(core, l.disease)} · {placeName(core, l.iso3)}</a></li>)}</ul></section>
          )}
          {analyst && <section class="card"><h2>{t('rank.title')}</h2><p class="small">{t('rank.formula')}</p><dl class="small" style={{ display: 'grid', gridTemplateColumns: 'auto 1fr', gap: '2px 12px' }}>{Object.entries(e.rank.components).map(([k, v]) => <><dt>{t('rank.' + k)}</dt><dd>{(v as number).toFixed(3)}</dd></>)}<dt><b>{t('rank.score')}</b></dt><dd><b>{e.rank.score.toFixed(3)}</b></dd></dl><p class="small muted">{e.quality_flags.map((q: string) => t('qf.' + q)).join(' · ')}</p></section>}
          <section class="card"><h2>{t('feed.title')}</h2>
            <FeedLink kind="disease" id={e.disease} name={diseaseName(core, e.disease)} />
            {(e.countries as string[]).slice(0, 4).map((c) => <FeedLink key={c} kind="place" id={c} name={placeName(core, c)} />)}
          </section>
          <ContextLinks disease={e.disease} iso3={e.countries[0]} />
        </div>
      </div>
    </>
  );
}
