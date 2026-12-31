import { expect, test } from 'vitest';
import { proxyFields, coverageRows, mappedPlaces } from '../src/lib/spatial';

test('TEST DATA / a zone match does not validate an administrative boundary', () => {
  expect(proxyFields({ precision: 'admin2', quote: 'Beni and Bunia health zones' })).toMatchObject({
    kind: 'second-level region proxy', matched_level: 'admin2', source_unit: 'unverified', spatial_precision: 'proxy'
  });
  expect(proxyFields({ precision: 'admin1' }).kind).toBe('first-level region proxy');
  expect(proxyFields({ precision: 'point' }).matched_level).toBeNull();
});
test('TEST DATA / coverage includes status-only countries with dated evidence', () => {
  const rows = coverageRows({ UGA: { published: '2026-08-01', report_id: 'a', url: 'x', source_id: 'test' } },
    { FRA: { status: 'imported_only', published: '2026-08-28', report_id: 'b', url: 'y', source_id: 'test' } });
  expect(rows[0]).toMatchObject({ iso3: 'FRA', selection: 'statusOnly', status: 'imported_only', published: '2026-08-28' });
  expect(rows[1].selection).toBe('mapped');
});
test('TEST DATA / the middle of a country is not drawn beside a finer place in that country', () => {
  const at = (iso3: string, precision: string, lon: number | null = 1) => ({ iso3, precision, lon });
  expect(mappedPlaces([at('CHN', 'country'), at('CHN', 'point'), at('KEN', 'country')])).toEqual([at('CHN', 'point'), at('KEN', 'country')]);
  expect(mappedPlaces([at('CHN', 'country'), at('CHN', 'admin1', null)])).toEqual([at('CHN', 'country')]);   // a finer place without a position hides nothing
});
