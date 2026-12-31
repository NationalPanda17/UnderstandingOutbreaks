import type { Core, Overview } from './data';
import { num, smart, t } from './i18n';
import { applyTransforms, type SeriesData, type TransformState } from './transforms';

/** A current place row can only describe a denominator from this same release. */
export function rateFields(core: Core, s: SeriesData, snapshot: string) {
  const place = core.places[s.iso3 ?? ''];
  const population = s.population && s.population > 0 && Number.isFinite(s.population) ? s.population : null;
  const known = population && (s.populationSnapshot === snapshot ||
    (!s.populationSnapshot && snapshot === core.manifest.snapshot_id && place?.population === population));
  const year = s.populationSnapshot === snapshot ? s.populationYear : place?.population_year;
  return { population: known ? population : null, population_year: known ? year ?? null : null,
    rate_basis: known ? 'fixed_reference_population' : null, population_snapshot: known ? snapshot : null };
}

export function chartSeries(core: Core, s: SeriesData, tr: TransformState, snapshot: string) {
  if (!tr.perCapita) return applyTransforms(s, tr);
  const fixed = rateFields(core, s, snapshot);
  const view = applyTransforms({ ...s, population: fixed.population }, tr);
  return { ...view, fixedRate: !tr.rebase, label: view.label + ' · ' + (fixed.population
    ? t('rate.fixed', { year: fixed.population_year ?? '–' }) : t('rate.unavailable')) };
}

export function chartNumber(s: SeriesData, value: number) {
  return s.fixedRate && Math.abs(value) >= 0.001 ? num(value, {maximumFractionDigits:3}) : smart(value);
}

export function mapRateNotes(core: Core, ov: Overview, grid = false) {
  if (ov.map_metric === 'percent_positive') return undefined;
  return Object.fromEntries(Object.keys(grid ? ov.grid.values : ov.latest).map(k => {
    const year = (grid ? ov.grid.population_year?.[k] : ov.latest[k].population_year)
      ?? (ov.snapshot_id === core.manifest.snapshot_id ? core.places[k]?.population_year : null);
    return [k, t('rate.fixed', { year: year ?? '–' })];
  }));
}
