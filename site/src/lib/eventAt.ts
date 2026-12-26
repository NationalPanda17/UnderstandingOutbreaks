/** An outbreak as this site recorded it at an earlier snapshot, rebuilt from its history and from the notices published by
 *  then. Anything read from a later notice is left out. */
export interface EventRow { snapshot_id: string; status: string; cases: number | null; deaths: number | null; n_reports: number; last_report?: string; countries?: string[]; not_checked?: string[] }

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
  const reports = (e.reports as any[]).filter((r) => r.published <= until);
  const ids = new Set(reports.map((r) => r.report_id));
  // the sentence behind a figure published then: the newest notice by then that states this very value
  const figure = (k: 'cases' | 'deaths') => {
    const v = row?.[k]; if (v === null || v === undefined) return null;
    const r = reports.slice().reverse().find((x) => x.counts?.[k]?.value === v);
    return r ? { ...r.counts[k], quote: r.counts[k].sentence ?? r.counts[k].quote, as_of: r.published, report_id: r.report_id, url: r.url } : null;
  };
  const keep = (o: Record<string, any> | undefined, ok: (v: any) => boolean) => Object.fromEntries(Object.entries(o ?? {}).filter(([, v]) => ok(v)));
  const last = reports[reports.length - 1];
  const cc: Record<string, any> = {};
  for (const [c, by] of Object.entries((e.country_counts ?? {}) as Record<string, any>)) { const x = keep(by, (v) => v && ids.has(v.report_id)); if (Object.keys(x).length) cc[c] = x; }
  const event = {
    ...e, reports, cases: figure('cases'), deaths: figure('deaths'), status: row?.status ?? 'reported', status_basis: 'source-published', status_quote: null,
    countries: row?.countries ?? e.countries, last_report: last?.published ?? e.first_report,
    days_since_last_report: last ? Math.round((Date.parse(day(snapshot)) - Date.parse(last.published)) / 86400000) : 0,
    counts_withheld: {}, withdrawn: row?.not_checked ?? [], country_counts: cc, what: e.what && ids.has(e.what.report_id) ? e.what : null,
    country_status: keep(e.country_status, (v) => ids.has(v.report_id)), countries_over: keep(e.countries_over, (v) => (v.as_of ?? '9') <= until),
    who_statements: ((e.who_statements ?? []) as any[]).filter((s) => ids.has(s.report_id)), locations: ((e.locations ?? []) as any[]).filter((l) => !l.report_id || ids.has(l.report_id)),
    history: ((e.history ?? []) as EventRow[]).filter((h) => h.snapshot_id <= snapshot),
  };
  return { event: event as T, row };
}
