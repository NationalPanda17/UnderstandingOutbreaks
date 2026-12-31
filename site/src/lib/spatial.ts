type Evidence = { published: string; report_id: string; url: string; source_id: string };

export function proxyFields(l: { precision: string; quote?: string; gazetteer_ref?: string; note?: string }) {
  const kinds: Record<string, string> = { admin1: 'first-level region proxy', admin2: 'second-level region proxy', point: 'named place proxy', country: 'country' };
  return {
    kind: kinds[l.precision] ?? 'unverified proxy', matched_level: ['admin1','admin2'].includes(l.precision) ? l.precision : null,
    source_unit: 'unverified', spatial_precision: 'proxy', place_role: 'notice mention',
    gazetteer_ref: l.gazetteer_ref ?? null, location_quote: l.quote ?? null,
    position_note: [l.note, 'Proxy only. No verified boundary or patient address.'].filter(Boolean).join(' '),
  };
}

/** Places to draw. The middle of a country is left out when the notice names a finer place in that country. */
export function mappedPlaces<T extends { iso3?: string; precision: string; lon: number | null }>(locations: T[]): T[] {
  const placed = locations.filter((l) => l.lon !== null);
  const finer = new Set(placed.filter((l) => l.precision !== 'country').map((l) => l.iso3));
  return placed.filter((l) => l.precision !== 'country' || !finer.has(l.iso3));
}

/** Review evidence is independent of map selection. Keep both notice IDs when they differ. */
export function coverageRows(first: Record<string, Evidence>, reviews: Record<string, Evidence & { status: string }> = {}) {
  return [...new Set([...Object.keys(first), ...Object.keys(reviews)])].sort().map(iso3 => {
    const notice = first[iso3], review = reviews[iso3];
    const source = review ?? notice;
    return { iso3, selection: notice ? 'mapped' : 'statusOnly', status: review?.status ?? null,
      published: source.published, report_id: source.report_id, source_id: source.source_id, source_url: source.url,
      first_notice_id: notice?.report_id ?? null, first_notice_date: notice?.published ?? null, first_notice_url: notice?.url ?? null };
  });
}
