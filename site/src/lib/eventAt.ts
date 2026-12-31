/** An outbreak as this site recorded it at an earlier snapshot, rebuilt from its history and from the notices published by
 *  then. Anything read from a later notice is left out. */
export interface EventRow {
  report_ids?: string[];
  grouping_version?: string;
  country_status?: Record<string, { report_id: string; status: string; reviewed?: string }>;
  measure_metadata?: Partial<Record<'cases' | 'deaths', { report_id?: string; scope?: string[]; population?: string; case_definition?: string; review?: {date: string; action: string} }>>;
  snapshot_id: string; status: string; cases: number | null; deaths: number | null; cases_qualifier?: string; deaths_qualifier?: string; geographic_scope?: string; n_reports: number; last_report?: string; countries?: string[]; not_checked?: string[] }

const day = (snapshot: string) => `${snapshot.slice(0, 4)}-${snapshot.slice(4, 6)}-${snapshot.slice(6, 8)}`;

/** The history row that was live at a snapshot: the last one written at or before it. */
export function rowAt(history: EventRow[] | undefined, snapshot: string): EventRow | null {
  return (history ?? []).filter((h) => h.snapshot_id <= snapshot).sort((a, b) => (a.snapshot_id < b.snapshot_id ? -1 : 1)).pop() ?? null;
}

/** Why a measure has no figure: withdrawn since, waiting for a check, or never read. */
export const whyNoCount = (e: Record<string, any>, k: 'cases' | 'deaths') =>
  e.withdrawn?.includes(k) ? 'history.notChecked' : e.counts_withheld?.[k] ? 'event.withheld.short' : 'outbreak.notStated';

export function eventAt<T extends Record<string, any>>(e: T, snapshot: string): { event: T; row: EventRow | null } {
  const row = rowAt(e.history, snapshot);
  const until = row?.last_report ?? day(snapshot);
  const reports = (e.reports as any[]).filter((r) => r.published <= until && r.published <= day(snapshot)
    && (!row?.report_ids || row.report_ids.includes(r.report_id))).map(r => ({
    ...r, country_counts: {}, counts: Object.fromEntries(Object.entries(r.counts ?? {}).filter(([k, c]: [string, any]) => {
      const saved = row?.measure_metadata?.[k as 'cases' | 'deaths'];
      return row?.[k as 'cases' | 'deaths'] === c.value && saved?.report_id === r.report_id;
    }).map(([k, c]: [string, any]) => {
      const saved = row?.measure_metadata?.[k as 'cases' | 'deaths'];
      const matched = saved?.report_id === r.report_id && row?.[k as 'cases' | 'deaths'] === c.value;
      return [k, { value: c.value, case_definition: 'unknown',
        ...(matched ? saved : {}), review: matched ? saved?.review : undefined,
        qualifier: matched ? row?.[k === 'cases' ? 'cases_qualifier' : 'deaths_qualifier'] : undefined }];
    }))
  }));
  const ids = new Set(reports.map((r) => r.report_id));
  // Equal values alone cannot identify a report. Keep an older value without guessing its attribution.
  const figure = (k: 'cases' | 'deaths') => {
    const v = row?.[k]; if (v === null || v === undefined) return null;
    const key = row?.measure_metadata?.[k]?.report_id;
    if (!key) return { value: v, qualifier: row?.[k === 'cases' ? 'cases_qualifier' : 'deaths_qualifier'], case_definition: 'unknown' };
    const r = reports.slice().reverse().find((x) => x.counts?.[k]?.value === v && key === x.report_id);
    return r ? { ...r.counts[k], qualifier: row?.[k === 'cases' ? 'cases_qualifier' : 'deaths_qualifier'], quote: r.counts[k].sentence ?? r.counts[k].quote, report_id: r.report_id } : null;
  };
  const keep = (o: Record<string, any> | undefined, ok: (v: any) => boolean) => Object.fromEntries(Object.entries(o ?? {}).filter(([, v]) => ok(v)));
  const last = reports[reports.length - 1];
  const event = {
    ...e, methods: row?.grouping_version ? {grouping:{version: row.grouping_version}} : undefined,
    grouping_version: row?.grouping_version, related_notices: [], // the scope comes from the notice titles: it holds for an earlier day only when that day had the same notices
    geographic_scope: row?.geographic_scope ?? (row && reports.length === e.reports.length ? e.geographic_scope : undefined) ?? 'unknown', reports, cases: figure('cases'), deaths: figure('deaths'), status: row?.status ?? 'reported', status_basis: 'source-published', status_quote: null,
    countries: row?.countries ?? [], last_report: last?.published ?? e.first_report,
    days_since_last_report: last ? Math.round((Date.parse(day(snapshot)) - Date.parse(last.published)) / 86400000) : 0,
    counts_withheld: {}, withdrawn: row?.not_checked ?? [], country_counts: {}, what: null, source_ids: Array.from(new Set(reports.map(r => r.source_id))),
    country_status: keep(row?.country_status, v => ids.has(v.report_id)), countries_over: {},
    who_statements: [], locations: [],
    history: ((e.history ?? []) as EventRow[]).filter((h) => h.snapshot_id <= snapshot),
  };
  return { event: event as T, row };
}
