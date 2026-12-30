/** A chart with everything the spec requires around it: source chip, "what this means", incomplete-period note,
 *  comparability warning, transform panel, table alternative, and export / embed / cite / copy-as-code actions. */
import { useMemo, useRef, useState } from 'preact/hooks';
import { SITE, absoluteUrl, href, setParams } from '../lib/app';
import { chartNumber, chartSeries, rateFields } from '../lib/rates';
import { codeFor, type ViewSpec } from '../lib/codegen';
import { altText, caption, copyText, exportBundle, exportChartPack, exportImage, imageMeta, seriesRows, serializeSvg } from '../lib/exporters';
import { CiteButton } from './Cite';
import { DetailToggle, HowToRead } from './Layout';
import { date, num, periodLabel, smart, t, snapLabel } from '../lib/i18n';
import { provBlock, suggestedCitation, type Prov } from '../lib/prov';
import { activeTransformKeys, applyTransforms, cumulative, gapsInside, transformsFromParam, transformsToParam, yearOverYear, type SeriesData, type TransformState } from '../lib/transforms';
import { Chart, PALETTE } from './Chart';
import { Dialog, SourceChip, useApp } from './SourceChip';
import { startTour } from './Tour';

export interface ChartCardProps {
  id: string;
  title: string;
  series: SeriesData[];
  prov: Prov;
  means?: string;
  yLabel?: string;
  disease?: string;
  embed?: { kind: string; params: Record<string, string> };
  marks?: { x: string; label: string }[];
  tours?: string[];
  defaultTransforms?: string;
  onRestrictComparable?: () => void;
  onBrush?: (from: string, to: string) => void;
  learnLink?: boolean;
  heading?: 'h2' | 'h3';
}

type View = 'line' | 'bars' | 'yoy' | 'heat' | 'table';

export function comparabilityIssues(series: SeriesData[], seriesByKey: Record<string, any>): { defs: string[]; sources: string[]; incomplete: boolean } {
  const metas = series.map((s) => (s.skey ? seriesByKey[s.skey] : null)).filter(Boolean);
  const defs = Array.from(new Set(metas.map((m: any) => m.case_definition)));
  const sources = Array.from(new Set(metas.map((m: any) => m.source_id)));
  const incomplete = series.some((s) => s.incompleteFrom && s.p.some((p) => p >= s.incompleteFrom!));
  return { defs, sources, incomplete };
}

export function ChartCard(props: ChartCardProps) {
  const { core, route } = useApp();
  const analyst = route.mode === 'analyst';
  const pkey = 'tf_' + props.id;
  // laboratory detections are not a count of people ill: no rate per person, also when a saved link asks for one
  const noRate = props.series.some((s) => ['detections','specimens_processed'].includes(core.seriesByKey[s.skey ?? '']?.metric));
  const tr = useMemo<TransformState>(() => { const x = transformsFromParam(route.params.get(pkey) ?? props.defaultTransforms ?? ''); return noRate ? { ...x, perCapita: false } : x; }, [route.params.get(pkey), props.defaultTransforms, noRate]);
  const setTr = (patch: Partial<TransformState>) => setParams({ [pkey]: transformsToParam({ ...tr, ...patch }) || (props.defaultTransforms ? 'none' : null) });
  const [view, setView] = useState<View>('line');
  const [one, setOne] = useState('');   // views that show one series at a time: which one
  const [dialog, setDialog] = useState<null | 'embed' | 'code' | 'api'>(null);
  const [lang, setLang] = useState<'python' | 'r' | 'sql'>('python');
  const [copied, setCopied] = useState('');
  const svgRef = useRef<SVGSVGElement | null>(null);
  const H = props.heading ?? 'h2';

  const shown = useMemo(() => props.series.map(s => chartSeries(core, s, tr, props.prov.snapshotId)),
    [props.series, tr, core, props.prov.snapshotId]);
  const basis = tr.perCapita ? shown.filter(s => s.population).map(s => s.label).join(', ') : '';
  const keys = activeTransformKeys(tr);
  const prov: Prov = useMemo(() => ({ ...props.prov, ...(basis ? { title: props.prov.title + ' · ' + basis, sourceIds: [...new Set([...props.prov.sourceIds, 'worldbank'])] } : {}), transforms: keys.filter((k) => k !== 'log'), origin: keys.some((k) => k !== 'log' && k !== 'excludeIncomplete') && props.prov.origin === 'source-reported' ? 'site-derived' : props.prov.origin }), [props.prov, keys.join(), basis]);
  const subtitle = keys.length ? keys.map((k) => t('transform.' + k, { n: tr.rolling }) + (k === 'perCapita' && basis ? ' · ' + basis : '')).join(' · ') : t('transform.none');
  const issues = comparabilityIssues(props.series, core.seriesByKey);
  const mixedDefs = issues.defs.length > 1;
  const mixedSources = issues.sources.length > 1 && props.series.length > 1;
  const ptype = props.series[0]?.ptype ?? 'W';
  const canPerCapita = !noRate && props.series.some((s) => s.population);
  const at = Math.max(0, shown.findIndex((s) => s.id === one));
  const first = shown[at];
  // A running total starts again every year in the view that compares years.
  const forYears = first && tr.cumulative ? chartSeries(core, props.series[at], { ...tr, cumulative: false, rebase: false, align: false }, prov.snapshotId) : first;
  const gaps = tr.cumulative ? shown.reduce((a, s) => a + gapsInside(s.v), 0) : 0;
  const metrics = new Set(props.series.map((s) => core.seriesByKey[s.skey ?? '']?.metric));
  const unit = props.yLabel ?? (metrics.size === 1 && [...metrics][0] ? t('metric.' + [...metrics][0]) : undefined);
  const years = [...new Set(shown.filter(s => s.population).map(s => rateFields(core, s, prov.snapshotId).population_year ?? '–'))];
  const axis = tr.rebase ? t('transform.rebase') : tr.perCapita ? t('transform.perCapita') + (years.length ? ' · ' + years.join('/') : '') : unit;
  // Annual series can be a year or two behind. People read titles, and screenshots drop captions, so the year goes in the title.
  const lastP = ptype === 'Y' ? props.series.flatMap((x) => x.p).sort().pop() : undefined;
  const title = lastP ? t('age.titleLatest', { title: props.title, year: lastP.slice(0, 4) }) : props.title;

  const spec = (): ViewSpec | null => {
    if (!props.disease) return null;
    const items = props.series.filter((s) => s.skey && s.iso3).map((s) => ({ seriesId: `${s.skey}.${s.iso3}`, label: s.label, population: rateFields(core, s, prov.snapshotId).population, populationYear: rateFields(core,s,prov.snapshotId).population_year, incompleteFrom: s.incompleteFrom }));
    if (!items.length) return null;
    return { disease: props.disease, ptype, snapshot: prov.snapshotId, base: absoluteUrl(SITE.dataPath), items, transforms: tr, viewUrl: absoluteUrl(window.location.pathname + window.location.search), sources: prov.sourceIds.map((s) => core.sources[s]?.short_name ?? s) };
  };
  const embedUrl = () => {
    if (!props.embed) return '';
    const q = new URLSearchParams({ ...props.embed.params });
    if (transformsToParam(tr)) q.set('tf', transformsToParam(tr));
    if (analyst) q.set('mode', 'analyst');
    q.set('snapshot', prov.snapshotId);
    return absoluteUrl(`/embed/${route.locale}/${props.embed.kind}?${q.toString()}`);
  };
  const flash = (k: string) => { setCopied(k); setTimeout(() => setCopied(''), 1800); };
  // On screen a chart is as wide as its place on the page; a downloaded image always has the same width.
  const [printing, setPrinting] = useState(false);
  const atPrintWidth = async () => {
    setPrinting(true); await new Promise((r) => setTimeout(r, 60));
    const out = serializeSvg(svgRef.current!); setPrinting(false); return out;
  };
  const imgTitle = (view === 'yoy' || view === 'heat') && shown.length > 1 && first ? `${title}, ${first.label}` : title;
  const doImage = async (kind: 'svg' | 'png') => {
    if (!svgRef.current) { setView('line'); return; }
    const inner = await atPrintWidth();
    const cap = caption(core, prov, imgTitle, subtitle);
    await exportImage(kind, inner, imageMeta(core, prov, imgTitle, subtitle), imgTitle, provBlock(core, prov), cap, altText(shown, title));
  };

  const doPack = async () => {
    if (!svgRef.current) { setView('line'); return; }
    const esc = (x: string) => (/[",\n]/.test(x) ? '"' + x.replace(/"/g, '""') + '"' : x);
    const rows = ['series,period,value,likely_incomplete,sources,data_as_of,snapshot_id,population,population_year,rate_basis,population_snapshot'];
    for (const s of shown) {
      const ref = tr.perCapita ? rateFields(core, s, prov.snapshotId) : null;
      s.p.forEach((p, i) => rows.push([esc(s.label), p, s.v[i] ?? '', s.incompleteFrom && p >= s.incompleteFrom ? 'yes' : 'no',
        esc(prov.sourceIds.join(';')), prov.asOf ?? '', prov.snapshotId, ref?.population, ref?.population_year,
        ref?.rate_basis, ref?.population_snapshot].join(',')));
    }
    await exportChartPack(await atPrintWidth(), imageMeta(core, prov, imgTitle, subtitle), imgTitle, provBlock(core, prov), caption(core, prov, imgTitle, subtitle), altText(shown, title), rows.join('\n') + '\n');
  };

  return (
    <section class="card" id={props.id} data-chart-card>
      <header>
        <div>
          <H>{title}</H>
          <p class="sub" data-testid="chart-subtitle">{subtitle}</p>
        </div>
        <SourceChip prov={prov} />
      </header>

      {tr.perCapita && shown.some(s => !s.population) && <p role="note">{t('rate.unavailable')}</p>}
      {(mixedDefs || mixedSources) && (
        <div class="notice warn" role="note" data-testid="comparability-warning">
          {mixedDefs && <div>{t('warn.mixedDefinitions', { defs: issues.defs.map((d) => t('def.' + d)).join(', ') })}</div>}
          {mixedSources && <div>{t('warn.mixedSources', { sources: issues.sources.map((s) => core.sources[s]?.short_name ?? s).join(', ') })}</div>}
          {props.onRestrictComparable && <button type="button" class="btn small" onClick={props.onRestrictComparable}>{t('warn.restrict')}</button>}
        </div>
      )}

      <div class="tools" role="group" aria-label={t('chart.viewOptions')}>
        <span class="seg" role="group" aria-label={t('chart.view')}>
          {(['line', 'bars', ...(ptype !== 'Y' ? ['yoy', 'heat'] : []), 'table'] as View[]).filter((v) => analyst || v === 'line' || v === 'table' || v === 'yoy').map((v) => (
            <button key={v} type="button" aria-pressed={view === v} onClick={() => setView(v)}>{t('view.' + v)}</button>
          ))}
        </span>
        {(canPerCapita || tr.perCapita) && <label><input type="checkbox" checked={tr.perCapita} onChange={(e) => setTr({ perCapita: (e.target as HTMLInputElement).checked })} /> {t('transform.perCapita')}</label>}
        <label><input type="checkbox" checked={tr.cumulative} onChange={(e) => setTr({ cumulative: (e.target as HTMLInputElement).checked })} /> {t('transform.cumulative')}</label>
        {analyst && (
          <>
            <label>{t('transform.rollingLabel')} <select value={String(tr.rolling)} onChange={(e) => setTr({ rolling: parseInt((e.target as HTMLSelectElement).value, 10) })}>
              {[0, 3, 4, 7, 12].map((n) => <option key={n} value={String(n)}>{n ? t('transform.rollingN', { n }) : t('transform.off')}</option>)}
            </select></label>
            <label><input type="checkbox" checked={tr.log} onChange={(e) => setTr({ log: (e.target as HTMLInputElement).checked })} /> {t('transform.log')}</label>
            <label><input type="checkbox" checked={tr.rebase} onChange={(e) => setTr({ rebase: (e.target as HTMLInputElement).checked })} /> {t('transform.rebase')}</label>
            <label><input type="checkbox" checked={tr.align} onChange={(e) => setTr({ align: (e.target as HTMLInputElement).checked })} /> {t('transform.align')}</label>
          </>
        )}
        {issues.incomplete && <label><input type="checkbox" checked={tr.excludeIncomplete} onChange={(e) => setTr({ excludeIncomplete: (e.target as HTMLInputElement).checked })} /> {t('transform.excludeIncomplete')}</label>}
      </div>

      {(view === 'line' || view === 'bars') && (
        <Chart series={shown} xMode={tr.align ? 'index' : 'time'} log={tr.log} yLabel={axis} xLabel={tr.align ? t('chart.sinceFirst') : undefined}
          ariaLabel={altText(shown, title)} svgRef={svgRef} marks={tr.align ? undefined : props.marks} onBrush={tr.align ? undefined : props.onBrush} bars={view === 'bars'} printing={printing} />
      )}
      {(view === 'yoy' || view === 'heat') && shown.length > 1 && (
        <p class="small"><label>{t('chart.oneSeries')} <select value={first?.id} onChange={(e) => setOne((e.target as HTMLSelectElement).value)} data-testid="one-series">{shown.map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}</select></label></p>
      )}
      {view === 'yoy' && first && <YearOverYear s={forYears!} title={shown.length > 1 ? `${title}, ${first.label}` : title} cumulative={tr.cumulative} yLabel={axis} svgRef={svgRef} printing={printing} />}
      {view === 'heat' && first && <CalendarHeat s={first} title={title} svgRef={svgRef} />}
      {view === 'table' && <SeriesTable series={shown} />}

      {gaps > 0 && view !== 'heat' && <p class="small muted" data-testid="gaps-note">{t('chart.gapsNotCounted', { n: gaps })}</p>}
      {issues.incomplete && !tr.excludeIncomplete && (
        <p class="small muted" data-testid="incomplete-note"><span class="badge inc">{t('chart.incompleteShort')}</span> {t('chart.incompleteNote')}{' '}
          {props.learnLink !== false && <a href={href(route, 'learn/lesson/reporting-lag')}>{t('chart.whyLow')}</a>}</p>
      )}
      {(props.means || !!props.tours?.length) && (
        <HowToRead>{props.means && <p>{props.means}</p>}
          {!!props.tours?.length && <ul class="plainlist">{props.tours.map((id) => <li key={id}><button type="button" class="linklike" onClick={() => startTour(id, props.id)}>{t('tour.' + id + '.title')}</button></li>)}</ul>}
        </HowToRead>
      )}

      <div class="btnrow" role="group" aria-label={t('chart.actions')}>
        <button type="button" class="btn small" onClick={() => doImage('png')}>{t('action.png')}</button>
        <button type="button" class="btn small" onClick={() => doImage('svg')}>{t('action.svg')}</button>
        <CiteButton rows={() => seriesRows(core, shown.filter(s => !s.userSupplied), prov).map(row => ({
          ...row, transform_params: transformsToParam({...tr,log:false}), input_id:row.record_id,
          denominator:row.population, method_version:row.transforms ? '1' : null
        }))} unit={axis} prov={prov} title={title} subtitle={keys.length ? subtitle : undefined} />
        <button type="button" class="btn small" onClick={doPack} data-testid="chart-pack">{t('action.chartPack')}</button>
        {props.embed && <button type="button" class="btn small" onClick={() => setDialog('embed')}>{t('action.embed')}</button>}
        {analyst && (
          <>
            <button type="button" class="btn small" onClick={() => exportBundle(core, prov, seriesRows(core, shown.filter((s) => !s.userSupplied), prov), 'csv', title)}>{t('action.downloadCsv')}</button>
            <button type="button" class="btn small" onClick={() => exportBundle(core, prov, seriesRows(core, shown.filter((s) => !s.userSupplied), prov), 'json', title)}>{t('action.downloadJson')}</button>
            <button type="button" class="btn small" onClick={async () => { await copyText(suggestedCitation(core, prov)); flash('cite'); }}>{copied === 'cite' ? t('action.copied') : t('action.copyCitation')}</button>
            <button type="button" class="btn small" onClick={() => setDialog('api')}>{t('action.apiLink')}</button>
            {spec() && <button type="button" class="btn small" onClick={() => setDialog('code')}>{t('action.copyCode')}</button>}
            {props.disease && <a class="btn small" href={href(route, 'explorer', { d: props.disease, c: props.series.map((s) => s.iso3).filter(Boolean).join(',') })}>{t('action.openExplorer')}</a>}
          </>
        )}
      </div>

      {dialog === 'embed' && (
        <Dialog title={t('embed.title')} onClose={() => setDialog(null)} modal>
          <p>{t('embed.intro')}</p>
          <pre data-testid="embed-snippet">{`<iframe src="${embedUrl()}" title="${title.replace(/"/g, '&quot;')}" width="100%" height="520" style="border:1px solid #d3d6da;" loading="lazy" referrerpolicy="no-referrer"></iframe>`}</pre>
          <button type="button" class="btn" onClick={async () => { await copyText(`<iframe src="${embedUrl()}" title="${title.replace(/"/g, '&quot;')}" width="100%" height="520" style="border:1px solid #d3d6da;" loading="lazy" referrerpolicy="no-referrer"></iframe>`); flash('embed'); }}>{copied === 'embed' ? t('action.copied') : t('action.copy')}</button>
          <p class="small muted">{t('embed.pinned', { snapshot: snapLabel(prov.snapshotId) })}</p>
          <p class="small muted">{t('embed.privacy')}</p>
        </Dialog>
      )}
      {dialog === 'api' && (
        <Dialog title={t('action.apiLink')} onClose={() => setDialog(null)} modal>
          <p>{t('api.intro')}</p>
          <ul class="list small">
            {props.series.filter((s) => s.skey && s.iso3 && props.disease).map((s) => (
              <li key={s.id}>{s.label}: <a href={`${SITE.dataPath}/ts/${props.disease}/${s.iso3}.json`}><code>{SITE.dataPath}/ts/{props.disease}/{s.iso3}.json</code></a> · <a href={`${SITE.dataPath}/lineage/${props.disease}/${s.iso3}.json`}>{t('trace.lineageFile')}</a><br /><code>{s.skey}</code></li>
            ))}
            <li><a href={`${SITE.dataPath}/sources.json`}><code>{SITE.dataPath}/sources.json</code></a></li>
            <li><a href={`${SITE.dataPath}/snapshots/${prov.snapshotId}.json`}><code>{SITE.dataPath}/snapshots/{prov.snapshotId}.json</code></a></li>
          </ul>
        </Dialog>
      )}
      {dialog === 'code' && spec() && (
        <Dialog title={t('action.copyCode')} onClose={() => setDialog(null)} modal>
          <p>{t('code.intro', { snapshot: prov.snapshotId })}</p>
          <div class="tabs" role="tablist">
            {(['python', 'r', 'sql'] as const).map((l) => <button key={l} type="button" role="tab" aria-selected={lang === l} onClick={() => setLang(l)}>{l === 'python' ? 'Python (pandas)' : l === 'r' ? 'R (tidyverse)' : 'SQL (DuckDB)'}</button>)}
          </div>
          <pre data-testid="code-snippet">{codeFor(lang, spec()!)}</pre>
          <div class="btnrow">
            <button type="button" class="btn" onClick={async () => { await copyText(codeFor(lang, spec()!)); flash('code'); }}>{copied === 'code' ? t('action.copied') : t('action.copy')}</button>
            {lang === 'sql' && <a class="btn" href={href(route, 'workbench/sql', { q: codeFor('sql', spec()!) })}>{t('code.openSql')}</a>}
          </div>
        </Dialog>
      )}
    </section>
  );
}

export function SeriesTable({ series, maxRows = 400 }: { series: SeriesData[]; maxRows?: number }) {
  const periods = Array.from(new Set(series.flatMap((s) => s.p))).sort().reverse();
  const look = series.map((s) => new Map(s.p.map((p, i) => [p, s.v[i]])));
  const ptype = series[0]?.ptype ?? 'W';
  const counts = series.length === 1 && series[0].n ? new Map(series[0].p.map((p, i) => [p, series[0].n![i]])) : null;
  return (
    <div class="tablewrap" tabIndex={0} role="region" aria-label={t('table.label')}>
      <table class="data">
        <thead><tr><th scope="col">{t('table.period')}</th>{series.map((s) => <th scope="col" class="n" key={s.id}>{s.label}</th>)}{counts && <th scope="col" class="n">{t('chart.countriesReporting')}</th>}</tr></thead>
        <tbody>
          {periods.slice(0, maxRows).map((p) => {
            const inc = series.some((s) => s.incompleteFrom && p >= s.incompleteFrom);
            return (
              <tr key={p} class={inc ? 'inc' : undefined}>
                <th scope="row">{/^\d{4}-\d{2}-\d{2}$/.test(p) ? periodLabel(p, ptype) : p}{inc && <> <span class="badge inc">{t('chart.incompleteShort')}</span></>}</th>
                {look.map((m, i) => <td class="n" key={i}>{m.has(p) && m.get(p) !== null ? chartNumber(series[i],m.get(p) as number) : <span class="muted">{t('chart.noData')}</span>}</td>)}
                {counts && <td class="n">{counts.has(p) ? num(counts.get(p) as number) : '–'}</td>}
              </tr>
            );
          })}
        </tbody>
      </table>
      {periods.length > maxRows && <p class="small muted">{t('table.truncated', { n: maxRows, total: periods.length })}</p>}
    </div>
  );
}

function YearOverYear({ s, title, cumulative: running, yLabel, svgRef, printing }: { s: SeriesData; title: string; cumulative?: boolean; yLabel?: string; svgRef?: { current: SVGSVGElement | null }; printing?: boolean }) {
  const years = yearOverYear(s.p, s.v, s.ptype).slice(-6);
  const inc = s.incompleteFrom ? yearOverYear([s.incompleteFrom], [null], s.ptype)[0] : null;   // the first incomplete week or month, as year and number
  const series: SeriesData[] = years.map((y, i) => ({ id: String(y.year), label: String(y.year), p: y.x.map(String), v: running ? cumulative(y.v) : y.v, ptype: s.ptype, incompleteAt: !inc || y.year < inc.year ? undefined : y.year > inc.year ? 0 : inc.x[0], color: i === years.length - 1 ? '#1b1b1b' : PALETTE[i % PALETTE.length] }));
  return <Chart series={series} xMode="index" xLabel={s.ptype === 'M' ? t('chart.monthOfYear') : t('chart.weekOfYear')} ariaLabel={`${title}: ${t('view.yoy')}`} yLabel={yLabel} svgRef={svgRef} printing={printing} />;
}

const RAMP = ['#ffffcc', '#c7e9b4', '#7fcdbb', '#41b6c4', '#1d91c0', '#225ea8', '#0c2c84'];
function CalendarHeat({ s, title, svgRef }: { s: SeriesData; title: string; svgRef?: { current: SVGSVGElement | null } }) {
  const years = yearOverYear(s.p, s.v, s.ptype).slice(-8);
  const max = Math.max(1, ...years.flatMap((y) => y.v.filter((x): x is number => x !== null)));
  const cols = s.ptype === 'M' ? 12 : 53;
  const cw = s.ptype === 'M' ? 44 : 12; const ch = 18; const L = 44;
  const W = L + cols * cw + 8; const H = years.length * ch + 26;
  return (
    <div class="chart" style={{ overflowX: 'auto' }}>
      <svg ref={svgRef as any} viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`${title}: ${t('view.heat')}`} style={{ minWidth: '560px' }} font-family="system-ui, sans-serif">
        <defs><pattern id="uo-miss" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="5" height="5" fill="#f4f4f4" /><line x1="0" y1="0" x2="0" y2="5" stroke="#d2d2d2" stroke-width="1.5" /></pattern></defs>
        <rect width={W} height={H} fill="#fff" />
        {years.map((y, r) => (
          <g key={y.year}>
            <text x={L - 6} y={r * ch + 13} text-anchor="end" font-size="11" fill="#4b4f54">{y.year}</text>
            {Array.from({ length: cols }, (_, c) => {
              const i = y.x.indexOf(c + 1); const v = i >= 0 ? y.v[i] : null;
              const fill = v === null ? 'url(#uo-miss)' : RAMP[Math.min(RAMP.length - 1, Math.floor((Math.sqrt(v) / Math.sqrt(max)) * (RAMP.length - 0.001)))];
              return <rect key={c} x={L + c * cw} y={r * ch} width={cw - 1} height={ch - 1} fill={fill}><title>{`${s.label} · ${y.year} · ${c + 1}: ${v === null ? t('chart.noData') : num(v)}`}</title></rect>;
            })}
          </g>
        ))}
        <text x={L} y={H - 6} font-size="11" fill="#4b4f54">{s.ptype === 'M' ? t('chart.monthOfYear') : t('chart.weekOfYear')} → · {t('chart.heatScale', { max: num(max) })}</text>
      </svg>
    </div>
  );
}

export function AsOfLine({ prov }: { prov: Prov }) {
  return <span class="small muted">{t('chip.asOf', { date: date(prov.asOf) })}</span>;
}
