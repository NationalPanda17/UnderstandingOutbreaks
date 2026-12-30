/** Standing pages a reader expects of a publication: privacy, accessibility, editorial
 *  standards; the weekly briefing; and the "page not found" page. Text lives in the translation files. */
import { useState } from 'preact/hooks';
import { SITE, absoluteUrl, href } from '../lib/app';
import { deepLink, getJSON, type Core, type EventIdx } from '../lib/data';
import { copyText, exportBundle } from '../lib/exporters';
import { date, num, periodLabel, t } from '../lib/i18n';
import { measureInSentence, placeName, shownMovers, type Mover } from '../lib/series';
import { EventWhat, eventPlaces } from '../components/Events';
import { Empty, ErrorBox, Ext, HowToRead, Loading, diseaseName, useAsync } from '../components/Layout';
import { CiteButton } from '../components/Cite';
import { Search } from '../components/Search';
import { SourceChip, useApp } from '../components/SourceChip';
import { Paras, Sections } from './InfoPages';

function PolicyNav({ current }: { current: string }) {
  const { route } = useApp();
  return (
    <nav class="policynav" aria-label={t('policy.nav')}>
      {['privacy', 'accessibility', 'editorial-standards'].map((p) => <a key={p} href={href(route, p)} aria-current={p === current ? 'page' : undefined}>{t('title.' + p)}</a>)}
    </nav>
  );
}

function Policy({ id, sections, children }: { id: string; sections: string[]; children?: any }) {
  const { route } = useApp();
  const base = 'policy.' + id;
  return (
    <div class="prose" data-testid={'policy-' + id}>
      <h1>{t('title.' + id)}</h1>
      <p class="lead">{t(base + '.lead')}</p>
      <Sections base={base} ids={sections} />
      {children}
      <p class="small muted">{t('policy.updated', { date: date(t(base + '.updated'), 'long') })} · <a href={href(route, 'about') + '#contact'}>{t('contact.title')}</a></p>
      <PolicyNav current={id} />
    </div>
  );
}

export function Privacy() { return <Policy id="privacy" sections={['collect', 'device', 'hosting', 'thirdparty']} />; }
export function Accessibility() { return <Policy id="accessibility" sections={['aim', 'works', 'limits', 'feedback']} />; }
export function EditorialStandards() { return <Policy id="editorial-standards" sections={['publish', 'never', 'words', 'automation', 'independence']} />; }

/** A real page for an address that leads nowhere: say so, offer the search, and list where people usually want to go. */
export function NotFound() {
  const { route } = useApp();
  return (
    <div class="notfound" data-testid="not-found">
      <h1>{t('notfound.title')}</h1>
      <p class="lead">{t('notfound.lead')}</p>
      <Search hero id="notfound-search" />
      <ul class="nf-links">
        {[['', 'nav.overview'], ['outbreaks', 'nav.outbreaks'], ['map', 'nav.map'], ['diseases', 'nav.diseases'], ['briefing', 'title.briefing'], ['about', 'nav.about']].map(([p, k]) => <li key={p}><a href={href(route, p)}>{t(k)}</a></li>)}
      </ul>
    </div>
  );
}

interface Week {
  week: string; from: string; to: string; generated_at: string; snapshot_id: string; source_ids: string[];
  new_events: EventIdx[]; updated_events: EventIdx[]; status_changes: { event_id: string; from: string; to: string }[];
  movers: Mover[]; movers_total?: number; movers_rule?: { min_value: number; min_change_pct: number; min_fall?: number };
  new_flags: { series_id: string }[];
}
export function moverText(m: Mover, meta?: { metric: string; case_definition: string; period_type: import('../lib/data').PType }) {
  const periodType = m.period_type ?? meta?.period_type;
  const period = periodType ? periodLabel(m.period, periodType) : m.period;
  const prevPeriod = periodType ? periodLabel(m.prev_period, periodType) : m.prev_period;
  const metric = m.metric ?? meta?.metric;
  const measure = metric ? measureInSentence(metric, m.case_definition ?? meta?.case_definition ?? 'unknown') : t('figure.archive');
  return t('briefing.mover', { value: num(m.value), measure, period, prev: num(m.prev_value as number), prevPeriod }) + ' ' + t('briefing.reason.' + (m.inclusion_reason ?? 'unknown'));
}

export function moverRow(core: Core, m: Mover, d: Pick<Week,'from'|'to'|'snapshot_id'>) {
  const meta = core.seriesByKey[m.skey];
  const current = core.manifest.snapshot_id === d.snapshot_id;
  const source = m.source_id ?? (current ? meta?.source_id : null);
  return { record_id: m.skey + '.' + m.iso3 + '@' + m.period, iso3: m.iso3, period_start: m.period,
    period_type: m.period_type ?? (current ? meta?.period_type : null), value: m.value, comparison_period: m.prev_period,
    comparison_value: m.prev_value, inclusion_reason: m.inclusion_reason ?? 'unknown', release_start: d.from,
    release_end: d.to, snapshot_id: d.snapshot_id, publication_date: null,
    source_id: source, source_authority: current && source ? core.sources[source]?.publisher : null,
    source_url: current && meta ? deepLink(meta,core.places[m.iso3]) : null, case_definition: m.case_definition ?? (current ? meta?.case_definition : null),
    unit: m.metric ?? (current ? meta?.metric : null), metadata: current ? 'release' : 'partial', calculation_method: 'weekly_changes' };
}

export function weekTitle(week: string): { n: number; year: string } { const [y, w] = week.split('-W'); return { n: parseInt(w, 10), year: y }; }

/** "This week in official reports": one readable page per ISO week, at an address that does not change
 *  (/briefing/2026-W47). The current week's page is rewritten at each update until the week ends. */
export function Briefing({ week }: { week?: string }) {
  const { core, route } = useApp();
  const [share, setShare] = useState('');
  const [copied, setCopied] = useState(false);
  const idx = useAsync(() => getJSON<{ weeks: string[] }>('weekly/index.json'), []);
  const valid = !week || /^\d{4}-W\d{2}$/.test(week);
  const w = useAsync(() => (valid ? getJSON<Week>(week ? `weekly/${week}.json` : 'weekly/latest.json') : Promise.reject(new Error('unknown week'))), [week]);
  if (!valid || (w.error && week)) return <NotFound />;
  if (w.error) return <ErrorBox error={w.error} />;
  if (!w.data) return <Loading />;
  const d = w.data; const wt = weekTitle(d.week);
  const weeks = idx.data?.weeks ?? [d.week];
  const current = weeks[weeks.length - 1] === d.week;
  const permalink = absoluteUrl(href(route, 'briefing/' + d.week));
  const prov = { title: t('briefing.title', wt), origin: 'site-derived' as const, sourceIds: d.source_ids, asOf: d.to, snapshotId: d.snapshot_id, method: { name: 'weekly_changes', version: d.movers_rule ? '2' : '1' } };
  const line = (e: EventIdx) => (
    <li key={e.event_id}>
      <a href={href(route, 'outbreak/' + e.event_id)}><b>{diseaseName(core, e.disease)}</b></a> <span class="where">{eventPlaces(core, e)}</span>
      <div class="what"><EventWhat e={e} /></div>
      <div class="small muted">{t('event.basedOn', { date: date(e.last_report, 'long'), n: e.n_reports })} · <Ext url={e.latest_url}>{t('event.originalNotice')}</Ext></div>
    </li>
  );
  const movers = shownMovers(d.movers, (k) => core.seriesByKey[k]?.period_type);
  // Reuse only the saved classification and metric for an archived briefing.
  const metadata = (m: Mover) => d.snapshot_id === core.manifest.snapshot_id ? core.seriesByKey[m.skey] : undefined;
  const release = t('briefing.release', { from: d.from, to: d.to });
  const summary = [release, ...movers.slice(0, 8).map(m => [placeName(core, m.iso3), diseaseName(core, m.disease), moverText(m, metadata(m))].join(' · ')), d.snapshot_id, permalink].join('\n');
  const records = movers.slice(0, 8).map(m => moverRow(core, m, d));
  const sources = records.flatMap(r => r.source_id ? [r.source_id] : []);
  const flagged = new Set(d.new_flags.map((f) => f.series_id)).size;
  return (
    <article class="prose briefing" data-testid="briefing">
      <h1>{t('briefing.title', wt)}</h1>
      <p><strong>{release}</strong></p>
      <p class="lead">{t('briefing.lead', { from: date(d.from, 'long'), to: date(d.to, 'long') })}</p>
      <p class="chipline"><SourceChip prov={prov} />
        <button type="button" class="btn small" onClick={async () => { if (await copyText(permalink)) { setCopied(true); setTimeout(() => setCopied(false), 1800); } }}>{copied ? t('action.copied') : t('briefing.copyLink')}</button>
        <button type="button" class="btn small" onClick={() => window.print()}>{t('briefing.print')}</button>
      </p>
      {current && <p class="notice" role="note">{t('briefing.current')}</p>}

      <h2>{t('briefing.new', { n: d.new_events.length })}</h2>
      {d.new_events.length ? <ul class="brieflist">{d.new_events.map(line)}</ul> : <Empty>{t('briefing.noneNew')}</Empty>}

      <h2>{t('briefing.updated', { n: d.updated_events.length })}</h2>
      {d.updated_events.length ? <ul class="brieflist">{d.updated_events.map(line)}</ul> : <Empty>{t('briefing.noneUpdated')}</Empty>}

      <h2>{t('briefing.movers')}</h2>
      {movers.length > 0 && <><button type="button" class="btn small" onClick={async () => setShare(await copyText(summary) ? 'ok' : 'failed')}>{t('action.copy')} · {t('briefing.movers')}</button>
        <button type="button" class="btn small" onClick={() => exportBundle(core, { ...prov, sourceIds: [...new Set([...prov.sourceIds,...sources])] }, records, 'csv', 'briefing-' + d.week)}>{t('action.downloadCsv')}</button>
        <span role="status">{share && t(share === 'ok' ? 'action.copied' : 'briefing.copyFailed')}</span>
        {share === 'failed' && <textarea readOnly aria-label={t('briefing.movers')} value={summary} />}</>}
      {movers.length ? (
        <ul class="brieflist">{movers.slice(0, 8).map((m) => { const meta = metadata(m); const source = m.source_id ?? meta?.source_id; return (
          <li key={m.disease + m.iso3}><a href={href(route, 'place/' + m.iso3, { d: m.disease })}><b>{placeName(core, m.iso3)}</b>, {diseaseName(core, m.disease)}</a>:  {moverText(m, meta)}{' '}
            <CiteButton inline prov={{ ...prov, sourceIds: source ? [source] : d.source_ids }} title={release}
              statement={[release,placeName(core,m.iso3),diseaseName(core,m.disease),moverText(m,meta)].join(' · ')}
              rows={() => [{...moverRow(core,m,d),record_id:['briefing',m.skey,m.iso3,m.period].join('/')}]} />
          </li>
        ); })}</ul>
      ) : <Empty>{t(d.movers.some((m: any) => core.seriesByKey[m.skey]?.period_type === 'Y') ? 'briefing.moversWithdrawn' : 'briefing.noneMovers')}</Empty>}
      {d.movers_total !== undefined && d.movers_total !== null && d.movers_rule && <p class="small muted" data-testid="movers-rule">{t('movers.rule', { shown: Math.min(movers.length, 8), total: num(d.movers_total), pct: d.movers_rule.min_change_pct, min: d.movers_rule.min_value, fall: d.movers_rule.min_fall ?? d.movers_rule.min_value })}</p>}
      <HowToRead><p>{t('changes.moversCaveat')}</p><p>{t('briefing.moversNote')}</p></HowToRead>

      <h2>{t('briefing.alsoTitle')}</h2>
      <ul class="brieflist">
        <li>{t('briefing.status', { n: d.status_changes.length })}</li>
        <li>{t('briefing.flags', { n: flagged })} <a href={href(route, 'methodology') + '#flags'}>{t('flags.method')}</a></li>
      </ul>
      <p><a href={href(route, 'changes', { week: d.week })}>{t('briefing.fullList')}</a></p>

      <section class="briefmeta">
        <h2>{t('briefing.citeTitle')}</h2>
        <p>{t('briefing.cite', { site: SITE.name, n: wt.n, year: wt.year, from: date(d.from, 'long'), to: date(d.to, 'long') })} <span class="nowrap">{permalink}</span></p>
        <h2>{t('briefing.archive')}</h2>
        <ul class="weeks">{weeks.slice().reverse().map((x) => <li key={x}><a href={href(route, 'briefing/' + x)} aria-current={x === d.week ? 'page' : undefined}>{t('briefing.weekLabel', weekTitle(x))}</a></li>)}</ul>
      </section>
    </article>
  );
}
