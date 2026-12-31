import { chartNumber } from '../lib/rates';
/** Lightweight SVG line chart. All styling is inline so the SVG exports cleanly.
 *
 * Honest-uncertainty rules built in: missing periods are gaps (never zero), the "likely incomplete" region is
 * hatched and de-emphasised, and simulated or user-supplied series are dashed and labelled.
 */
import { scaleLinear, scaleLog } from 'd3-scale';
import { CHART, FONT } from '../lib/theme';
import { line as d3line } from 'd3-shape';
import { useLayoutEffect, useMemo, useRef, useState } from 'preact/hooks';
import { num, periodLabel, smart, t } from '../lib/i18n';
import type { SeriesData } from '../lib/transforms';
import type { KeyEntry } from '../lib/exporters';

export const PALETTE = ['#0072B2', '#E69F00', '#009E73', '#CC79A7', '#56B4E9', '#7a5c00', '#3b3b3b', '#8c6bb1'];
/** From the fifth line on, lines also differ by their pattern: some of the colours are hard to tell apart for people with a
 *  colour-vision deficiency, and colours repeat after eight lines. */
const PATTERNS = [undefined, '9 3 2 3', '9 3 2 3 2 3'];
export const patternFor = (i: number): string | undefined => (i < 4 ? undefined : PATTERNS[1 + (Math.floor(i / 4) - 1) % 2]);
export const SIM_PALETTE = ['#6a3d9a', '#b15928', '#1b7c8c', '#a6761d', '#7570b3', '#666666'];


export interface ChartProps {
  series: SeriesData[];
  /** 'time' = calendar axis; 'index' = periods/days since start (aligned outbreaks, simulations). */
  xMode?: 'time' | 'index';
  log?: boolean;
  height?: number;
  yLabel?: string;
  xLabel?: string;
  ariaLabel: string;
  svgRef?: { current: SVGSVGElement | null };
  marks?: { x: string | number; label: string }[];
  /** Horizontal reference line (e.g. a capacity line in a challenge). */
  hline?: { y: number; label: string };
  /** Shaded bands (e.g. intervention windows), in x units. */
  bands?: { x0: number | string; x1: number | string; label: string }[];
  /** Interval ribbons for ensembles: series id -> lower/upper. */
  ribbons?: { id: string; lo: (number | null)[]; hi: (number | null)[] }[];
  simulated?: boolean;
  onBrush?: (from: string, to: string) => void;
  compact?: boolean;
  /** Epi-curve style: one bar per period. */
  bars?: boolean;
  /** Fixed axis limits, so several small charts can share one scale (time mode: ISO dates). */
  domain?: { x0?: string; x1?: string; y1?: number };
  /** Draw at the fixed width of downloaded images. */
  printing?: boolean;
}
/** Width of downloaded images, and of a chart before its place on the page is known. */
export const PRINT_WIDTH = 760;

const ms = (p: string) => Date.parse(p + 'T00:00:00Z');

export function Chart(props: ChartProps) {
  const { series, log, yLabel, xLabel, ariaLabel, marks, hline, bands, ribbons, compact } = props;
  const xMode = props.xMode ?? 'time';
  const [hover, setHover] = useState<number | null>(null);
  const [brush, setBrush] = useState<[number, number] | null>(null);
  const wrap = useRef<HTMLDivElement>(null);
  const [room, setRoom] = useState(PRINT_WIDTH);
  useLayoutEffect(() => {
    const el = wrap.current; if (!el || typeof ResizeObserver === 'undefined') return;
    const fit = () => { const w = Math.round(el.clientWidth - parseFloat(getComputedStyle(el).paddingLeft || '0') * 2); if (w > 0) setRoom(Math.max(260, w)); };
    fit(); const o = new ResizeObserver(fit); o.observe(el); return () => o.disconnect();
  }, []);
  const W = props.printing ? PRINT_WIDTH : room;
  const H = (props.height ?? (compact ? 220 : Math.round(Math.min(420, Math.max(280, W * 0.42))))) + (!compact && xMode === 'time' && series.length === 1 && series[0].n?.length === series[0].p.length ? 66 : 0);
  // room at the left for the longest number on the axis; the unit is written above the axis, not along it
  const top = Math.max(1, hline?.y ?? 0, props.domain?.y1 ?? 0, ...series.map((s) => s.v.reduce<number>((a, v) => (v !== null && v > a ? v : a), 0)));
  // Under a world total: how many places reported each period, on the same time axis. A total also falls when places stop reporting.
  const counts = !compact && xMode === 'time' && series.length === 1 && series[0].n?.length === series[0].p.length ? series[0].n : undefined;
  const STRIP = counts ? 66 : 0;
  const M = { t: yLabel ? 32 : 14, r: 16, b: (xLabel ? 46 : 32) + STRIP, l: Math.max(38, 14 + smart(Math.ceil(top)).length * 7.5) };

  const model = useMemo(() => {
    const xs = (s: SeriesData) => (xMode === 'time' ? s.p.map(ms) : s.p.map((p, i) => (isNaN(Number(p)) ? i : Number(p))));
    let x0 = Infinity; let x1 = -Infinity; let y1 = -Infinity; let ymin = Infinity;
    const data = series.map((s, si) => {
      const x = xs(s);
      for (let i = 0; i < x.length; i++) {
        const v = s.v[i];
        if (x[i] < x0) x0 = x[i];
        if (x[i] > x1) x1 = x[i];
        if (v !== null && Number.isFinite(v)) { if (v > y1) y1 = v; if (v > 0 && v < ymin) ymin = v; }
      }
      const dash = s.simulated || s.dashed ? '7 4' : s.userSupplied ? '2 3' : s.color ? undefined : patternFor(si);
      return { s, x, dash, color: s.color ?? (s.simulated ? SIM_PALETTE : PALETTE)[si % 8 % (s.simulated ? SIM_PALETTE.length : PALETTE.length)] };
    });
    for (const r of ribbons ?? []) for (const v of r.hi) if (v !== null && v > y1) y1 = v;
    if (hline && hline.y > y1) y1 = hline.y;
    if (!Number.isFinite(x0)) { x0 = 0; x1 = 1; }
    const dom = props.domain;
    if (dom?.x0 && xMode === 'time') x0 = ms(dom.x0);
    if (dom?.x1 && xMode === 'time') x1 = ms(dom.x1);
    if (dom?.y1 && dom.y1 > 0) y1 = dom.y1;
    if (!Number.isFinite(y1) || y1 <= 0) y1 = 1;
    if (x0 === x1) x1 = x0 + 1;
    const sx = scaleLinear().domain([x0, x1]).range([M.l, W - M.r]);
    const useLog = !!log && Number.isFinite(ymin);
    const sy = useLog ? scaleLog().domain([Math.max(ymin * 0.8, 1e-6), y1 * 1.15]).range([H - M.b, M.t]).clamp(true)
      : scaleLinear().domain([0, y1 * 1.08]).range([H - M.b, M.t]).nice();
    return { data, sx, sy, x0, x1, useLog };
  }, [series, xMode, log, H, W, M.l, M.t, ribbons, hline?.y, props.domain?.x0, props.domain?.x1, props.domain?.y1]);

  const { data, sx, sy, useLog } = model;
  // Is this value from a period that is still being reported? On a week-of-year axis the start is given as a week number.
  const isInc = (s: SeriesData, x: number, p: string) => (xMode === 'time' ? !!s.incompleteFrom && p >= s.incompleteFrom : s.incompleteAt !== undefined && x >= s.incompleteAt);
  // axis numbers that would touch the one below are left out (a logarithmic axis is crowded near each power of ten)
  // powers of ten are placed first, so that they are the ones that stay
  const isTen = (v: number) => Math.abs(Math.log10(v) - Math.round(Math.log10(v))) < 1e-9;
  const yTicks = ((sy as any).ticks(useLog ? 4 : 5) as number[]).sort((a, b) => (useLog ? Number(isTen(b)) - Number(isTen(a)) : 0) || a - b)
    .reduce<number[]>((kept, v) => (kept.some((k) => Math.abs(sy(k) - sy(v)) < 18) ? kept : [...kept, v]), []).sort((a, b) => a - b);
  // the warning on a simulation is never cut off: on a narrow chart it takes two lines
  const warning = props.simulated ? t('sim.watermarkShort') : '';
  const watermark = warning.length * 8.6 > W - M.l - M.r ? warning.split(' · ') : [warning];
  const wmSize = Math.min(CHART.text, (W - M.l - M.r - 8) / (Math.max(1, ...watermark.map((x) => x.length)) * 0.76));
  const xTicks = useMemo(() => {
    if (xMode === 'index') return sx.ticks(Math.max(3, Math.min(8, Math.floor(W / 90)))).map((v) => ({ v, label: num(v) }));
    const span = model.x1 - model.x0; const day = 86400000;
    const out: { v: number; label: string }[] = [];
    const d = new Date(model.x0);
    if (span > 5 * 366 * day) {
      const step = span > 25 * 366 * day ? 5 : span > 12 * 366 * day ? 2 : 1;
      for (let y = d.getUTCFullYear() + 1; ; y++) { const v = Date.UTC(y, 0, 1); if (v > model.x1) break; if (y % step === 0) out.push({ v, label: String(y) }); }
    } else {
      const stepM = span > 3 * 366 * day ? 6 : span > 366 * day ? 3 : span > 180 * day ? 2 : 1;
      const c = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 1));
      while (c.getTime() <= model.x1) {
        if (c.getUTCMonth() % stepM === 0) out.push({ v: c.getTime(), label: new Intl.DateTimeFormat(document.documentElement.lang || 'en', { month: 'short', year: '2-digit', timeZone: 'UTC' }).format(c) });
        c.setUTCMonth(c.getUTCMonth() + 1);
      }
    }
    // on a narrow screen labels are thinned out until they no longer touch
    const max = Math.max(2, Math.floor((W - M.l - M.r) / 58)); const every = Math.ceil(out.length / max);
    return out.filter((_, i) => i % every === 0);
  }, [model.x0, model.x1, xMode, W]);

  // incomplete region: from the earliest incomplete period among the series to the right edge
  const incX = xMode === 'time' ? series.map((s) => s.incompleteFrom).filter((x): x is string => !!x && s_has(series, x)).sort()[0] : undefined;
  const incPx = incX ? Math.max(M.l, sx(ms(incX) - 3.5 * 86400000)) : null;

  const longest = data.reduce((a, b) => (b.x.length > a.x.length ? b : a), data[0] ?? { x: [] as number[], s: null as any, color: '', dash: undefined });
  const idxAt = (clientX: number): number | null => {
    const el = wrap.current?.querySelector('svg'); if (!el || !longest.x.length) return null;
    const r = el.getBoundingClientRect();
    const xv = sx.invert(((clientX - r.left) / r.width) * W);
    let best = 0; let bd = Infinity;
    longest.x.forEach((x, i) => { const dd = Math.abs(x - xv); if (dd < bd) { bd = dd; best = i; } });
    return best;
  };
  const hx = hover !== null && longest.x[hover] !== undefined ? longest.x[hover] : null;
  const tipRows = hx === null ? [] : data.map((d) => {
    let j = -1; let bd = Infinity;
    d.x.forEach((x, i) => { const dd = Math.abs(x - hx); if (dd < bd) { bd = dd; j = i; } });
    const tol = xMode === 'time' ? 16 * 86400000 : 0.51;
    return { d, v: j >= 0 && bd <= tol ? d.s.v[j] : null, n: j >= 0 && bd <= tol ? d.s.n?.[j] : undefined, inc: j >= 0 && isInc(d.s, d.x[j], d.s.p[j]) };
  });
  const xText = hx === null ? '' : xMode === 'time' ? periodLabel(new Date(hx).toISOString().slice(0, 10), longest.s?.ptype ?? 'W') : `${xLabel ?? ''} ${num(hx)}`.trim();
  const toX = (x: string | number) => (typeof x === 'number' ? sx(x) : sx(ms(x)));

  const incomplete = data.some((d) => d.x.some((x, i) => isInc(d.s, x, d.s.p[i])));
  // the key a downloaded image needs: names of the lines when there are several, and what the hatching means
  const imageKey = JSON.stringify([
    ...(data.length > 1 ? data.map((d): KeyEntry => ({ kind: props.bars ? 'box' : 'line', color: d.color, dash: d.dash, label: d.s.label })) : []),
    ...(incomplete ? [incPx !== null ? { kind: 'hatch', label: t('chart.incomplete') } as KeyEntry : { kind: 'line', color: '#6b7075', dash: '3 3', label: t('chart.incomplete') } as KeyEntry] : []),
  ]);
  const onKey = (e: KeyboardEvent) => {
    if (!longest.x.length) return;
    if (e.key === 'ArrowRight') { setHover((h) => Math.min(longest.x.length - 1, (h ?? -1) + 1)); e.preventDefault(); }
    if (e.key === 'ArrowLeft') { setHover((h) => Math.max(0, (h ?? longest.x.length) - 1)); e.preventDefault(); }
    if (e.key === 'Home') { setHover(0); e.preventDefault(); }
    if (e.key === 'End') { setHover(longest.x.length - 1); e.preventDefault(); }
    if (e.key === 'Escape') setHover(null);
  };

  // drawn once, not again for every movement of the pointer
  const drawn = useMemo(() => data.map((d) => {
          const pts = d.x.map((x, i) => ({ x, v: d.s.v[i], inc: isInc(d.s, x, d.s.p[i]) }));
          const gen = d3line<{ x: number; v: number | null }>().defined((p) => p.v !== null && Number.isFinite(p.v) && (!useLog || (p.v as number) > 0)).x((p) => sx(p.x)).y((p) => sy(p.v as number));
          const solid = pts.filter((p) => !p.inc);
          const firstInc = pts.findIndex((p) => p.inc);
          const incPts = firstInc > 0 ? pts.slice(firstInc - 1) : firstInc === 0 ? pts : [];
          if (props.bars) {
            const step = d.x.length > 1 ? Math.abs(sx(d.x[1]) - sx(d.x[0])) : 12;
            const bw = Math.max(1, (step * 0.84) / data.length);
            const off = data.indexOf(d) * bw - (bw * data.length) / 2;
            return (
              <g key={d.s.id}>
                {pts.map((p, i) => (p.v === null || !Number.isFinite(p.v) || (useLog && p.v <= 0) ? null : (
                  <rect key={i} x={sx(p.x) + off} y={sy(p.v)} width={bw} height={Math.max(0, H - M.b - sy(p.v))} fill={d.color} opacity={p.inc ? 0.4 : 0.9} stroke={p.inc ? d.color : 'none'} stroke-dasharray={p.inc ? '2 2' : undefined} />
                )))}
              </g>
            );
          }
          const dash = d.dash;
          const isolated = pts.filter((p, i) => p.v !== null && (pts[i - 1]?.v ?? null) === null && (pts[i + 1]?.v ?? null) === null);
          return (
            <g key={d.s.id}>
              <path d={gen(solid) ?? ''} fill="none" stroke={d.color} stroke-width={compact ? 1.6 : 2} stroke-dasharray={dash} stroke-linejoin="round" />
              {incPts.length > 0 && <path d={gen(incPts) ?? ''} fill="none" stroke={d.color} stroke-width="1.4" stroke-dasharray="3 3" opacity="0.55" />}
              {isolated.map((p, i) => <circle key={i} cx={sx(p.x)} cy={sy(p.v as number)} r="2.2" fill={d.color} opacity={p.inc ? 0.55 : 1} />)}
            </g>
          );
        }), [model, props.bars, compact, H, M.b, xMode]);

  return (
    <div class="chart" ref={wrap}>
      <svg ref={props.svgRef as any} viewBox={`0 0 ${W} ${H}`} role="img" aria-label={ariaLabel} {...{ tabindex: 0, 'data-key': imageKey }} onKeyDown={onKey as any}
        onPointerMove={(e) => { const i = idxAt(e.clientX); setHover(i); if (brush && i !== null) setBrush([brush[0], i]); }}
        onPointerLeave={() => { setHover(null); }}
        onPointerDown={(e) => { if (props.onBrush) { const i = idxAt(e.clientX); if (i !== null) setBrush([i, i]); } }}
        onPointerUp={() => { if (brush && props.onBrush && longest.s && brush[0] !== brush[1]) { const a = Math.min(...brush); const b = Math.max(...brush); props.onBrush(longest.s.p[a], longest.s.p[b]); } setBrush(null); }}
        font-family={FONT}>
        <defs>
          <pattern id="uo-hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="6" height="6" fill="#f2f2f2" /><line x1="0" y1="0" x2="0" y2="6" stroke="#c9c9c9" stroke-width="2" /></pattern>
        </defs>
        <rect x="0" y="0" width={W} height={H} fill={CHART.paper} />
        {yTicks.map((v) => (
          <g key={'y' + v}>
            <line x1={M.l} x2={W - M.r} y1={sy(v)} y2={sy(v)} stroke={CHART.grid} stroke-width="1" />
            <text x={M.l - 6} y={sy(v) + 4} text-anchor="end" font-size={CHART.text} fill={CHART.axis}>{smart(v)}</text>
          </g>
        ))}
        {xTicks.map((tk) => (
          <g key={'x' + tk.v}>
            <line x1={sx(tk.v)} x2={sx(tk.v)} y1={H - M.b} y2={H - M.b + 4} stroke={CHART.rule} />
            <text x={sx(tk.v)} y={H - M.b + 16} text-anchor="middle" font-size={CHART.text} fill={CHART.axis}>{tk.label}</text>
          </g>
        ))}
        <line x1={M.l} x2={W - M.r} y1={H - M.b} y2={H - M.b} stroke={CHART.rule} />
        {yLabel && <text x={2} y={15} font-size={CHART.text} fill={CHART.axis}>{yLabel}</text>}
        {xLabel && <text x={(W + M.l - M.r) / 2} y={H - 6} font-size={CHART.text} fill={CHART.axis} text-anchor="middle">{xLabel}</text>}
        {(bands ?? []).map((b, i) => (
          <g key={'b' + i}>
            <rect x={toX(b.x0)} y={M.t} width={Math.max(1, toX(b.x1) - toX(b.x0))} height={H - M.b - M.t} fill="#d9e8f5" opacity="0.55" />
            <text x={toX(b.x0) + 3} y={M.t + 11} font-size="10" fill="#27506e">{b.label}</text>
          </g>
        ))}
        {counts && (() => {
          const s = series[0]; const base = H - 12; const top = H - STRIP + 20; const most = Math.max(1, ...counts);
          const bw = Math.max(0.6, Math.min(14, (s.p.length > 1 ? Math.abs(sx(data[0].x[1]) - sx(data[0].x[0])) : 12) * 0.8));
          return (
            <g data-testid="reporting-strip">
              <text x={2} y={top - 6} font-size={CHART.text} fill={CHART.axis}>{t('chart.countriesReporting')}</text>
              {incPx !== null && incPx < W - M.r && <rect x={incPx} y={top} width={W - M.r - incPx} height={base - top} fill="url(#uo-hatch)" opacity="0.85" />}
              {counts.map((n, i) => <rect key={i} x={Math.max(M.l, sx(data[0].x[i]) - bw / 2)} y={base - (n / most) * (base - top)} width={Math.min(W - M.r, sx(data[0].x[i]) + bw / 2) - Math.max(M.l, sx(data[0].x[i]) - bw / 2)} height={(n / most) * (base - top)} fill="#5c6b8a" />)}
              <line x1={M.l} x2={W - M.r} y1={base} y2={base} stroke={CHART.rule} />
              <text x={M.l - 6} y={top + 8} text-anchor="end" font-size={CHART.text} fill={CHART.axis}>{num(most)}</text>
              <text x={M.l - 6} y={base + 3} text-anchor="end" font-size={CHART.text} fill={CHART.axis}>0</text>
            </g>
          );
        })()}
        {incPx !== null && incPx < W - M.r && (
          <g data-testid="incomplete-region">
            <rect x={incPx} y={M.t} width={W - M.r - incPx} height={H - M.b - M.t} fill="url(#uo-hatch)" opacity="0.85"><title>{t('chart.incompleteTip')}</title></rect>
            <text x={Math.min(incPx + 3, W - M.r - 4)} y={M.t + 13} font-size={CHART.text} fill="#4b4f54" text-anchor={incPx > W - 150 ? 'end' : 'start'}>{t('chart.incomplete')}</text>
          </g>
        )}
        {(ribbons ?? []).map((r) => {
          const d = data.find((x) => x.s.id === r.id); if (!d) return null;
          const up: string[] = []; const dn: string[] = [];
          d.x.forEach((x, i) => { const lo = r.lo[i]; const hi = r.hi[i]; if (lo === null || hi === null) return; up.push(`${sx(x)},${sy(Math.max(hi, useLog ? 1e-6 : 0))}`); dn.unshift(`${sx(x)},${sy(Math.max(lo, useLog ? 1e-6 : 0))}`); });
          return <polygon key={'r' + r.id} points={[...up, ...dn].join(' ')} fill={d.color} opacity="0.16" />;
        })}
        {hline && (
          <g><line x1={M.l} x2={W - M.r} y1={sy(hline.y)} y2={sy(hline.y)} stroke="#3b3b3b" stroke-width="1.5" stroke-dasharray="2 4" />
            <text x={W - M.r - 4} y={sy(hline.y) - 5} font-size="11" fill="#3b3b3b" text-anchor="end">{hline.label}</text></g>
        )}
        {drawn}
        {(marks ?? []).map((m, i) => (
          <g key={'m' + i}><line x1={toX(m.x)} x2={toX(m.x)} y1={M.t} y2={H - M.b} stroke={CHART.note} stroke-dasharray="2 3" />
            <path d={`M${toX(m.x) - 5},${M.t} l10,0 l-5,7 z`} fill={CHART.note}><title>{m.label}</title></path></g>
        ))}
        {props.simulated && watermark.map((line, i) => <text key={'wm' + i} x={W - M.r - 4} y={H - M.b - 6 - (watermark.length - 1 - i) * 15} text-anchor="end" font-size={wmSize} font-weight="700" fill="#6a3d9a" stroke="#fff" stroke-width="3" paint-order="stroke" letter-spacing="0.3">{line}</text>)}
        {brush && longest.x.length > 0 && (
          <rect data-noexport x={Math.min(sx(longest.x[brush[0]]), sx(longest.x[brush[1]]))} y={M.t} width={Math.abs(sx(longest.x[brush[1]]) - sx(longest.x[brush[0]]))} height={H - M.b - M.t} fill="#1a3a7a" opacity="0.15" />
        )}
        {hx !== null && <line data-noexport x1={sx(hx)} x2={sx(hx)} y1={M.t} y2={H - M.b} stroke={CHART.ink} stroke-width="1" opacity="0.5" />}
      </svg>
      {hx !== null && (
        <div class="tip" role="status" aria-live="polite" style={{ left: `${Math.min(70, Math.max(2, (sx(hx) / W) * 100))}%`, top: '4px' }}>
          <b>{xText}</b>
          {tipRows.map((r) => (
            <div key={r.d.s.id}><span style={{ color: r.d.color }}>●</span> {r.d.s.label}: <b>{r.v === null ? t('chart.noData') : chartNumber(r.d.s,r.v)}</b>{r.n !== undefined && r.v !== null && <> ({t('chart.nCountries', { n: r.n })})</>}{r.inc && <> <span class="badge inc">{t('chart.incompleteShort')}</span></>}</div>
          ))}
        </div>
      )}
      {!compact && (
        <ul class="legend">
          {data.map((d) => (
            <li key={d.s.id}><svg class="swl" width="28" height="8" viewBox="0 0 28 8" aria-hidden="true"><line x1="0" x2="28" y1="4" y2="4" stroke={d.color} stroke-width="3" stroke-dasharray={d.dash} /></svg>{d.s.label}
              {d.s.simulated && <> <span class="badge sim">{t('sim.simulated')}</span></>}{d.s.userSupplied && <> <span class="badge">{t('origin.user-supplied')}</span></>}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

function s_has(series: SeriesData[], period: string): boolean {
  return series.some((s) => s.p.length > 0 && s.p[s.p.length - 1] >= period);
}

export function Sparkline({ p, v, incompleteFrom, label }: { p: string[]; v: (number | null)[]; incompleteFrom?: string; label: string }) {
  const W = 120; const H = 30;
  const vals = v.filter((x): x is number => x !== null);
  if (vals.length < 2) return <span class="muted small">{t('chart.noData')}</span>;
  const max = Math.max(...vals, 1);
  const sx = (i: number) => 2 + (i / (v.length - 1)) * (W - 4);
  const sy = (x: number) => H - 3 - (x / max) * (H - 6);
  const cut = incompleteFrom ? p.findIndex((x) => x >= incompleteFrom) : -1;
  const seg = (from: number, to: number) => {
    let d = ''; let pen = false;
    for (let i = from; i < to; i++) { const x = v[i]; if (x === null) { pen = false; continue; } d += `${pen ? 'L' : 'M'}${sx(i).toFixed(1)},${sy(x).toFixed(1)}`; pen = true; }
    return d;
  };
  const end = cut >= 0 ? cut : v.length;
  return (
    <svg class="spark" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label}>
      <path d={seg(0, end)} fill="none" stroke={CHART.accent} stroke-width="1.5" />
      {cut > 0 && <path d={seg(cut - 1, v.length)} fill="none" stroke={CHART.rule} stroke-width="1.2" stroke-dasharray="2 2" />}
    </svg>
  );
}
