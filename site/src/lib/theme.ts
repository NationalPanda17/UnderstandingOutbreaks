/** One visual style for every chart, map label and exported image, so they read as one publication.
 *  The typeface is the site's own (served from this site); an exported image falls back to the reader's system
 *  face, because a downloaded file cannot carry the web font. */
export const FONT = "'Public Sans Variable', system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif";
export const CHART = {
  ink: '#1b1b1b',      // titles, emphasised marks
  axis: '#4b4f54',     // axis labels and tick text
  rule: '#9a9fa5',     // axis lines and tick marks
  grid: '#e8eaec',     // horizontal grid lines
  accent: '#1a3a7a',   // the single-series colour (sparklines, notice dots, timeline bars)
  note: '#7a5c00',     // flag markers and annotations
  paper: '#ffffff',
  text: 12.5,            // axis and tick text, in SVG units
  small: 11,           // in-plot annotations
} as const;
/** The brand mark, an epidemic curve, as SVG markup, for exported images. The page header draws the same shape. */
export const MARK_PATH = 'M1 18h5.5v10H1zM8 9h5.5v19H8zM15 3h5.5v25H15z';
/** The last bar of the curve stays open: the newest week is still being reported. */
export const MARK_OPEN = 'M23 13h6.5v14H23z';
export function markSvg(x: number, y: number, size: number): string {
  const k = size / 32;
  return `<g transform="translate(${x} ${y}) scale(${k})"><path d="${MARK_PATH}" fill="${CHART.accent}"/><path d="${MARK_OPEN}" fill="none" stroke="${CHART.accent}" stroke-width="2"/></g>`;
}
