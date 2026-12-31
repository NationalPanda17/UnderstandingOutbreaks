import type { EventIdx } from './data';
import { num, t } from './i18n';

type Reading = {value: number; qualifier?: string; quote?: string; sentence?: string};

// Old JSON records may preserve a bound only in the notice sentence.
export function bound(c: Reading): string {
  if (c.qualifier && c.qualifier !== 'unknown') return c.qualifier;
  const text = (c.sentence ?? c.quote ?? '').replace(/(\d)[,\s](?=\d{3}\b)/g, '$1');
  const matches = [...text.matchAll(new RegExp('(?:^|[^\\w.])' + c.value + '\\b(?![.,]\\d|\\s*%)', 'g'))];
  if (matches.length !== 1) return 'unknown';
  const prefix = text.slice(0, matches[0].index);
  for (const [keyword, label] of [['at least|more than|over', 'minimum'], ['at most|up to', 'maximum'], ['approximately|about|around|nearly|almost|roughly', 'approximate']]) {
    if (new RegExp('\\b(?:' + keyword + ')\\s*$', 'i').test(prefix)) return label;
  }
  return 'unknown';
}

export function countText(c?: Reading | null): string {
  if (c?.value == null) return '–';
  const q = bound(c);
  // "unknown" stays in the downloads and stops calculations. In text, the notice's sentence stands beside the figure.
  return q === 'exact' || q === 'unknown' ? num(c.value) : t('count.' + q, { n: num(c.value) });
}

export function statusKey(v: { status: string; milestone?: string }, day: string) {
  if (v.status !== 'countdown') return v.status;
  if (!v.milestone) return 'undated';
  return day >= v.milestone ? 'unverified' : 'countdown';
}

/** Restore a complete source sentence for older releases only if it contains the quoted fragment. */
export function statusSentence(e: {status_quote?: string; what?: {quote?: string; published?: string}; last_report?: string}) {
  const sentence = e.what?.quote;
  return e.status_quote && e.what?.published === e.last_report && sentence?.includes(e.status_quote) ? sentence : e.status_quote;
}

/** Shared columns for the outbreak list and Explorer. Never repeat a headline on location features. */
export function eventMeasures(e: EventIdx) {
  const columns: Record<string, string | number | null> = {
    geographic_scope: e.geographic_scope ?? (e.countries.length > 1 ? 'multiple_countries' : e.countries.length ? 'single_country' : 'unknown'),
    cases_definition: e.cases?.case_definition ?? '',
  };
  for (const k of ['cases', 'deaths'] as const) {
    const c = e[k];
    const checked = c?.review && ['added','confirmed','corrected'].includes(c.review.action);
    columns[k] = checked && Number.isSafeInteger(c.value) && c.value >= 0 ? c.value : null;
    columns[k + '_qualifier'] = c ? bound(c) : '';
    columns[k + '_scope'] = c?.scope?.join(';') ?? '';
    columns[k + '_population'] = c?.population ?? '';
    columns[k + '_period_start'] = c?.period_start ?? '';
    columns[k + '_data_as_of'] = c?.data_as_of ?? '';
    columns[k + '_notice_date'] = c?.as_of ?? '';
    columns[k + '_report_id'] = c?.report_id ?? '';
    columns[k + '_review_status'] = c?.review?.action ?? '';
    columns[k + '_source'] = c?.url ?? '';
  }
  return columns;
}
