import { reportRows } from '../lib/figure';
import { mappedPlaces } from '../lib/spatial';
import { CiteButton } from '../components/Cite';
import { useStatusDay } from '../lib/statusDay';
import { bound, countText, eventMeasures, statusKey, statusSentence } from '../lib/counts';
/** Outbreak list (all event sources, transparent ranking) and auto-generated outbreak detail pages. */
import { useEffect, useMemo, useState } from 'preact/hooks';
import { absoluteUrl, href, navigate, reportUrl, setParams } from '../lib/app';
import { WHO_REGIONS, getEvent, getJSON, getOptional, type EventIdx } from '../lib/data';
import { eventAt, whyNoCount } from '../lib/eventAt';
import { citeText, copyText, exportBundle } from '../lib/exporters';
import { date, num, periodLabel, snapLabel, t } from '../lib/i18n';
import { placeName } from '../lib/series';
import { CHART, FONT } from '../lib/theme';
import { ContextLinks } from '../components/ContextLinks';
import { LinkedReports } from '../components/LinkedReports';
import { CountBasis, EventCite, EventRow, EventSummary, StatusBadge, CfrNote, Withheld, eventPlaces, ongoingIn, eventProv, eventStatement } from '../components/Events';
import { FeedLink, FeedSection } from '../components/FeedLink';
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
    if (fc) e = e.filter((x) => /^[A-Z]{3}$/.test(fc) ? x.countries.includes(fc)
      : (x.geographic_scope ?? (x.countries.length ? '' : 'unknown')) === fc);
    if (fs) e = e.filter((x) => x.status === fs);
    if (fsrc) e = e.filter((x) => x.source_ids.includes(fsrc));
    if (only && !fs) e = e.filter((x) => x.rank.active);
    return e.slice().sort((a, b) => (sort === 'recent' ? (a.last_report < b.last_report ? 1 : -1) : b.rank.score - a.rank.score));
  }, [idx.data, fd, fc, fs, fsrc, sort, only]);
  if (idx.error) return <ErrorBox error={idx.error} />;
  const all = idx.data?.events ?? [];
  const diseases = Array.from(new Set(all.map((e) => e.disease))).sort();
  const countries = Array.from(new Set(all.flatMap((e) => e.countries))).sort((a, b) => placeName(core, a).localeCompare(placeName(core, b)));
  const prov = { title: t('outbreaks.title'), origin: 'site-derived' as const, sourceIds: Array.from(new Set(events.flatMap((e) => e.source_ids))), asOf: all.map((e) => e.last_report).sort().pop() ?? null, asOfKind: 'published' as const, snapshotId: route.snapshot ?? core.manifest.snapshot_id, method: { name: 'active_rank', version: idx.data?.methods?.ranking?.version ?? '2', params: idx.data?.methods?.ranking?.weights } };
  return (
    <>
      <h1>{t('outbreaks.title')}</h1>
      <p class="lead">{t('outbreaks.lead')}</p>
      <p><a href={href(route, 'spread')}>{t('spread.open')}</a></p>
      <FeedLink kind="all" />
      <div class="tools" role="group" aria-label={t('overview.filters')}>
        <label>{t('filter.disease')} <select value={fd} onChange={(e) => setParams({ d: (e.target as HTMLSelectElement).value || null })}><option value="">{t('filter.any')}</option>{diseases.map((d) => <option key={d} value={d}>{diseaseName(core, d)}</option>)}</select></label>
        <label>{t('filter.place')} <select value={fc} onChange={(e) => setParams({ c: (e.target as HTMLSelectElement).value || null })}><option value="">{t('filter.any')}</option><option value="unknown">{t('event.multiCountry')}</option><option value="global">{t('event.global')}</option><option value="multiple_countries">{t('event.multiple')}</option>{WHO_REGIONS.filter((r) => r === fc || idx.data?.events.some((x) => x.geographic_scope === r)).map((r) => <option key={r} value={r}>{t('event.' + r)}</option>)}{countries.map((c) => <option key={c} value={c}>{placeName(core, c)}</option>)}</select></label>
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
          <div class="btnrow"><button type="button" class="btn small" onClick={() => exportBundle(core, prov, events.map((e) => ({ event_id: e.event_id, disease: e.disease, countries: e.countries.join(';'), first_report: e.first_report, last_report: e.last_report, status: e.status, status_basis: e.status_basis, ...eventMeasures(e),  counts_status: e.cases || e.deaths ? 'checked by a person' : Object.keys(e.counts_withheld ?? {}).length ? 'not yet checked' : 'none read', n_reports: e.n_reports, places: e.locations.map((l) => l.name).join(';'), rank_score: e.rank.score, source_id: e.source_ids.join(';'), source_url: e.latest_url, origin_type: 'site-derived', snapshot_id: prov.snapshotId })), 'csv', 'outbreak-events')}>{t('action.downloadCsv')}</button></div>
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
          const label = `${diseaseName(core, e.disease)}, ${eventPlaces(core, e)}`;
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

/** The mark of a case definition: the shape carries the meaning, so that it does not depend on colour. */
function DefMark({ def, x, y, r, fill, stroke, sw }: { def: string | null; x: number; y: number; r: number; fill: string; stroke: string; sw: number }) {
  const p = { fill, stroke, 'stroke-width': sw };
  if (def === 'suspected') return <path d={`M${x},${y - r * 1.2}L${x + r * 1.15},${y + r * 0.85}H${x - r * 1.15}Z`} {...p} />;
  if (def === 'probable') return <path d={`M${x},${y - r * 1.25}L${x + r * 1.25},${y}L${x},${y + r * 1.25}L${x - r * 1.25},${y}Z`} {...p} />;
  if (def === 'notified' || def === 'unknown') return <rect x={x - r * 0.9} y={y - r * 0.9} width={r * 1.8} height={r * 1.8} {...p} />;
  return <circle cx={x} cy={y} r={r} {...p} />;
}

/** One mark per official notice on a time axis. Height is the checked case count of the notice, the shape its case definition.
 *  Where the definition changes, a labelled line breaks the series: figures on its two sides count different things. */
export function NoticeDots({ reports, sources }: { reports: any[]; sources: Record<string, { short_name: string }> }) {
  const [tip, setTip] = useState<number | null>(null);
  if (reports.length < 2) return null;
  const W = 720, H = 200, L = 46, R = 14, T = 26, B = 34;
  const t0 = Date.parse(reports[0].published), t1 = Date.parse(reports[reports.length - 1].published);
  const span = Math.max(1, t1 - t0);
  const vals = reports.map(r => {
    const c = r.counts?.cases;
    return ['added', 'corrected', 'confirmed'].includes(c?.review?.action) && Number.isSafeInteger(c.value) ? c.value as number : null;
  });
  const defs = reports.map((r) => (r.counts?.cases ? (r.counts.cases.case_definition as string) ?? 'unknown' : null));
  const max = Math.max(1, ...vals.filter((v): v is number => v !== null));
  const x = (r: any) => L + ((Date.parse(r.published) - t0) / span) * (W - L - R);
  const y = (v: number | null) => (v === null ? H - B : H - B - (v / max) * (H - B - T));
  const cur = tip !== null ? reports[tip] : null;
  const breaks: { at: number; from: string; to: string }[] = [];
  let prev = -1;
  defs.forEach((d, i) => { if (d === null) return; if (prev >= 0 && defs[prev] !== d) breaks.push({ at: (x(reports[prev]) + x(reports[i])) / 2, from: defs[prev]!, to: d }); prev = i; });
  const used = Array.from(new Set(defs));
  return (
    <div class="noticedots" data-testid="notice-dots">
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" role="group" aria-label={t('timeline.aria')} font-family={FONT}>
        <line x1={L} y1={H - B} x2={W - R} y2={H - B} stroke={CHART.rule} />
        <line x1={L} y1={T} x2={L} y2={H - B} stroke={CHART.grid} />
        {prev >= 0 && <text x={L - 6} y={T + 4} text-anchor="end" font-size={CHART.text} fill={CHART.axis}>{num(max)}</text>}
        <text x={L - 6} y={H - B + 4} text-anchor="end" font-size={CHART.text} fill={CHART.axis}>0</text>
        <text x={L} y={H - 8} font-size={CHART.text} fill={CHART.axis}>{date(reports[0].published)}</text>
        <text x={W - R} y={H - 8} text-anchor="end" font-size={CHART.text} fill={CHART.axis}>{date(reports[reports.length - 1].published)}</text>
        {breaks.map((k) => <g key={k.at} data-testid="definition-break"><line x1={k.at} y1={T - 8} x2={k.at} y2={H - B} stroke={CHART.axis} stroke-dasharray="4 3" /><text x={k.at + (k.at > W / 2 ? -5 : 5)} y={T - 12} text-anchor={k.at > W / 2 ? 'end' : 'start'} font-size={CHART.text} fill={CHART.axis}>{t('timeline.break', { from: t('def.' + k.from), to: t('def.' + k.to) })}</text></g>)}
        {reports.map((r, i) => (
          <g key={r.report_id} {...{ tabindex: 0 }} role="img" aria-label={`${date(r.published, 'long')}: ${r.title}. ${vals[i] !== null ? t('timeline.stated', { n: countText(r.counts.cases) }) + ` ${t('def.' + defs[i])}. “` + (r.counts.cases.sentence ?? r.counts.cases.quote ?? t('figure.archive')) + '”' : t('timeline.noCount')}`}
            onFocus={() => setTip(i)} onBlur={() => setTip(null)} onMouseEnter={() => setTip(i)} onMouseLeave={() => setTip(null)} style={{ outline: 'none' }}>
            <DefMark def={defs[i]} x={x(r)} y={y(vals[i])} r={tip === i ? 7 : 5} fill={vals[i] === null ? CHART.paper : CHART.accent} stroke={tip === i ? CHART.ink : CHART.accent} sw={tip === i ? 2.5 : 1.5} />
          </g>
        ))}
      </svg>
      <p class="small dotlegend">{t('timeline.legend')} {used.map((d) => <span key={d ?? 'none'}><svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true"><DefMark def={d} x={7} y={7} r={4.5} fill={d === null ? CHART.paper : CHART.accent} stroke={CHART.accent} sw={1.5} /></svg> {d === null ? t('timeline.legendNone') : t('def.' + d)}</span>)}</p>
      <p class="small" aria-live="polite" style={{ minHeight: '3.2em' }}>
        {cur ? <><b>{date(cur.published, 'long')}</b> · {sources[cur.source_id]?.short_name} · {cur.title}. {tip !== null && vals[tip] !== null ? <>{t('timeline.stated', { n: countText(cur.counts.cases) })} <q class="quote" lang="en">{cur.counts.cases.sentence ?? cur.counts.cases.quote}</q></> : t('timeline.noCount')}</> : <span class="muted">{t('timeline.hint')}</span>}
      </p>
      <HowToRead><p>{t('timeline.means')}</p></HowToRead>
    </div>
  );
}

/** Differences between checked totals that count the same thing: same definition, same countries, and a stated day for each.
 *  Where one of these changes or is missing, no difference is given. */
export function newlyReported(reports: any[]): { from: string; to: string; n: number; days: number }[] {
  const out: { from: string; to: string; n: number; days: number }[] = [];
  const cs = reports.map((r) => r.counts?.cases).filter((c) => ['confirmed', 'corrected', 'added'].includes(c?.review?.action) && c.data_as_of && Number.isSafeInteger(c.value)).sort((a, b) => (a.data_as_of < b.data_as_of ? -1 : 1));
  for (let i = 1; i < cs.length; i++) {
    const a = cs[i - 1]; const b = cs[i]; const days = Math.round((Date.parse(b.data_as_of) - Date.parse(a.data_as_of)) / 86400000);
    if (days > 0 && [a, b].every(c => bound(c) === 'exact') && a.scope?.length && a.population?.trim() && a.population === b.population && a.period_start && a.period_start === b.period_start && a.case_definition && a.case_definition !== 'unknown' && a.case_definition === b.case_definition && (a.scope ?? []).join() === (b.scope ?? []).join()) out.push({ from: a.data_as_of, to: b.data_as_of, n: b.value - a.value, days });
  }
  return out;
}

function NewlyReported({ reports }: { reports: any[] }) {
  const rows = newlyReported(reports);
  if (!rows.length) return null;
  return (
    <details class="more" data-testid="newly-reported"><summary>{t('newly.title')}</summary>
      <p class="small">{t('newly.note')}</p>
      <div class="tablewrap full" tabIndex={0}><table class="data"><thead><tr><th scope="col">{t('newly.span')}</th><th scope="col" class="n">{t('newly.n')}</th><th scope="col" class="n">{t('newly.days')}</th></tr></thead>
        <tbody>{rows.slice().reverse().map((r) => <tr key={r.to}><th scope="row">{date(r.from)} – {date(r.to)}</th><td class="n">{num(r.n)}{r.n < 0 && <div class="small muted">{t('newly.fewer')}</div>}</td><td class="n">{num(r.days)}</td></tr>)}</tbody></table></div>
    </details>
  );
}

/** What a notice states, in its own words: one sentence, or two when cases and deaths are in different ones. */
function Stated({ r }: { r: any }) {
  const q = [r.counts?.cases, r.counts?.deaths].filter(Boolean).map((c: any) => (c.sentence ?? c.quote) as string).filter(Boolean);
  if (!q.length) return <>{t('figure.archive')}</>;
  return <>{q.filter((x, i) => q.indexOf(x) === i).map((x) => <q key={x} class="quote" lang="en">{x}</q>)}</>;
}

/** How a reading was obtained: by the program (the default), or checked, corrected or added by a person. */
function ReadingBadge({ c }: { c: any }) {
  const r = c?.review;
  if (!r) return <span class="badge auto" title={t('event.autoExplain')}>{t('event.autoCheck')}</span>;
  return <span class="badge ts" title={r.note || undefined}>{t('review.' + r.action, { date: r.date ? date(r.date) : '' })}{r.action === 'corrected' && r.previous_value != null && <> ({t('review.was', { n: num(r.previous_value) })})</>}</span>;
}

/** One row per country: whether the outbreak continues there and the newest checked figures, each with its date and sentence.
 *  A person writes the status; a country nobody has recorded says so. */
export function CountryStatus({ e }: { e: any }) {
  const { core, route } = useApp();
  const snapshot = route.snapshot;
  const day = useStatusDay(snapshot && core.manifest.snapshots.some(x => x.id === snapshot) ? snapshot : null);
  const st = (e.country_status ?? {}) as Record<string, any>; const cc = (e.country_counts ?? {}) as Record<string, any>;
  if (!Object.keys(st).length && !Object.keys(cc).length) return null;
  const order = ['ongoing', 'countdown', 'imported_only', 'ended', 'not_read'];
  const all = Array.from(new Set([...Object.keys(st), ...Object.keys(cc), ...(e.countries as string[])]));
  const rank = (c: string) => order.indexOf(st[c]?.status ?? 'not_read');
  all.sort((a, b) => rank(a) - rank(b) || placeName(core, a).localeCompare(placeName(core, b)));
  const when = (v: any) => (v.date ? t(v.status === 'countdown' || v.status === 'ongoing' ? 'cstatus.since' : 'cstatus.on', { date: date(v.date) }) : t('event.countFrom', { date: date(v.published) }));
  const cell = (c: any) => (c ? <>{countText(c)}<div class="small muted">{c.data_as_of ? t('event.dataAsOf', { date: date(c.data_as_of) }) : t('event.countFrom', { date: date(c.as_of) })}</div></> : '–');
  return (
    <div data-testid="country-figures">
      <h3>{t('cstatus.title')}</h3>
      <div class="tablewrap full" tabIndex={0}><table class="data">
        <thead><tr><th scope="col">{t('table.place')}</th><th scope="col">{t('cstatus.col')}</th><th scope="col" class="n">{t('outbreak.cases')}</th><th scope="col" class="n">{t('outbreak.deaths')}</th><th scope="col">{t('cstatus.source')}</th></tr></thead>
        <tbody>{all.map((iso3) => { const v = st[iso3]; const c = cc[iso3] ?? {}; const same = c.cases && c.deaths && c.cases.quote === c.deaths.quote; return (
          <tr key={iso3} data-country={iso3}>
            <th scope="row">{placeName(core, iso3)}</th>
            <td>{t('cstatus.' + (v ? statusKey(v, day) : 'not_read'))}{v?.milestone && <div>{t('cstatus.milestone')} · {date(v.milestone)}</div>}{v && <div class="small muted">{when(v)}{v.status === 'countdown' && v.published && <div>{t('cstatus.last')} · {date(v.published)}</div>}</div>}</td>
            <td class="n">{cell(c.cases)}</td>
            <td class="n">{cell(c.deaths)}</td>
            <td class="small">
              {v?.quote && <p><q class="quote" lang="en">{v.quote}</q> <Ext url={v.url}>{date(v.published)}</Ext></p>}
              {c.cases && <p>{!same && <span class="muted">{t('cstatus.casesSay')} </span>}<q class="quote" lang="en">{c.cases.quote}</q> <Ext url={c.cases.url}>{date(c.cases.as_of)}</Ext> <ReadingBadge c={c.cases} /></p>}
              {c.deaths && !same && <p><span class="muted">{t('cstatus.deathsSay')} </span><q class="quote" lang="en">{c.deaths.quote}</q> <Ext url={c.deaths.url}>{date(c.deaths.as_of)}</Ext> <ReadingBadge c={c.deaths} /></p>}
            </td>
          </tr>
        ); })}</tbody>
      </table></div>
      <p class="small muted">{t('ccounts.note')}</p>
    </div>
  );
}

/** Up to three sentences from WHO notices, chosen and dated by a person. Shown for outbreaks WHO has a notice on. */
export function WhoSays({ e }: { e: any }) {
  const { core } = useApp();
  if (!(e.source_ids as string[]).includes('who_don') || ['declared_over', 'no_recent_update'].includes(e.status)) return null;
  const list = (e.who_statements ?? []) as any[];
  const newest = (e.reports as any[]).filter((r) => r.source_id === 'who_don').map((r) => r.published).sort().pop();
  return (
    <section class="card" data-testid="who-says">
      <h2>{t('whosays.title')}</h2>
      {!list.length ? <p class="muted">{t('whosays.none')}</p> : <>
        <dl class="whosays">{list.map((s) => <div key={s.type}><dt>{t('whosays.' + s.type)}{s.geography?.length ? <span class="muted">, {s.geography.map((c: string) => placeName(core, c)).join(', ')}</span> : null}</dt>
          <dd><q class="quote" lang="en">{s.quote.replace(/ +([,.;])/g, '$1')}</q> <Ext url={s.url}>{t(newest && newest > s.published ? 'whosays.older' : 'whosays.from', { date: date(s.published, 'long') })}</Ext></dd></div>)}</dl>
        <p class="small muted">{t('whosays.note')}</p></>}
    </section>
  );
}

/** A one-page, printable summary of an event for someone writing about it: the key facts, what each notice said and
 *  when, the sources' own words for every figure, the sources and how to cite. Nothing here is new information; it
 *  gathers what the outbreak page shows into a form that can be printed or saved. */
export function StoryKit({ id }: { id: string }) {
  const { core, route } = useApp();
  const [copied, setCopied] = useState<'ok'|'failed'|null>(null);
  const ev = useAsync(() => getEvent(id), [id]);
  if (ev.loading) return <Loading />;
  if (ev.error) return <ErrorBox error={ev.error} />;
  if (!ev.data) return <NotFound />;
  if (route.snapshot && !core.manifest.snapshots.some(x => x.id === route.snapshot)) return <p role="status">{t('figure.unavailable')}</p>;
  const pin = route.snapshot && core.manifest.snapshots.some((x) => x.id === route.snapshot) && route.snapshot !== core.manifest.snapshot_id;
  const e = pin ? eventAt(ev.data, route.snapshot!).event : ev.data;
  if (!e.reports.length) return <p class="notice" role="note">{t('pin.eventBefore', { id: snapLabel(route.snapshot!) })}</p>;
  const brief: EventIdx = { ...(e as any), n_reports: e.reports.length, latest_url: e.reports[e.reports.length - 1].url, latest_title: e.reports[e.reports.length - 1].title };
  const prov = { ...eventProv(core, brief, route.snapshot), sourceIds: e.source_ids as string[] };
  const title = `${diseaseName(core, e.disease)}, ${eventPlaces(core, brief)}`;
  const page = absoluteUrl(href(route, 'outbreak/' + id));
  const cite = citeText(core, prov, title, undefined, eventStatement(core, brief), href(route, 'outbreak/' + id));
  const reports = (e.reports as any[]).slice().reverse();
  return (
    <article class="prose kit" data-testid="story-kit">
      <h1>{title}</h1>
      <p class="lead">{t('kit.lead', { n: e.reports.length, first: date(e.first_report, 'long'), last: date(e.last_report, 'long') })}</p>
      <p class="chipline"><SourceChip prov={prov} />
        <button type="button" class="btn small" onClick={() => window.print()}>{t('briefing.print')}</button>
        <a class="btn small" href={href(route, 'outbreak/' + id)}>{t('kit.back')}</a>
      </p>

      <h2>{t('kit.facts')}</h2>
      <dl class="kitfacts">
        <dt>{t('filter.disease')}</dt><dd>{diseaseName(core, e.disease)}{e.name_in_source && e.name_in_source !== diseaseName(core, e.disease) && <> <span class="muted">({t('kit.sourceCalls', { name: e.name_in_source })})</span></>}</dd>
        <dt>{t('kit.where')}</dt><dd>{e.countries.length ? (e.countries as string[]).map((c) => placeName(core, c)).join(', ') : eventPlaces(core, e)}</dd>
        <dt>{t('kit.firstNotice')}</dt><dd>{date(e.first_report, 'long')}</dd>
        <dt>{t('outbreak.lastReport')}</dt><dd>{date(e.last_report, 'long')} ({t('outbreak.daysAgo', { n: e.days_since_last_report })})</dd>
        <dt>{t('outbreak.status')}</dt><dd>{t('status.' + e.status)}. {t('status.' + e.status + '.explain')}{e.status_quote && <> <q class="quote" lang="en">{statusSentence(e)}</q></>}</dd>
        <dt>{t('outbreak.cases')}</dt><dd>{e.cases ? <><b>{countText(e.cases)}</b> ({t('def.' + e.cases.case_definition)}), <CountBasis c={e.cases} e={e} long />. {e.cases.quote && <>{t('briefing.states')} <q class="quote" lang="en">{e.cases.quote}</q> <ReadingBadge c={e.cases} /></>}</> : t(whyNoCount(e, 'cases'))}</dd>
        <dt>{t('outbreak.deaths')}</dt><dd>{e.deaths ? <><b>{countText(e.deaths)}</b>, <CountBasis c={e.deaths} e={e} long />. {e.deaths.quote && <>{t('briefing.states')} <q class="quote" lang="en">{e.deaths.quote}</q> <ReadingBadge c={e.deaths} /></>}</> : t(whyNoCount(e, 'deaths'))}</dd>
      </dl>
      <Withheld e={e} />
      <CfrNote e={brief} />
      <CountryStatus e={e} />
      <p class="notice" role="note">{t('kit.check')}</p>

      <h2>{t('kit.timeline', { n: reports.length })}</h2>
      <ol class="kitline">
        {reports.map((r) => (
          <li key={r.report_id}>
            <b>{date(r.published, 'long')}</b> · {core.sources[r.source_id]?.short_name}: <Ext url={r.url}>{r.title}</Ext>
            {(r.counts?.cases || r.counts?.deaths) && <div class="small">{t('outbreak.stated')} <Stated r={r} /></div>}
            {(r.route_quotes?.length > 0 || r.onset_quotes?.length > 0) && <div class="small">{[...(r.route_quotes ?? []), ...(r.onset_quotes ?? [])].slice(0, 2).map((q: string) => <q class="quote" key={q}>{q}</q>)}</div>}
          </li>
        ))}
      </ol>

      <h2>{t('kit.sources')}</h2>
      <ul>{(e.source_ids as string[]).map((s) => { const src = core.sources[s]; return src ? <li key={s}><b>{src.name}</b> ({src.publisher}). <Ext url={src.landing_url}>{src.landing_url}</Ext> · {t('trace.license')}: {src.license}</li> : null; })}</ul>

      <h2>{t('kit.cite')}</h2>
      <pre class="citebox" data-testid="kit-cite" tabIndex={0} aria-label={t('citep.textLabel')}>{cite}</pre>
      <p class="btnrow"><button type="button" class="btn small" onClick={async () => { setCopied(await copyText(cite) ? 'ok' : 'failed'); }}>{t('citep.copyText')}</button>
        <span role="status">{copied && t(copied === 'ok' ? 'action.copied' : 'figure.failed')}</span></p>
      {copied === 'failed' && <textarea readOnly aria-label={t('citep.textLabel')} value={cite} />}

      <h2>{t('kit.limits')}</h2>
      <ul>{[1, 2, 3, 4].map((k) => <li key={k}>{t('kit.limit' + k)}</li>)}</ul>
      <p class="small muted">{t('kit.page')} {page}</p>
    </article>
  );
}

/** An address that once showed an outbreak page and no longer does. It says so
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
      <p><a href={href(route, 'outbreaks')}>{t('withdrawn.all')}</a></p>
    </div>
  );
}

export function Outbreak({ id }: { id: string }) {
  const { core, route } = useApp();
  const analyst = route.mode === 'analyst';
  const ev = useAsync(() => getEvent(id), [id]);
  const idx = useAsync(() => getJSON<{ events: EventIdx[] }>('events/index.json'), []);
  // An id retired by a merge (two events found to be one outbreak) forwards to the event that replaced it.
  const replacement = !ev.loading && !ev.error && !ev.data ? idx.data?.events.find((x) => x.supersedes?.includes(id))?.event_id : undefined;
  useEffect(() => { if (replacement) navigate(href(route, 'outbreak/' + replacement)); }, [replacement]);
  if (ev.error) return <ErrorBox error={ev.error} />;
  if (ev.loading || (!ev.data && (idx.loading || replacement))) return <Loading />;
  if (!ev.data) return <Withdrawn id={id} />;
  if (route.snapshot && !core.manifest.snapshots.some(x => x.id === route.snapshot)) return <p role="status">{t('figure.unavailable')}</p>;
  const past = route.snapshot && route.snapshot !== core.manifest.snapshot_id && core.manifest.snapshots.some((x) => x.id === route.snapshot) ? eventAt(ev.data, route.snapshot) : null;
  const e = past?.event ?? ev.data;
  // Opened at a snapshot before the first notice: there is nothing to show for that date.
  if (!e.reports.length) return <div class="prose"><h1>{diseaseName(core, e.disease)}</h1><p class="notice" role="note" data-testid="pin-before">{t('pin.eventBefore', { id: snapLabel(route.snapshot!) })}</p></div>;
  const brief = past ? { ...e, countries_over: Object.keys(e.countries_over ?? {}) } : idx.data?.events.find((x) => x.event_id === id) ?? (e as EventIdx & { n_reports: number });
  const briefE: EventIdx = { ...(brief as any), n_reports: e.reports.length, latest_url: e.reports[e.reports.length - 1].url, latest_title: e.reports[e.reports.length - 1].title };
  const going = ongoingIn(briefE); const elsewhere = going.length ? Array.from(new Set([...Object.keys(e.country_status ?? {}), ...(e.countries as string[])])).filter((c) => !going.includes(c)) : [];
  const report = reportUrl(absoluteUrl(href(route, 'outbreak/' + id)), route.snapshot ?? core.manifest.snapshot_id);
  const prov = eventProv(core, briefE, route.snapshot);
  const names: Record<string, string> = {}; for (const s of Object.values(core.sources)) names['src:' + s.id] = s.short_name;
  const points = mappedPlaces(e.locations as any[]).map((l, i) => ({ id: String(i), lon: l.lon, lat: l.lat, label: l.name, precision: l.precision, sources: l.source_ids ?? ['geonames'], radius: l.precision === 'country' ? 11 : l.precision === 'admin1' ? 8 : 6, color: l.precision === 'country' ? '#b89c4a' : l.precision === 'admin1' ? '#7a5c00' : '#3b2e00', sub: l.note }));
  const title = `${diseaseName(core, e.disease)}, ${eventPlaces(core, briefE)}`;
  return (
    <>
      <div class="row"><h1>{title}</h1><WatchButton item={{ kind: 'event', event: id }} /></div>
      {e.successors?.length > 1 && <aside class="notice"><p>{t('event.successors')}</p><ul>{e.successors.map((next: string) =>
        <li key={next}><a href={href(route, 'outbreak/' + next)}>{idx.data?.events.find(x => x.event_id === next)?.latest_title ?? next}</a></li>)}</ul></aside>}
      {e.related_notices?.map((r: any) => <aside class="notice" key={r.report_id}>
        <p>{t('event.related')} <Ext url={r.url + '#:~:text=' + encodeURIComponent(r.anchor)}>{r.report_id} · {placeName(core, r.country)}</Ext></p>
        <p>{t('event.dataAsOf', {date: date(r.cutoff)})} · {t('event.countFrom', {date: date(r.published)})}</p>
        {Object.entries(r.counts).map(([k,c]: [string, any]) => <p key={k}>{t('outbreak.' + k)} {countText(c)} <q lang="en">{c.sentence ?? c.quote}</q></p>)}
      </aside>)}
      {e.name_in_source && e.name_in_source.toLowerCase() !== diseaseName(core, e.disease).toLowerCase() && <p class="sub" data-testid="source-name">{t('outbreak.sourceName', { name: e.name_in_source })}</p>}
      {elsewhere.length > 0 && <p class="sub" data-testid="also-in">{t('event.alsoIn', { places: elsewhere.map((c) => placeName(core, c)).join(', ') })}</p>}
      {past && !past.row && <p class="notice" role="note">{t('pin.eventBefore', { id: snapLabel(route.snapshot!) })}</p>}
      <p><StatusBadge e={briefE} /> <span class="badge ev">{t('badge.event')}</span> <SourceChip prov={prov} /></p>
      <div class="grid side">
        <div class="grid">
          {(!past || (e.who_statements ?? []).length > 0) && <WhoSays e={e} />}
          <section class="card">
            <h2>{t('outbreak.summary')}</h2>
            <EventSummary e={briefE} core={core} />
            <div class="readouts">
              <div>{t('outbreak.status')}<b>{t('status.' + e.status)}</b><span class="small">{t('statusbasis.' + e.status_basis)}</span></div>
              <div>{t('outbreak.cases')}<b>{e.cases ? countText(e.cases) : '–'}</b><span class="small">{e.cases ? <>{GLOSSARY.includes(e.cases.case_definition) ? <a href={href(route, 'glossary') + '#' + e.cases.case_definition} title={t('glossary.what')}>{t('def.' + e.cases.case_definition)}</a> : t('def.' + e.cases.case_definition)} · <CountBasis c={e.cases} e={e} /> · {e.cases.review ? t('review.' + e.cases.review.action, { date: e.cases.review.date ? date(e.cases.review.date) : '' }) : ''}</> : past?.row?.cases != null ? <>{countText({value: past.row.cases, qualifier: past.row.cases_qualifier})} {t('pin.publishedThen')}</> : t(whyNoCount(e, 'cases'))}</span></div>
              <div>{t('outbreak.deaths')}<b>{e.deaths ? countText(e.deaths) : '–'}</b><span class="small">{e.deaths ? <CountBasis c={e.deaths} e={e} /> : past?.row?.deaths != null ? <>{countText({value: past.row.deaths, qualifier: past.row.deaths_qualifier})} {t('pin.publishedThen')}</> : t(whyNoCount(e, 'deaths'))}</span></div>
              <div>{t('outbreak.lastReport')}<b>{date(e.last_report)}</b><span class="small">{t('outbreak.daysAgo', { n: e.days_since_last_report })}</span></div>
            </div>
            {e.status !== 'declared_over' && !Object.keys(e.country_status ?? {}).length && Object.keys(e.countries_over ?? {}).length > 0 && <div data-testid="over-in">{Object.entries(e.countries_over as Record<string, any>).map(([c, v]) => <p class="small" key={c}>{t('outbreak.overIn', { place: placeName(core, c) })} <q class="quote" lang="en">{v.quote}</q> <Ext url={v.url}>{t('event.originalNotice')}</Ext></p>)}</div>}
            {e.status_quote && !Object.keys(e.country_status ?? {}).length && <p class="small">{t('outbreak.statusQuote')} <q class="quote" lang="en">{statusSentence(e)}</q></p>}
            <CountryStatus e={e} />
            <HowToRead><p>{t('outbreak.countsNote')}</p></HowToRead>
            <div class="btnrow"><EventCite e={{ ...briefE, cases: e.cases, deaths: e.deaths }} />{report && <a class="btn small" href={report} data-testid="report-error" rel="noopener noreferrer">{t('contact.report')}</a>} <a class="small" href={href(route, 'corrections')}>{t('title.corrections')}</a></div>
          </section>
          <section class="card">
            <h2>{t('outbreak.timeline')}</h2>
            <NoticeDots reports={e.reports as any[]} sources={core.sources} />
            <NewlyReported reports={e.reports} />
            <ol class="list">
              {(e.reports as any[]).slice().reverse().map((r) => (
                <li key={r.report_id}>
                  <div class="row"><b>{date(r.published, 'long')}</b><span class="badge">{core.sources[r.source_id]?.short_name}</span>{r.source_id === 'cdc_travel' && <span class="small muted">{t('event.usAdvice')}</span>}</div>
                  <div><Ext url={r.url}>{r.title}</Ext> <span class="small muted">({t('outbreak.sourceTitle')})</span></div>
                  {(r.counts?.cases || r.counts?.deaths) && <div class="small muted">{t('outbreak.stated')} <Stated r={r} /></div>}
                  {reportRows(briefE,r,prov.snapshotId).length > 0 &&
                    <CiteButton inline rows={() => reportRows(briefE,r,prov.snapshotId)} title={r.title}
                      prov={{...prov, sourceIds:[r.source_id], method:undefined, origin:'source-reported'}} />}
                  {analyst && <div class="small muted"><code>{r.report_id}</code> · <code>{r.raw_record_ref}</code> · {t('outbreak.modified')} {r.last_modified}</div>}
                </li>
              ))}
            </ol>
          </section>
          {(e.history?.length > 1 || analyst) && (
            <section class="card">
              <h2>{t('outbreak.revisions')}</h2>
              <p class="sub">{t('pin.vintage')}</p>
              <div class="tablewrap" tabIndex={0}><table class="data"><thead><tr><th scope="col">{t('trace.snapshot')}</th><th scope="col">{t('outbreak.status')}</th><th scope="col" class="n">{t('outbreak.cases')}</th><th scope="col" class="n">{t('outbreak.deaths')}</th><th scope="col" class="n">{t('outbreak.reports')}</th></tr></thead>
                <tbody>{(e.history as any[]).slice().reverse().map((h) => <tr key={h.snapshot_id}><th scope="row" title={h.snapshot_id}>{snapLabel(h.snapshot_id)}</th><td>{t('status.' + h.status)}{h.status === 'declared_over' && ev.data.status !== 'declared_over' && <div class="small"><a href={href(route, 'corrections')}>{t('history.corrected')}</a></div>}</td>{(['cases', 'deaths'] as const).map((k) => <td key={k} class="n">{h.not_checked?.includes(k) ? <span class="small muted">{t('history.notChecked')} <a href={href(route, 'corrections')}>{t('history.corrected')}</a></span> : countText({value: h[k], qualifier: h[k + '_qualifier']})}</td>)}<td class="n">{h.n_reports}</td></tr>)}</tbody></table></div>
            </section>
          )}
        </div>
        <div class="grid">
          <section class="card">
            <h2>{t('outbreak.locations')}</h2>
            {points.length ? <LazyMap points={points} pointMode="markers" names={names} ariaLabel={t('map.aria', { title })} view={{ lng: points[0].lon, lat: points[0].lat, z: 2.4 }} /> : <p class="muted">{t('outbreak.noLocation')}</p>}
            <HowToRead><p>{t('outbreak.precisionNote')}</p></HowToRead>
            <p class="btnrow"><a class="btn small" href={href(route, 'spread/' + id)} data-testid="open-spread">{t('spread.open')}</a><a class="btn small" href={href(route, 'outbreak/' + id + '/kit')} data-testid="open-kit">{t('kit.open')}</a></p>
            <div class="tablewrap" tabIndex={0}><table class="data"><thead><tr><th scope="col">{t('table.place')}</th><th scope="col">{t('map.precision')}</th>{analyst && <th scope="col">{t('trace.method')}</th>}</tr></thead>
              <tbody>{(e.locations as any[]).map((l, i) => <tr key={i}><th scope="row">{l.name}{l.precision !== 'country' && <span class="muted">, {placeName(core, l.iso3)}</span>}</th><td>{t('precision.' + l.precision)}</td>{analyst && <td class="small"><code>{l.method} v{l.method_version}</code> {l.gazetteer_ref}</td>}</tr>)}</tbody></table></div>
          </section>
          {e.linked_series?.length > 0 && (
            <section class="card"><h2>{t('outbreak.linked')}</h2>
              <ul class="list small">{(e.linked_series as any[]).map((l) => <li key={l.iso3}><a href={href(route, 'place/' + l.iso3, { d: l.disease })}>{diseaseName(core, l.disease)} · {placeName(core, l.iso3)}</a></li>)}</ul></section>
          )}
          {analyst && <section class="card"><h2>{t('rank.title')}</h2><p class="small">{t('rank.formula')}</p><dl class="small" style={{ display: 'grid', gridTemplateColumns: 'auto 1fr', gap: '2px 12px' }}>{Object.entries(e.rank.components).map(([k, v]) => <><dt>{t('rank.' + k)}</dt><dd>{(v as number).toFixed(3)}</dd></>)}<dt><b>{t('rank.score')}</b></dt><dd><b>{e.rank.score.toFixed(3)}</b></dd></dl><p class="small muted">{e.quality_flags.map((q: string) => t('qf.' + q)).join(' · ')}</p></section>}
          <FeedSection disease={e.disease} places={(e.countries as string[]).slice(0, 4)} />
          {!past && <LinkedReports disease={e.disease} places={e.countries} />}
          <ContextLinks disease={e.disease} iso3={e.countries[0]} />
        </div>
      </div>
    </>
  );
}
