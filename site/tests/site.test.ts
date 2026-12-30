/** Frontend tests: transforms, copy-as-code (generated code is executed), exports and provenance, workbench logic and
 *  safeguards, pinned-view reconstruction, trace panels, watchlists, and the simulation boundaries. */
import { execFileSync } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { h, render } from 'preact';
import { beforeAll, describe, expect, it, vi } from 'vitest';
import { codeFor, type ViewSpec } from '../src/lib/codegen';
import { reconstructAsOf, regularize, type Core, type TsFile } from '../src/lib/data';
import { buildBundle, caption, composeExportSVG, imageMeta, seriesRows, toCSV, zip } from '../src/lib/exporters';
import { loadLocale, t } from '../src/lib/i18n';
import { provBlock, seriesProv, type Prov } from '../src/lib/prov';
import { NO_TRANSFORMS, applyTransforms, cumulative, perCapita, rebaseToPeak, rolling, transformsFromParam, transformsToParam, yearOverYear, type SeriesData, type TransformState } from '../src/lib/transforms';
import { decodeWatch, encodeWatch, parseWatchFile } from '../src/pages/Watchlists';
import { aggregateSeries, buildSQL, diffSnapshots, guessMapping, parseCSV, parseDate, pivot, rowSafeguards, sqlSafeguards, validateOverlay, type QuerySpec } from '../src/workbench/logic';
import { PRESETS, METHOD_REFERENCES } from '../src/sim/engine/presets';
import { simProv } from '../src/sim/ui/common';
import { AppCtx, SourceChip } from '../src/components/SourceChip';
import { comparabilityIssues } from '../src/components/ChartCard';
import { parseRoute, href } from '../src/lib/app';

const ROOT = join(__dirname, '..');
const DATA = join(ROOT, 'public', 'data', 'v1');
const VENV_PY = join(ROOT, '..', '.venv', 'bin', 'python');
const PY = process.env.UO_PYTHON ?? (existsSync(VENV_PY) ? VENV_PY : 'python3'); // CI has no .venv: it uses the runner's Python
const hasData = existsSync(join(DATA, 'manifest.json'));
const J = (p: string) => JSON.parse(readFileSync(join(DATA, p), 'utf8'));

function loadCoreFromDisk(): Core {
  const manifest = J('manifest.json'); const src = J('sources.json'); const dis = J('diseases.json'); const pl = J('places.json');
  const sources: any = {}; for (const s of src.sources) sources[s.id] = s;
  const diseaseById: any = {}; const seriesByKey: any = {};
  for (const d of dis.diseases) { diseaseById[d.id] = d; for (const s of d.series) seriesByKey[s.skey] = { ...s, disease: d.id }; }
  return { manifest, sources, diseases: dis.diseases, diseaseById, places: pl.places, seriesByKey, chains: J('chains.json').chains, fetches: { ...J('fetches.json').fetches, ...pl.fetches }, reconciliation: dis.reconciliation };
}

beforeAll(async () => { await loadLocale('en'); });

describe('transform panel', () => {
  const v = [1, 2, null, 4, 5, 6];
  it('per-capita, cumulative, rolling, rebase', () => {
    expect(perCapita([50, null], 1_000_000)).toEqual([5, null]);
    expect(perCapita([50], null)).toEqual([null]);
    expect(cumulative(v)).toEqual([1, 3, null, 7, 12, 18]);
    expect(rolling(v, 2)).toEqual([null, 1.5, null, null, 4.5, 5.5]); // a window with a gap stays blank
    expect(rebaseToPeak([5, 10, null])).toEqual([50, 100, null]);
  });
  it('applies transforms in the documented order and aligns by first report', () => {
    const s: SeriesData = { id: 'a', label: 'a', p: ['2026-01-05', '2026-01-12', '2026-01-19', '2026-01-26'], v: [0, 0, 10, 30], ptype: 'W', population: 1000, incompleteFrom: '2026-01-26' };
    const out = applyTransforms(s, { ...NO_TRANSFORMS, perCapita: true, cumulative: true, align: true, excludeIncomplete: true });
    expect(out.p).toEqual(['2026-01-19']); expect(out.v).toEqual([1000]);
    expect(applyTransforms(s, NO_TRANSFORMS).v).toEqual(s.v);
  });
  it('round-trips through the URL parameter', () => {
    const tr: TransformState = { perCapita: true, rolling: 7, cumulative: false, rebase: true, align: false, log: true, excludeIncomplete: true };
    expect(transformsFromParam(transformsToParam(tr))).toEqual(tr);
    expect(transformsFromParam('none')).toEqual(NO_TRANSFORMS);
  });
  it('year-over-year uses ISO weeks and months', () => {
    const y = yearOverYear(['2024-12-30', '2025-01-06', '2026-01-05'], [1, 2, 3], 'W');
    expect(y.map((r) => r.year)).toEqual([2025, 2026]); expect(y[0].x).toEqual([1, 2]);
  });
  it('regularize makes missing periods explicit nulls', () => {
    expect(regularize(['2026-01-05', '2026-01-19'], [1, 2], 'W')).toEqual({ p: ['2026-01-05', '2026-01-12', '2026-01-19'], v: [1, null, 2] });
    expect(regularize(['2026-01-01', '2026-03-01'], [1, 2], 'M').p).toHaveLength(3);
  });
});

describe.skipIf(!hasData)('copy as code reproduces the on-screen numbers', () => {
  const cases: [string, string, string[], Partial<TransformState>][] = [
    ['measles monthly, plain', 'measles', ['KEN', 'ETH'], {}],
    ['measles per capita + rolling + exclude incomplete', 'measles', ['KEN', 'ETH'], { perCapita: true, rolling: 3, excludeIncomplete: true }],
    ['covid weekly cumulative + align', 'covid19', ['BRA'], { cumulative: true, align: true }],
    ['mpox weekly rebase + rolling', 'mpox', ['COD', 'BDI'], { rebase: true, rolling: 4 }],
  ];
  const setup = (disease: string, isos: string[], patch: Partial<TransformState>) => {
    const core = loadCoreFromDisk(); const d = core.diseaseById[disease]; const skey = d.default_skey!; const meta = core.seriesByKey[skey];
    const tr = { ...NO_TRANSFORMS, ...patch };
    const series: SeriesData[] = isos.map((iso3) => { const ts: TsFile = J(`ts/${disease}/${iso3}.json`); const r = regularize(ts.series[skey].p, ts.series[skey].v, meta.period_type); return { id: `${skey}.${iso3}`, label: iso3, p: r.p, v: r.v, ptype: meta.period_type, population: core.places[iso3].population, incompleteFrom: meta.lag.incomplete_from, skey, iso3 }; });
    const shown = series.map((s) => applyTransforms(s, tr));
    const spec: ViewSpec = { disease, ptype: meta.period_type, snapshot: core.manifest.snapshot_id, base: DATA, items: series.map((s) => ({ seriesId: s.id, label: s.label, population: s.population ?? null, incompleteFrom: s.incompleteFrom })), transforms: tr, sources: ['test'] };
    const expected = new Map<string, number | null>(); shown.forEach((s) => s.p.forEach((p, i) => expected.set(`${s.id}|${p}`, s.v[i])));
    return { spec, expected };
  };
  const compare = (rows: [string, string, number | null][], expected: Map<string, number | null>) => {
    expect(rows.length).toBe(expected.size);
    for (const [sid, period, value] of rows) {
      const e = expected.get(`${sid}|${period}`);
      expect(e, `${sid} ${period}`).not.toBeUndefined();
      if (e === null || e === undefined) expect(value === null || Number.isNaN(value)).toBe(true);
      else expect(Math.abs((value as number) - e) <= 1e-9 * Math.max(1, Math.abs(e)), `${sid} ${period}: ${value} vs ${e}`).toBe(true);
    }
  };
  for (const [name, disease, isos, patch] of cases) {
    it(`Python (pandas): ${name}`, () => {
      const { spec, expected } = setup(disease, isos, patch);
      const dir = mkdtempSync(join(tmpdir(), 'uo-code-')); const file = join(dir, 'view.py');
      writeFileSync(file, codeFor('python', spec).replace('print(view)', 'import json; print(json.dumps([[r.series_id, r.period, None if r.value != r.value else float(r.value)] for r in view.itertuples()]))'));
      compare(JSON.parse(execFileSync(PY, [file], { maxBuffer: 64e6 }).toString()), expected);
    });
    it(`SQL (DuckDB): ${name}`, () => {
      const { spec, expected } = setup(disease, isos, patch);
      const dir = mkdtempSync(join(tmpdir(), 'uo-code-')); const sqlFile = join(dir, 'view.sql'); writeFileSync(sqlFile, codeFor('sql', spec));
      const out = execFileSync(PY, ['-c', `import duckdb, json, sys\nrows = duckdb.sql(open(sys.argv[1]).read()).fetchall()\nprint(json.dumps([[r[0], r[1], None if r[2] is None or r[2] != r[2] else float(r[2])] for r in rows]))`, sqlFile], { maxBuffer: 64e6 }).toString();
      compare(JSON.parse(out), expected);
    });
  }
  it('R (tidyverse) code is generated with the same snapshot and series', () => {
    const { spec } = setup('measles', ['KEN'], { perCapita: true, rolling: 3 });
    const r = codeFor('r', spec);
    expect(r).toContain(spec.snapshot); expect(r).toContain(spec.items[0].seriesId); expect(r).toContain('stats::filter');
  });
  it.skipIf(!process.env.UO_RSCRIPT)('R (tidyverse): executed when R is available', () => {
    const { spec, expected } = setup('measles', ['KEN', 'ETH'], { perCapita: true, rolling: 3, excludeIncomplete: true });
    const dir = mkdtempSync(join(tmpdir(), 'uo-code-')); const file = join(dir, 'view.R');
    writeFileSync(file, codeFor('r', spec).replace('print(view)', 'cat(jsonlite::toJSON(unname(lapply(seq_len(nrow(view)), function(i) list(view$series_id[i], view$period[i], view$value[i]))), auto_unbox = TRUE, na = "null", digits = NA))'));
    compare(JSON.parse(execFileSync(process.env.UO_RSCRIPT!, [file], { maxBuffer: 64e6 }).toString()), expected);
  });
});

describe.skipIf(!hasData)('exports always carry provenance', () => {
  const core = hasData ? loadCoreFromDisk() : (null as any);
  const mk = () => { const skey = core.diseaseById.measles.default_skey; const other = core.diseaseById.measles.series.find((s: any) => s.source_id === 'owid').skey; const prov = seriesProv(core, 'Measles test view', [{ skey, iso3: 'KEN' }, { skey: other, iso3: 'KEN' }], null); const series: SeriesData[] = [{ id: 'a', label: 'WHO', p: ['2026-01-01'], v: [5], ptype: 'M', skey, iso3: 'KEN' }, { id: 'b', label: 'OWID', p: ['2024-01-01'], v: [7], ptype: 'Y', skey: other, iso3: 'KEN' }]; return { prov, series }; };
  it('bundles data, provenance sidecar, dictionary and citation; mixed sources keep per-row source columns', () => {
    const { prov, series } = mk();
    const rows = seriesRows(core, series, prov);
    expect(new Set(rows.map((r) => r.source_id))).toEqual(new Set(['who_measles_provisional', 'owid']));
    rows.forEach((r) => { expect(String(r.source_url)).toMatch(/^https:\/\//); expect(r.snapshot_id).toBe(core.manifest.snapshot_id); expect(String(r.record_id)).toContain('@'); });
    for (const fmt of ['csv', 'json'] as const) {
      const files = buildBundle(core, prov, rows, fmt, 'x');
      expect(files.map((f) => f.name)).toEqual([`x.${fmt}`, 'x.provenance.json', 'x.dictionary.json', 'CITATION.txt']);
      const p = JSON.parse(files[1].data);
      expect(p.sources.map((s: any) => s.source_id).sort()).toEqual(['owid', 'who_measles_provisional']);
      p.sources.forEach((s: any) => { expect(s.license).toBeTruthy(); expect(s.url).toBeTruthy(); expect(s.citation).toBeTruthy(); });
      expect(p.snapshot_id).toBe(core.manifest.snapshot_id); expect(p.suggested_citation).toContain('Snapshot'); expect(p.source_urls.length).toBeGreaterThan(0); expect(p.retrieval[0].retrieved_at).toBeTruthy(); expect(Array.isArray(p.transformations)).toBe(true);
      expect(files[3].data).toContain('License');
    }
    expect(JSON.parse(buildBundle(core, prov, rows, 'json', 'x')[0].data).provenance.snapshot_id).toBe(core.manifest.snapshot_id);
  });
  it('user-supplied rows are labelled and transforms are recorded', () => {
    const { prov } = mk();
    const rows = seriesRows(core, [{ id: 'u', label: 'mine', p: ['2026-01-01'], v: [1], ptype: 'M', userSupplied: true }], { ...prov, transforms: ['perCapita'] });
    expect(rows[0].origin_type).toBe('user-supplied'); expect(rows[0].source_id).toBe('user-supplied'); expect(rows[0].transforms).toBe('perCapita');
    expect(provBlock(core, { ...prov, transforms: ['perCapita'] }).transformations).toContainEqual({ op: 'view:perCapita', method_version: '1', params: {} });
  });
  it('images bake in title, source names, license, data-as-of and the short URL; captions cite the source', () => {
    const { prov } = mk();
    const svg = composeExportSVG({ svg: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 760 340"><rect/></svg>', width: 760, height: 340 }, imageMeta(core, prov, 'Measles in Kenya', 'Per 100,000 people'));
    for (const needle of ['Measles in Kenya', 'Per 100,000 people', 'WHO measles (provisional)', 'Our World in Data', 'License:', 'Data as of', 'understandingoutbreaks.com']) expect(svg).toContain(needle);
    const cap = caption(core, prov, 'Measles in Kenya');
    expect(cap).toContain('WHO measles (provisional)'); expect(cap).toContain('snapshot'); expect(cap).toMatch(/License/);
  });
  it('simulation images carry the watermark, engine and seed; captions say it is a simulation', () => {
    const prov = simProv('Simulated epidemic', null, { solver: 'rk45', seed: 7 });
    const meta = imageMeta(core, prov, 'Simulated epidemic');
    const svg = composeExportSVG({ svg: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"></svg>', width: 760, height: 340 }, meta);
    expect(svg).toContain('ILLUSTRATIVE SIMULATION'); expect(svg).toContain('NOT A FORECAST'); expect(svg).toContain('NOT FITTED TO DATA'); expect(svg).toMatch(/Engine \d+\.\d+\.\d+/); expect(svg).toContain('seed 7');
    const cap = caption(core, prov, 'Simulated epidemic');
    expect(cap).toMatch(/Illustrative simulation: not a forecast, not fitted to data/); expect(prov.origin).toBe('simulated'); expect(prov.sim?.engineVersion).toBeTruthy();
  });
  it('zip output is a valid archive', () => {
    const dir = mkdtempSync(join(tmpdir(), 'uo-zip-')); const f = join(dir, 'a.zip');
    writeFileSync(f, zip([{ name: 'a.csv', data: toCSV([{ a: 1, b: 'x,"y"' }]) }, { name: 'p.json', data: '{}' }]));
    const out = execFileSync(PY, ['-c', 'import zipfile,sys; z=zipfile.ZipFile(sys.argv[1]); assert z.testzip() is None; print(z.namelist(), z.read("a.csv").decode())', f]).toString();
    expect(out).toContain("['a.csv', 'p.json']"); expect(out).toContain('1,"x,""y"""');
  });
  it('comparability warnings fire when definitions or sources are mixed', () => {
    const d = core.diseaseById.measles; const a = d.default_skey; const b = d.series.find((s: any) => s.case_definition !== core.seriesByKey[a].case_definition).skey;
    const s = (skey: string): SeriesData => ({ id: skey, label: skey, p: ['2030-01-01'], v: [1], ptype: 'M', skey, incompleteFrom: '2029-01-01' });
    const r = comparabilityIssues([s(a), s(b)], core.seriesByKey);
    expect(r.defs.length).toBe(2); expect(r.incomplete).toBe(true);
    expect(comparabilityIssues([s(a)], core.seriesByKey).defs.length).toBe(1);
  });
});

describe('workbench logic', () => {
  const rows = [
    { iso3: 'KEN', year: '2025', value: 10, case_definition: 'confirmed', source_id: 'a', likely_incomplete: false, disease: 'measles' },
    { iso3: 'KEN', year: '2026', value: null, case_definition: 'confirmed', source_id: 'a', likely_incomplete: true, disease: 'measles' },
    { iso3: 'ETH', year: '2025', value: 5, case_definition: 'suspected', source_id: 'b', likely_incomplete: false, disease: 'measles' },
  ];
  it('safeguards flag mixed definitions, mixed sources and incomplete periods; grouping by them clears the warning', () => {
    expect(rowSafeguards(rows).map((g) => g.code).sort()).toEqual(['incomplete-included', 'mixed-definitions', 'mixed-sources']);
    expect(rowSafeguards(rows.slice(0, 1))).toEqual([]);
    expect(rowSafeguards(rows, ['case_definition', 'source_id']).map((g) => g.code)).toEqual(['incomplete-included']);
    expect(rowSafeguards([...rows, { ...rows[0], disease: 'polio' }]).map((g) => g.code)).toContain('cross-disease');
  });
  it('SQL safeguards: default builder queries are clean; unprotected SQL is flagged', () => {
    const base: QuerySpec = { dataset: 'timeseries', disease: 'measles', columns: ['iso3', 'value'], filters: [{ column: 'iso3', op: 'IN', value: 'KEN,ETH' }], groupBy: [], aggregate: null, comparableOnly: true, excludeIncomplete: true, snapshot: null, limit: 100 };
    const sql = buildSQL(base, 'https://x/data/v1');
    expect(sql).toContain("read_parquet('https://x/data/v1/bulk/timeseries/disease=measles/data.parquet')"); expect(sql).toContain('is_default_series'); expect(sql).toContain('NOT likely_incomplete'); expect(sql).toContain("iso3 IN ('KEN', 'ETH')");
    expect(sqlSafeguards(sql)).toEqual([]);
    const open = buildSQL({ ...base, comparableOnly: false, excludeIncomplete: false }, 'https://x/data/v1');
    expect(sqlSafeguards(open).map((g) => g.code).sort()).toEqual(['incomplete-included', 'mixed-definitions', 'mixed-sources']);
    expect(sqlSafeguards("SELECT * FROM read_parquet('a/disease=measles/data.parquet') t JOIN read_parquet('a/timeseries/disease=polio/data.parquet') u ON 1=1").map((g) => g.code)).toContain('cross-disease');
    expect(sqlSafeguards('SELECT 1')).toEqual([]);
    const pinned = buildSQL({ ...base, snapshot: '20261110T000000Z' }, 'https://x/data/v1');
    expect(pinned).toContain("snapshot_id <= '20261110T000000Z'"); expect(pinned).toContain('revisions.parquet');
    expect(buildSQL({ ...base, filters: [{ column: 'iso3', op: '=', value: "x'; DROP TABLE t; --" }] }, 'b')).toContain("'x''; DROP TABLE t; --'");
    expect(buildSQL({ ...base, groupBy: ['iso3'], aggregate: { fn: 'sum', column: 'value' } }, 'b')).toMatch(/SELECT iso3, sum\(value\) AS sum_value[\s\S]*GROUP BY iso3/);
  });
  it('pivot skips missing values and totals rows', () => {
    const p = pivot(rows, { rows: 'iso3', cols: 'year', value: 'value', fn: 'sum' });
    expect(p.rowKeys).toEqual(['ETH', 'KEN']); expect(p.cells.KEN['2025']).toBe(10); expect(p.cells.KEN['2026']).toBeUndefined(); expect(p.rowTotals.KEN).toBe(10);
    expect(pivot(rows, { rows: 'iso3', cols: null, value: 'value', fn: 'count' }).cells.KEN.value).toBe(2);
    expect(pivot(rows, { rows: 'year', cols: null, value: 'value', fn: 'mean' }).cells['2025'].value).toBe(7.5);
  });
  it('snapshot diff lists revised, new and removed values', () => {
    const ch = { k: { '2026-01-05': [[0, 10], [1, 12]], '2026-01-12': [[1, 4]], '2026-01-19': [[0, 3], [2, null]] } as any };
    const d = diffSnapshots(ch, 'KEN', 0, 2);
    expect(d.map((r) => [r.period, r.kind, r.change])).toEqual([['2026-01-05', 'revised', 2], ['2026-01-12', 'new', null], ['2026-01-19', 'removed', null]]);
    expect(d[0].series_id).toBe('k.KEN'); expect(diffSnapshots(ch, 'KEN', 1, 1)).toEqual([]);
  });
  it('aggregating places keeps a period only when every place reported', () => {
    const a = aggregateSeries([{ p: ['1', '2', '3'], v: [1, 2, null] }, { p: ['2', '3'], v: [10, 20] }]);
    expect(a.p).toEqual(['1', '2', '3']); expect(a.v).toEqual([null, 12, null]); expect(a.coverage).toEqual([1, 2, 1]);
  });
  it('custom overlay: parses CSV variants, validates columns and dates, never guesses ambiguous dates', () => {
    const csv = parseCSV('﻿date;school;cases\n2026-01-05;"North, A";3\n05/01/2026;B;4\n31/01/2026;B;5\nnot a date;B;6\n2026-02-01;B;abc\n');
    expect(csv.columns).toEqual(['date', 'school', 'cases']); expect(csv.rows[0][1]).toBe('North, A');
    expect(guessMapping(csv.columns)).toEqual({ place: 'school', date: 'date', value: 'cases' });
    const r = validateOverlay(csv, guessMapping(csv.columns));
    expect(r.points.map((p) => [p.place, p.date, p.value])).toEqual([['B', '2026-01-31', 5], ['North, A', '2026-01-05', 3]]);
    expect(r.skipped).toBe(3); expect(r.warnings).toEqual(['ambiguousDates', 'skippedRows']); expect(r.errors).toEqual([]);
    expect(validateOverlay(csv, { place: null, date: 'date', value: 'date' }).errors).toEqual(['sameColumn']);
    expect(validateOverlay(csv, { place: null, date: 'nope', value: 'cases' }).errors).toEqual(['noDate']);
    expect(validateOverlay({ columns: ['d', 'v'], rows: [['x', 'y']] }, { place: null, date: 'd', value: 'v' }).errors).toEqual(['noValidRows']);
    expect(validateOverlay({ columns: ['d', 'v'], rows: Array.from({ length: 50001 }, () => ['2026-01-01', '1']) }, { place: null, date: 'd', value: 'v' }).errors).toEqual(['tooManyRows']);
    expect(parseDate('2026-W02')).toBe('2026-01-05'); expect(parseDate('2026-02')).toBe('2026-02-01'); expect(parseDate('2026-02-30')).toBeNull(); expect(parseDate('03/04/2026')).toBeNull();
    expect(parseCSV('a,b\n1,"x\ny"\n').rows).toEqual([['1', 'x\ny']]);
  });
});

describe('pinned views and shareable state', () => {
  it('reconstructs exactly what was shown at an earlier snapshot (TEST DATA fixture)', async () => {
    const ts: TsFile = { disease: 'testdisease', iso3: 'KEN', snapshot_id: 'S3', series: { k: { p: ['2026-01-05', '2026-01-12', '2026-01-19'], v: [10, 25, 5] }, late: { p: ['2026-01-19'], v: [1] } } };
    const files: Record<string, any> = {
      'revisions/index.json': { snapshots: ['S1', 'S2', 'S3'], countries_with_changes: { testdisease: ['KEN','USA','AAA'] }, base_exceptions: { 'late.KEN': 2 } },
      'snapshots/S1.json': { snapshot_id: 'S1', reference_populations: { KEN: { population: 200, population_year: 2020 } } },
      'snapshots/S2.json': { snapshot_id: 'S3', reference_populations: { KEN: { population: 300, population_year: 2025 } } },
      'revisions/testdisease/AAA.json': { disease: 'testdisease', iso3: 'KEN', changes:{} },
      'revisions/testdisease/KEN.json': { disease:'testdisease', iso3:'KEN', changes: { k: { '2026-01-12': [[0, 20], [1, 25]], '2026-01-19': [[1, 5]], '2026-01-26': [[0, 7], [2, null]] } } },
    };
    vi.stubGlobal('fetch', async (url: string) => { const key = Object.keys(files).find((k) => String(url).endsWith(k)); return key ? { ok: true, json: async () => files[key] } : { ok: false, status: 404, json: async () => ({}) }; });
    const core = { manifest: { snapshot_id: 'S3' } } as any;
    const s1 = await reconstructAsOf(core, ts, 'S1');
    expect(s1.snapshot_id).toBe('S1'); expect(s1.series.k).toEqual({ p: ['2026-01-05', '2026-01-12', '2026-01-26'], v: [10, 20, 7] }); expect(s1.series.late).toBeUndefined();
    const s2 = await reconstructAsOf(core, ts, 'S2');
    expect(s2.series.k).toEqual({ p: ['2026-01-05', '2026-01-12', '2026-01-19', '2026-01-26'], v: [10, 25, 5, 7] });
    expect((await reconstructAsOf(core, ts, 'S3')).series.k).toEqual(ts.series.k);
    expect(s1.reference_population).toEqual({ population:200, population_year:2020 });
    expect(s2.reference_population).toBeNull();
    await expect(reconstructAsOf(core, ts, 'unknown')).rejects.toThrow(/snapshot/);
    await expect(reconstructAsOf(core, {...ts,snapshot_id:'S1'}, 'S2')).rejects.toThrow(/snapshot/);
    await expect(reconstructAsOf(core, {...ts,iso3:'USA'}, 'S2')).rejects.toThrow(/404/);
    await expect(reconstructAsOf(core, {...ts,iso3:'AAA'}, 'S2')).rejects.toThrow(/history/);
    vi.unstubAllGlobals();
  });
  it('URLs carry locale, mode, snapshot and view state', () => {
    const r = parseRoute({ pathname: '/es/place/KEN', search: '?mode=analyst&snapshot=S1&d=measles&tf_place-main=pc.r3' });
    expect([r.locale, r.parts, r.mode, r.snapshot]).toEqual(['es', ['place', 'KEN'], 'analyst', 'S1']);
    expect(href(r, 'outbreaks')).toBe('/es/outbreaks?mode=analyst&snapshot=S1');
    expect(href(r, 'place/KEN', { snapshot: null }, { keepAll: true })).toBe('/es/place/KEN?mode=analyst&d=measles&tf_place-main=pc.r3');
    expect(parseRoute({ pathname: '/embed/fr/chart', search: '?d=mpox' })).toMatchObject({ embed: true, locale: 'fr', parts: ['chart'], mode: 'simple' });
    expect(parseRoute({ pathname: '/place/KEN', search: '' }).locale).toBe('en');
  });
  it('watchlists round-trip through URL and file, and reject foreign files', () => {
    const items = [{ kind: 'place' as const, iso3: 'KEN', disease: 'measles' }, { kind: 'disease' as const, disease: 'polio' }, { kind: 'event' as const, event: 'ebola-cod-202605-69a17d' }];
    expect(decodeWatch(encodeWatch(items))).toEqual(items);
    expect(decodeWatch('p:<script>,x:1,d:Bad Id')).toEqual([]);
    expect(parseWatchFile(JSON.stringify({ format: 'understandingoutbreaks-watchlist', version: 1, items }))).toEqual(items);
    expect(() => parseWatchFile('{"items": []}')).toThrow();
  });
});

describe.skipIf(!hasData)('trace panels render for every visualization type', () => {
  const core = hasData ? loadCoreFromDisk() : (null as any);
  const route = parseRoute({ pathname: '/en/', search: '?mode=analyst' });
  const mount = (prov: Prov) => { const el = document.createElement('div'); document.body.appendChild(el); render(h(AppCtx.Provider, { value: { core, route } }, h(SourceChip, { prov })), el); return el; };
  const provs: [string, Prov][] = hasData ? [
    ['chart / table (source-reported series)', seriesProv(core, 'Chart', [{ skey: core.diseaseById.measles.default_skey, iso3: 'KEN' }], null)],
    ['map layer (site-derived)', { title: 'Map', origin: 'site-derived', sourceIds: ['who_measles_provisional', 'worldbank', 'naturalearth'], asOf: '2026-11-10', snapshotId: 'S', series: [{ skey: core.diseaseById.measles.default_skey }], method: { name: 'window_rate', version: '1' } }],
    ['event page / summary', { title: 'Event', origin: 'site-derived', sourceIds: ['who_don', 'geonames'], asOf: '2026-11-06', snapshotId: 'S', method: { name: 'group_by_disease_place_gap', version: '1' }, links: [{ label: 'notice', url: 'https://www.who.int/emergencies/disease-outbreak-news/item/2026-DON625', sourceId: 'who_don', external: true }] }],
    ['signal flag', { title: 'Flag', origin: 'site-derived', sourceIds: ['who_flunet'], asOf: '2026-11-10', snapshotId: 'S', method: { name: 'rolling_baseline_c2', version: '1' } }],
    ['ranking', { title: 'Ranking', origin: 'site-derived', sourceIds: ['who_don', 'cdc_travel'], asOf: null, snapshotId: 'S', method: { name: 'active_rank', version: '1' } }],
    ['statistic / quality', { title: 'Quality', origin: 'site-derived', sourceIds: ['uo_site'], asOf: null, snapshotId: 'S', method: { name: 'quality_metrics', version: '1' } }],
    ['simulation', simProv('Sim', null, { solver: 'rk45' })],
    ['user overlay', { title: 'Mine', origin: 'user-supplied', sourceIds: [], asOf: null, snapshotId: 'S' }],
  ] : [];
  for (const [name, prov] of provs) {
    it(name, async () => {
      const el = mount(prov);
      const chip = el.querySelector('[data-testid="source-chip"]') as HTMLButtonElement;
      expect(chip).toBeTruthy(); expect(chip.dataset.origin).toBe(prov.origin);
      // the chip's accessible name carries the kind of figure and the sources; the visible text leads with the reporting source
      expect(chip.getAttribute('aria-label')).toContain(t('origin.' + prov.origin));
      for (const s of prov.sourceIds.slice(0, 2)) expect(chip.getAttribute('aria-label')).toContain(core.sources[s].short_name);
      if (prov.sourceIds.length) expect(chip.textContent).toContain(core.sources[prov.sourceIds[0]].short_name);
      if (prov.origin === 'simulated' || prov.origin === 'user-supplied') expect(chip.textContent).toContain(t('origin.' + prov.origin));
      if (prov.origin === 'site-derived') expect(chip.textContent).toContain(t('chip.derived', { source: '' }).trim());
      chip.click(); await new Promise((r) => setTimeout(r, 20));
      const panel = document.querySelector('[role="dialog"]') as HTMLElement;
      expect(panel).toBeTruthy(); expect(panel.textContent).toContain(t('trace.title')); expect(panel.textContent).toContain(t('origin.' + prov.origin + '.explain'));
      for (const s of prov.sourceIds) { expect(panel.textContent).toContain(core.sources[s].name); expect(panel.textContent).toContain(core.sources[s].license); }
      if (prov.sourceIds.length) expect(panel.querySelectorAll('a[href^="http"], a[href^="/"]').length).toBeGreaterThan(0);
      expect(panel.textContent).toContain(prov.snapshotId); // the route is the detailed view, which shows the raw id beside the date
      (panel.querySelector('button') as HTMLButtonElement).click(); await new Promise((r) => setTimeout(r, 10)); el.remove();
    });
  }
});

describe('simulation boundaries are enforced in code', () => {
  const walk = (d: string): string[] => readdirSync(d).flatMap((f) => { const p = join(d, f); return statSync(p).isDirectory() ? walk(p) : /\.(ts|tsx)$/.test(f) ? [p] : []; });
  const sim = walk(join(ROOT, 'src', 'sim'));
  it('the engine and worker never touch the reported-data layer or the network', () => {
    for (const f of sim.filter((x) => /sim\/(engine|worker)/.test(x))) {
      const s = readFileSync(f, 'utf8');
      expect(s, f).not.toMatch(/from ['"][^'"]*lib\/(data|app|series|prov)['"]/); expect(s, f).not.toMatch(/\bfetch\(|XMLHttpRequest|localStorage|new Function|\beval\(/);
    }
  });
  it('no fitting, calibration, estimation-from-data, nowcasting or forecasting functions exist', () => {
    for (const f of sim) {
      const names = Array.from(readFileSync(f, 'utf8').matchAll(/export (?:async )?(?:function|const) ([A-Za-z0-9_]+)/g)).map((m) => m[1]);
      for (const n of names) expect(n, f).not.toMatch(/fit|calibrat|nowcast|forecast|infer|estimateR|projectTo/i);
    }
    const en = JSON.parse(readFileSync(join(ROOT, 'src', 'i18n', 'locales', 'en.json'), 'utf8'));
    for (const [k, v] of Object.entries<string>(en)) if (/^(action|sim|tool|obs|ens|sweep|net|meta|build)\./.test(k)) expect(v, k).not.toMatch(/\b(fit the model|calibrate|estimate R|nowcast|forecast for|predict the)\b/i);
  });
  it('only the optional shape comparison reads reported data, and it never feeds the model', () => {
    const readers = sim.filter((f) => /lib\/data['"]/.test(readFileSync(f, 'utf8'))).map((f) => f.split('/src/')[1]);
    expect(readers).toEqual(['sim/ui/Sandbox.tsx']);
    const src = readFileSync(join(ROOT, 'src', 'sim', 'ui', 'Sandbox.tsx'), 'utf8');
    const shape = src.slice(src.indexOf('function ShapeComparison'));
    expect(shape).not.toMatch(/buildModel|setO\(|set\(\{|specFromParam|useRun/); expect(shape).toContain("t('shape.notice')"); expect(shape).toMatch(/new Date\(\)\.getUTCFullYear\(\) - 2/);
    expect(src).not.toMatch(/initial:\s*[^,}]*(ts\.|raw\.|reported)/);
  });
  it('specs cannot carry calendar dates for real places, and time is relative', () => {
    const model = readFileSync(join(ROOT, 'src', 'sim', 'engine', 'model.ts'), 'utf8');
    expect(model).toContain('unknown field'); expect(model).toContain('inventedStart');
    const en = JSON.parse(readFileSync(join(ROOT, 'src', 'i18n', 'locales', 'en.json'), 'utf8'));
    expect(en['sim.dayAxis']).toMatch(/relative/i); expect(en['sim.banner']).toMatch(/not a forecast, not fitted to data/i);
    for (const k of ['setting.town', 'setting.school', 'setting.city']) expect(en[k]).toMatch(/^A (town|school|city) of [\d,]+ people$/);
  });
  it('every simulation view, export and embed shows the banner or watermark', () => {
    const common = readFileSync(join(ROOT, 'src', 'sim', 'ui', 'common.tsx'), 'utf8');
    expect(common).toMatch(/<Chart [^>]*simulated/); expect(common).toContain("t('sim.simulated')"); expect(common).toContain("disclaimer: t('sim.banner')"); expect(common).toContain('ILLUSTRATIVE'.length ? "origin: 'simulated'" : '');
    const index = readFileSync(join(ROOT, 'src', 'sim', 'ui', 'index.tsx'), 'utf8');
    expect(index).toMatch(/tool !== 'basic' && <SimBanner \/>/);
    expect(readFileSync(join(ROOT, 'src', 'sim', 'ui', 'Sandbox.tsx'), 'utf8')).toMatch(/<SimBanner \/>/);
    expect(readFileSync(join(ROOT, 'src', 'embed', 'main.tsx'), 'utf8')).toMatch(/prov\?\.origin === 'simulated' && <div class="notice sim"/);
    const chart = readFileSync(join(ROOT, 'src', 'components', 'Chart.tsx'), 'utf8');
    expect(chart).toContain("t('sim.watermarkShort')"); expect(chart).toMatch(/simulated \|\| s\.dashed \? '7 4'/);
    // every chart drawn inside the sandbox goes through SimChartCard or passes `simulated`
    for (const f of sim.filter((x) => /sim\/ui\//.test(x))) { const s = readFileSync(f, 'utf8'); for (const m of s.matchAll(/<Chart\b[^>]*>/g)) if (!/ShapeComparison|reported/.test(s.slice(Math.max(0, m.index! - 300), m.index!))) expect(m[0], f).toMatch(/simulated/); }
  });
  it('presets carry citations with a verification status, and none invents a range', () => {
    expect(PRESETS.length).toBeGreaterThan(0);
    for (const p of PRESETS) {
      expect(p.source_id).toBe('literature'); expect(p.origin_type).toBe('simulated'); expect(p.citations.length).toBeGreaterThan(0);
      for (const c of p.citations) { expect(c.text.length).toBeGreaterThan(20); expect(c.verified === null || /^\d{4}-\d{2}-\d{2}$/.test(c.verified)).toBe(true); }
      if (p.r0Range) { expect(p.citations.some((c) => c.verified && c.doi)).toBe(true); expect(p.citations.map((c) => c.text).join(' ')).toMatch(new RegExp(`${p.r0Range[0]}[–-]${p.r0Range[1]}`)); }
      else expect(p.unverified).toContain('R0');
    }
    for (const c of METHOD_REFERENCES) expect(c.doi || c.url).toBeTruthy();
  });
});

describe('positioning and neutral wording', () => {
  const en = JSON.parse(readFileSync(join(ROOT, 'src', 'i18n', 'locales', 'en.json'), 'utf8')) as Record<string, string>;
  // The footer carried this statement too until the site owner removed it (2026-11-10); About and methodology still must.
  it('states plainly what the site is not, in About and methodology', () => {
    for (const k of ['about.not.p1', 'methodology.scope.p1']) { expect(en[k]).toMatch(/not a surveillance system|does not run surveillance/i); expect(en[k]).toMatch(/medical advice/i); }
  });
  it('signal flags and rankings use neutral language', () => {
    for (const [k, v] of Object.entries(en)) if (/^(flags|flagstatus|rank|status|overview|changes|event|outbreak)\./.test(k)) expect(v, k).not.toMatch(/\b(surge|outbreak detected|severe|dangerous|alarming)\b/i);
    expect(en['flags.text']).toBe('Reported counts are unusually high compared with this place’s recent baseline (method {method}).');
    expect(en['flags.neutral']).toMatch(/not alerts/); expect(en['status.no_recent_update.explain']).toMatch(/not a judgment/);
  });
});

describe('site search', async () => {
  const { entry, search, fold } = await import('../src/lib/search');
  const entries = [
    entry('disease', 'cholera', 'Cholera', 'disease/cholera', ['vibrio cholerae']),
    entry('disease', 'measles', 'Measles', 'disease/measles', ['rubeola']),
    entry('place', 'YEM', 'Yemen', 'place/YEM', ['YEM']),
    entry('place', 'CIV', 'Côte d’Ivoire', 'place/CIV', ['Ivory Coast', 'CIV']),
    entry('event', 'e1', 'Cholera · Yemen', 'outbreak/e1', ['Cholera']),
    entry('page', 'map', 'Map', 'map'),
  ];
  const run = (q: string) => search(q, entries, (d, p) => `${d} in ${p}`);
  it('a disease and a country together lead with the combined page', () => {
    const r = run('cholera yemen');
    expect(r[0]).toMatchObject({ kind: 'combo', label: 'Cholera in Yemen', path: 'place/YEM', params: { d: 'cholera' } });
    expect(run('yem chol')[0].kind).toBe('combo');
  });
  it('matches word starts, aliases and accents; every word must match', () => {
    expect(run('chol')[0]).toMatchObject({ kind: 'disease', path: 'disease/cholera' });
    expect(run('rubeola')[0].path).toBe('disease/measles');
    expect(run('cote')[0].path).toBe('place/CIV');
    expect(run('ivory')[0].path).toBe('place/CIV');
    expect(run('olera')).toEqual([]);            // not a word start
    expect(run('measles yemen zzz')).toEqual([]);
    expect(run('   ')).toEqual([]);
    expect(fold('Côte d’Ivoire')).toBe('cote d ivoire');
  });
});

describe('citations, event comparison and keyboard map movement', () => {
  it('a cited figure leads with its sentence and always carries source, caveat and a link', async () => {
    const { citeText } = await import('../src/lib/exporters');
    vi.stubGlobal('window', { location: { href: 'https://example.org/en/?d=measles', origin: 'https://example.org' } });
    const core = { sources: { who: { short_name: 'WHO test source', license: 'CC BY 4.0' } } } as unknown as Core;
    const prov: Prov = { title: 'Measles', origin: 'site-derived', sourceIds: ['who'], asOf: '2026-11-10', snapshotId: '20261112T001709Z' };
    const text = citeText(core, prov, 'Measles: world', 'Aug 2026', 'Measles, Aug 2026: 15,337.', '/en/place/FRA');
    const lines = text.split('\n');
    expect(lines[0]).toBe('Measles, Aug 2026: 15,337. Data as of 2026-11-10.');
    expect(text).toContain('Source: WHO test source; calculated by');
    expect(text).toContain('/en/place/FRA?snapshot=20261112T001709Z');
    expect(lines.length).toBe(4);
    // an event's date is when the notice was published, and is labelled as such
    expect(citeText(core, { ...prov, asOfKind: 'published' }, 't', undefined, 'S.').split('\n')[0]).toBe('S. Latest notice published 2026-11-10.');
    // without a sentence, the view's title leads
    expect(citeText(core, prov, 'Measles: world', 'Aug 2026').split('\n')[0]).toBe('Measles: world (Aug 2026). Data as of 2026-11-10.');
    vi.unstubAllGlobals();
  });

  it('event comparison reports new events and exactly which fields changed between two snapshots', async () => {
    const { diffEvents, eventStateAt } = await import('../src/workbench/logic');
    const st = (snapshot_id: string, o: Partial<{ status: string; cases: number | null; deaths: number | null; n_reports: number; countries: string[] }> = {}) =>
      ({ snapshot_id, status: 'reported', cases: null, deaths: null, n_reports: 1, last_report: '2026-11-01', countries: ['KEN'], ...o });
    const events = {
      same: { disease: 'measles', countries: ['KEN'], history: [st('20261101T000000Z')] },
      grew: { disease: 'cholera', countries: ['KEN'], history: [st('20261101T000000Z', { cases: 10 }), st('20261105T000000Z', { cases: 25, n_reports: 2 })] },
      born: { disease: 'mpox', countries: ['UGA'], history: [st('20261104T000000Z', { countries: ['UGA'] })] },
      later: { disease: 'polio', countries: ['NGA'], history: [st('20261120T000000Z')] },
    };
    expect(eventStateAt(events.grew.history, '20261103T000000Z')?.cases).toBe(10);
    expect(eventStateAt(events.born.history, '20261103T000000Z')).toBeNull();
    const d = diffEvents(events, '20261102T000000Z', '20261110T000000Z');
    expect(d.map((r) => r.event_id).sort()).toEqual(['born', 'grew']);
    expect(d.find((r) => r.event_id === 'born')!.kind).toBe('new');
    expect(d.find((r) => r.event_id === 'grew')!.what).toEqual(['cases', 'notices']);
    expect(diffEvents(events, '20261110T000000Z', '20261110T000000Z')).toEqual([]);
  });

  it('arrow keys move to the nearest country in that direction and stay put at the edge', async () => {
    const { nextInDirection } = await import('../src/components/StaticMap');
    const pts = [{ cx: 100, cy: 100 }, { cx: 140, cy: 105 }, { cx: 300, cy: 100 }, { cx: 110, cy: 160 }, { cx: 150, cy: 20 }];
    expect(nextInDirection(pts, 0, 'ArrowRight')).toBe(1);
    expect(nextInDirection(pts, 1, 'ArrowRight')).toBe(2);
    expect(nextInDirection(pts, 0, 'ArrowDown')).toBe(3);
    expect(nextInDirection(pts, 2, 'ArrowRight')).toBe(2);
    expect(nextInDirection(pts, 0, 'ArrowLeft')).toBe(0);
    expect(nextInDirection(pts, 1, 'ArrowUp')).toBe(4);
  });

  it('the grouping method shown in event provenance matches the pipeline', async () => {
    const { GROUPING } = await import('../src/components/Events');
    const py = readFileSync(join(ROOT, '..', 'pipeline', 'uo', 'events.py'), 'utf8');
    expect(Number(/MAX_NOTICE_COUNTRIES\s*=\s*(\d+)/.exec(py)![1])).toBe(GROUPING.max_notice_countries);
    const gm = /GROUP_METHOD\s*=\s*\{[^}]*\}/s.exec(py)![0];
    expect(/"version":\s*"(\d+)"/.exec(gm)![1]).toBe(GROUPING.version);
    expect(Number(/"max_gap_days":\s*(\d+)/.exec(gm)![1])).toBe(GROUPING.max_gap_days);
  });
});

describe('external timer (scheduler/)', () => {
  const SCHED = join(ROOT, '..', 'scheduler');
  const WF = join(ROOT, '..', '.github', 'workflows');
  it('its cron triggers, its plan and the fallback schedules in the workflows are the same', async () => {
    // @ts-ignore plain JavaScript module outside the site's TypeScript project
    const { PLAN, ALARM_CRON } = await import('../../scheduler/src/index.js');
    const crons = (text: string) => Array.from(text.matchAll(/"((?:[\d*,/-]+ ){4}[\d*,/-]+)"/g)).map((m) => m[1]);
    const toml = crons(readFileSync(join(SCHED, 'wrangler.toml'), 'utf8')).sort();
    expect(toml).toEqual([...Object.keys(PLAN), ALARM_CRON].sort());
    for (const [cron, plan] of Object.entries(PLAN) as [string, { workflow: string; inputs: Record<string, string> }][]) {
      const wf = readFileSync(join(WF, plan.workflow), 'utf8');
      const fallback = crons(wf.slice(0, wf.indexOf('workflow_dispatch')));
      // the notice check has a sparser fallback of its own, to save Actions minutes
      if (plan.workflow === 'check-notices.yml') expect(fallback).toHaveLength(1); else expect(fallback).toContain(cron);
      for (const input of Object.keys(plan.inputs)) expect(wf).toContain(`${input}:`);
    }
  });

  it('starts the planned workflow on main, retries a server error once, and reports a refused token without retrying', async () => {
    // @ts-ignore plain JavaScript module outside the site's TypeScript project
    const { dispatch, planFor } = await import('../../scheduler/src/index.js');
    const env = { GITHUB_TOKEN: 'test-token', GITHUB_REPOSITORY: 'example/repo' };
    const calls: { url: string; init: any }[] = [];
    const answer = (statuses: number[]) => async (url: string, init: any) => { calls.push({ url, init }); const s = statuses.shift()!; return { status: s, text: async () => 'body' } as any; };
    expect(await dispatch(env, planFor('17 17 * * *'), answer([204]))).toBe(204);
    expect(calls[0].url).toBe('https://api.github.com/repos/example/repo/actions/workflows/update-data.yml/dispatches');
    expect(JSON.parse(calls[0].init.body)).toEqual({ ref: 'main', inputs: { only_if_changed: 'true' } });
    expect(calls[0].init.headers.authorization).toBe('Bearer test-token');
    calls.length = 0;
    expect(await dispatch(env, planFor('17 5 * * *'), answer([502, 204]))).toBe(204);
    expect(calls.length).toBe(2);
    calls.length = 0;
    await expect(dispatch(env, planFor('17 5 * * *'), answer([401, 204]))).rejects.toThrow(/did not start update-data.yml: 401/);
    expect(calls.length).toBe(1);
    await expect(dispatch({}, planFor('17 5 * * *'), answer([204]))).rejects.toThrow(/not configured/);
    expect(planFor('0 0 * * *')).toBeNull();
  });
});

describe('alarm when the live site is not updated (scheduler/)', () => {
  const env = { GITHUB_TOKEN: 't', GITHUB_REPOSITORY: 'example/repo', MANIFEST_URL: 'https://example.org/manifest.json', MAX_AGE_HOURS: '36' };
  const now = Date.parse('2026-12-24T12:00:00Z');
  const world = (o: { written?: string; status?: number; open?: string[]; create?: number }) => {
    const posts: { url: string; body: any }[] = [];
    const f = async (url: string, init: any = {}) => {
      if (url === env.MANIFEST_URL) return { ok: (o.status ?? 200) === 200, status: o.status ?? 200, json: async () => ({ generated_at: o.written }) } as any;
      if (init.method === 'POST') { posts.push({ url, body: JSON.parse(init.body) }); const s = url.includes('github') ? o.create ?? 201 : 200; return { ok: s < 300, status: s } as any; }
      return { ok: true, status: 200, json: async () => (o.open ?? []).map((title) => ({ title })) } as any;
    };
    return { f, posts };
  };
  it('stays silent while data is fresh and opens one issue when it is not', async () => {
    // @ts-ignore plain JavaScript module outside the site's TypeScript project
    const { checkLiveSite, ALARM_TITLE } = await import('../../scheduler/src/index.js');
    const fresh = world({ written: '2026-12-23T05:30:00Z' });
    expect(await checkLiveSite(env, now, fresh.f)).toBe('fresh');
    expect(fresh.posts).toHaveLength(0);
    const old = world({ written: '2026-12-22T05:30:00Z' });
    expect(await checkLiveSite(env, now, old.f)).toMatch(/alarm \(github\): The data on the live site is 55 hours old/);
    expect(old.posts[0].body.title).toBe(ALARM_TITLE);
    const again = world({ written: '2026-12-22T05:30:00Z', open: [ALARM_TITLE] });
    await checkLiveSite(env, now, again.f);
    expect(again.posts).toHaveLength(0);
  });
  it('speaks up when the site cannot be read, and uses the webhook when GitHub refuses', async () => {
    // @ts-ignore plain JavaScript module outside the site's TypeScript project
    const { checkLiveSite } = await import('../../scheduler/src/index.js');
    expect(await checkLiveSite(env, now, world({ status: 500 }).f)).toMatch(/status 500/);
    const refused = world({ status: 500, create: 401 });
    expect(await checkLiveSite({ ...env, ALARM_WEBHOOK_URL: 'https://hooks.example.org/x' }, now, refused.f)).toMatch(/alarm \(webhook\)/);
    await expect(checkLiveSite(env, now, world({ status: 500, create: 401 }).f)).rejects.toThrow(/could not be delivered/);
  });
});

describe('home map period note', () => {
  it('names the latest complete period and how far the next one has filled in', async () => {
    await loadLocale('en');
    const { periodNote } = await import('../src/pages/Overview');
    const ov = { anchor: '2026-08-01', period_type: 'M', incomplete_from: '2026-09-01', global: { p: ['2026-07-01', '2026-08-01', '2026-09-01', '2026-10-01'], v: [1, 2, 3, 4], n: [129, 131, 60, 2] } } as any;
    const note = periodNote(ov, 143.2);
    expect(note).toContain('Latest complete period: Aug 2026.');
    expect(note).toContain('Sep 2026 has reports from 60 of about 143 countries');
    // no later period, or no usual-reporter count: only the first sentence
    expect(periodNote({ ...ov, incomplete_from: '2027-01-01' }, 143)).toBe('Latest complete period: Aug 2026.');
    expect(periodNote(ov, null)).toBe('Latest complete period: Aug 2026.');
  });
});

describe('home summary, update history, weekly briefing, exported images', () => {
  it('the summary leads with events that name a country, keeping list order otherwise', async () => {
    const { summaryEvents } = await import('../src/pages/Overview');
    const ev = (id: string, countries: string[], disease = 'measles') => ({ id, countries, disease, cases: null });
    const list = [ev('vague1', []), ev('named1', ['KEN']), ev('other', ['UGA'], 'other'), ev('vague2', []), ev('named2', ['COD', 'UGA']), ev('named3', ['PER'])];
    expect(summaryEvents(list).map((e) => e.id)).toEqual(['named1', 'named2', 'named3']);
    expect(summaryEvents(list.slice(0, 3)).map((e) => e.id)).toEqual(['named1', 'vague1', 'other']);
    expect(summaryEvents([])).toEqual([]);
  });

  it('the update history summary counts recent runs, publications and runs with a failed source', async () => {
    const { runSummary } = await import('../src/pages/InfoPages');
    const now = Date.parse('2026-11-18T12:00:00Z');
    const run = (at: string, published: boolean, failed: string[] = []) => ({ at, published, snapshot_id: published ? 'S' : null, sources_checked: 19, failed: failed.map((d) => ({ dataset_id: d, error: 'x' })), seconds: 90 });
    const s = runSummary([run('2026-11-01T05:17:00Z', true), run('2026-11-17T05:17:00Z', true), run('2026-11-17T11:17:00Z', false, ['who_flunet_weekly']), run('2026-11-18T05:17:00Z', false)], now);
    expect(s).toEqual({ n: 3, published: 1, withFailure: 1, hoursSinceLast: 7 });
    expect(runSummary([], now)).toEqual({ n: 0, published: 0, withFailure: 0, hoursSinceLast: null });
  });

  it('a week id reads as a week number and year', async () => {
    const { weekTitle } = await import('../src/pages/Policies');
    expect(weekTitle('2026-W47')).toEqual({ n: 47, year: '2026' });
    expect(weekTitle('2027-W01')).toEqual({ n: 1, year: '2027' });
  });

  it('every exported image ends with the same band: the mark, the site name, the data date and the address', async () => {
    const { MARK_PATH } = await import('../src/lib/theme');
    const svg = composeExportSVG({ svg: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50"></svg>', width: 700, height: 300 },
      { title: 'T', sourceLine: 'Source: X', licenseLine: 'License: Y', asOf: '2026-11-18', shortUrl: 'example.org' });
    const tail = svg.slice(svg.lastIndexOf('<line'));
    expect(tail).toContain('Understanding Outbreaks');
    expect(tail).toContain('Data as of 2026-11-18 · example.org');
    expect(tail).toContain(MARK_PATH);
    expect(svg).toContain('Source: X');
  });
});

describe('context for a figure: the same period in earlier years, and the range over a year', () => {
  it('ISO weeks follow the Thursday rule across year boundaries', async () => {
    const { isoWeek } = await import('../src/lib/series');
    expect(isoWeek('2026-10-19')).toEqual({ year: 2026, week: 43 });
    expect(isoWeek('2024-12-30')).toEqual({ year: 2025, week: 1 });     // Monday of ISO week 1 of 2025
    expect(isoWeek('2020-12-28')).toEqual({ year: 2020, week: 53 });
    expect(isoWeek('2021-01-04')).toEqual({ year: 2021, week: 1 });
  });

  it('finds the same ISO week or month in earlier years and keeps a missing year visible', async () => {
    const { samePeriodPastYears } = await import('../src/lib/series');
    const p = ['2023-10-23', '2024-10-21', '2025-10-13', '2025-10-20', '2026-10-19'];
    const v = [11505, 5452, 1, 12143, 17668];
    const w = samePeriodPastYears(p, v, '2026-10-19', 'W', 4);
    expect(w.map((x) => [x.year, x.period, x.value])).toEqual([[2025, '2025-10-20', 12143], [2024, '2024-10-21', 5452], [2023, '2023-10-23', 11505], [2022, '', null]]);
    const m = samePeriodPastYears(['2024-08-01', '2025-08-01', '2026-08-01'], [5, null, 9], '2026-08-01', 'M', 3);
    expect(m.map((x) => [x.year, x.value])).toEqual([[2025, null], [2024, 5], [2023, null]]);
    expect(samePeriodPastYears(['2024-01-01'], [1], '2024-01-01', 'Y')).toEqual([]);
    // week 53 is compared with week 52 of a year that has no week 53
    expect(samePeriodPastYears(['2019-12-23', '2020-12-28'], [7, 8], '2020-12-28', 'W', 1)[0]).toMatchObject({ period: '2019-12-23', value: 7 });
  });

  it('reports the highest and lowest complete period of a window, ignoring gaps', async () => {
    const { rangeOver } = await import('../src/lib/series');
    const p = ['a', 'b', 'c', 'd', 'e']; const v = [50, null, 3, 9, 4];
    expect(rangeOver(p, v, 4, 4)).toEqual({ hi: { period: 'd', value: 9 }, lo: { period: 'c', value: 3 }, n: 3 });
    expect(rangeOver(p, v, 4, 5)!.hi).toEqual({ period: 'a', value: 50 });
    expect(rangeOver(p, [null, null, null, null, 4], 4, 5)).toBeNull();
  });
});

describe('changes shown in a weekly briefing', () => {
  const m = { disease: 'd', iso3: 'AAA', period: '2026-11-30', value: 500, prev_period: '2026-11-23', change_pct: 400, abs_change: 400 };
  const type = (k: string) => ({ w: 'W', y: 'Y' }[k]);
  it('never lists yearly figures or a previous figure the source did not state', async () => {
    const { shownMovers } = await import('../src/lib/series');
    expect(shownMovers([{ ...m, skey: 'w', prev_value: 100 }, { ...m, skey: 'y', prev_value: 100 }, { ...m, skey: 'w' }, { ...m, skey: 'gone', prev_value: 100 }], type)).toHaveLength(1);
  });
});

describe('found by the design review of 24 December 2026', () => {
  it('search answers natural phrases, and never drops the only word', async () => {
    const { entry, search } = await import('../src/lib/search');
    const list = [entry('disease', 'ebola', 'Ebola disease', 'disease/ebola'), entry('place', 'KEN', 'Kenya', 'place/KEN'), entry('page', 'outbreaks', 'Outbreaks', 'outbreaks')];
    const top = (q: string) => search(q, list, (d, p) => `${d} in ${p}`)[0]?.label;
    expect(top('is there ebola')).toBe('Ebola disease');
    expect(top('ebola outbreak in kenya')).toBe('Ebola disease in Kenya');
    expect(top('hay ébola')).toBe('Ebola disease');
    expect(top('outbreaks')).toBe('Outbreaks');
    expect(top('zzz')).toBeUndefined();
    // full country names that share words with a disease ("Crimean-Congo haemorrhagic fever")
    const congo = [entry('disease', 'cchf', 'Crimean-Congo haemorrhagic fever', 'disease/cchf'), entry('place', 'COG', 'Republic of the Congo', 'place/COG'),
      entry('place', 'COD', 'DR Congo', 'place/COD', ['Democratic Republic of the Congo', 'DRC']), entry('place', 'LAO', "Lao People's Democratic Republic", 'place/LAO'), entry('disease', 'ebola', 'Ebola disease', 'disease/ebola')];
    const first = (q: string) => search(q, congo, (d, p) => `${d} in ${p}`)[0]?.path;
    expect(first('republic of the congo')).toBe('place/COG');
    expect(first('democratic republic of the congo')).toBe('place/COD');
    expect(search('drc ebola', congo, (d, p) => `${d} in ${p}`)[0]?.label).toBe('Ebola disease in DR Congo');
  });

  it('dates a source that is a notice as published, never as the date of the data', async () => {
    const { suggestedCitation } = await import('../src/lib/prov');
    const core = { sources: {} } as any; const base = { title: 'T', origin: 'site-derived', sourceIds: ['x'], asOf: '2026-12-18', snapshotId: 's' } as any;
    expect(suggestedCitation(core, { ...base, asOfKind: 'published' })).toContain('Latest notice published 2026-12-18.');
    expect(suggestedCitation(core, base)).toContain('Data as of 2026-12-18.');
  });

  it('a count read from a notice is dated as the notice, not as the day the figure describes', () => {
    for (const f of ['src/pages/OutbreakPages.tsx', 'src/components/Events.tsx']) expect(readFileSync(join(__dirname, '..', f), 'utf8')).not.toContain('chip.asOf');
  });

  it('names countries where the outbreak has ended, and nothing for data written before that was listed', async () => {
    const { h, render } = await import('preact'); const { OverIn } = await import('../src/components/Events'); const { AppCtx } = await import('../src/components/SourceChip');
    const core = { places: { NGA: { iso3: 'NGA', iso2: 'NG', name: 'Nigeria' } } };
    const show = (e: any) => { const el = document.createElement('div'); render(h(AppCtx.Provider, { value: { core, route: {} } as any }, h(OverIn, { e })), el); return el.textContent; };
    expect(show({ status: 'reported', countries_over: ['NGA'] })).toBe('Declared over in Nigeria');
    expect(show({ status: 'reported' })).toBe('');
  });
});

describe('dates taken from official notices', () => {
  it('keep that wording in captions and downloaded images', () => {
    const core = { sources: {} } as any;
    const p: Prov = { title: 'T', origin: 'site-derived', sourceIds: ['x'], asOf: '2026-12-18', asOfKind: 'published', snapshotId: 's' };
    const svg = composeExportSVG({ svg: '<svg width="100" height="50" viewBox="0 0 100 50"></svg>', width: 100, height: 50 } as any, imageMeta(core, p, 'T'));
    for (const out of [caption(core, p, 'T'), String((svg as any).svg ?? svg)]) { expect(out).toContain('Latest notice published 2026-12-18'); expect(out).not.toContain('Data as of'); }
  });
  it('are always marked as notice dates, never as retrieval dates', async () => {
    const { readFileSync, readdirSync } = await import('node:fs');
    const files = ['src/pages', 'src/components'].flatMap((d) => readdirSync(d).filter((f) => f.endsWith('.tsx')).map((f) => `${d}/${f}`));
    const lines = files.flatMap((f) => readFileSync(f, 'utf8').split('\n').filter((l) => /asOf: [^,]*last_report/.test(l)).map((l) => ({ f, l })));
    expect(lines.length).toBeGreaterThan(2);
    for (const { f, l } of lines) expect(l, f).toContain("asOfKind: 'published'");
  });
});

describe('what happened, in data written before the sentence was read', () => {
  it('says nothing about a notice nobody has read for a sentence, and says so when one was read without result', async () => {
    const { h, render } = await import('preact'); const { EventWhat } = await import('../src/components/Events'); const { AppCtx } = await import('../src/components/SourceChip');
    const show = (e: any) => { const el = document.createElement('div'); render(h(AppCtx.Provider, { value: { core: { sources: {} }, route: {} } as any }, h(EventWhat, { e })), el); return el.textContent; };
    expect(show({ cases: null })).toBe('');
    expect(show({ cases: null, what: null })).toContain('does not say in one short sentence');
  });
});

describe('charts: found by the visualization review of 25 December 2026', () => {
  const series = (id: string, v: (number | null)[], extra = {}): SeriesData => ({ id, label: id, p: v.map((_, i) => `2026-${String(i + 1).padStart(2, '0')}-01`), v, ptype: 'M', ...extra });
  const draw = async (props: any) => {
    const { Chart } = await import('../src/components/Chart');
    const el = document.createElement('div'); document.body.append(el);
    render(h(Chart, { ariaLabel: 'x', ...props }), el);
    return el;
  };

  it('a downloaded image names its lines and explains the hatching', async () => {
    const { serializeSvg } = await import('../src/lib/exporters');
    const el = await draw({ series: [series('Kenya', [1, 2, 3], { incompleteFrom: '2026-03-01' }), series('Nigeria', [3, 2, 1])] });
    const inner = serializeSvg(el.querySelector('svg')!);
    expect(inner.key!.map((k) => k.label)).toEqual(['Kenya', 'Nigeria', t('chart.incomplete')]);
    expect(inner.svg).not.toContain('data-key');
    const out = composeExportSVG(inner, { title: 'T', sourceLine: 'S', licenseLine: 'L', asOf: null, shortUrl: 'u' });
    for (const x of ['Kenya', 'Nigeria', t('chart.incomplete')]) expect(out).toContain(`>${x}</text>`);
    const one = serializeSvg((await draw({ series: [series('Kenya', [1, 2, 3])] })).querySelector('svg')!);
    expect(one.key).toEqual([]);   // one line is named by the title
  });

  it('shows how many countries are behind a world total', async () => {
    const el = await draw({ series: [series('world', [10, 20, 5], { n: [140, 143, 22] })] });
    expect(el.querySelectorAll('[data-testid="reporting-strip"] rect').length).toBe(3);
    expect(el.textContent).toContain('143');
    expect((await draw({ series: [series('a', [1, 2])] })).querySelector('[data-testid="reporting-strip"]')).toBeNull();
    expect(applyTransforms(series('w', [1, 2, 3], { n: [7, 8, 9], incompleteFrom: '2026-03-01' }), { ...NO_TRANSFORMS, excludeIncomplete: true }).n).toEqual([7, 8]);
  });

  it('a week of the year that is still being reported is not drawn as a full one', async () => {
    const mk = (at?: number) => ({ ...series('2026', [5, 6, 1]), p: ['1', '2', '3'], incompleteAt: at });
    const solid = (el: Element) => el.querySelectorAll('svg path[stroke-width="2"]')[0].getAttribute('d')!.match(/[ML]/g)!.length;
    expect(solid(await draw({ series: [mk()], xMode: 'index' }))).toBe(3);
    expect(solid(await draw({ series: [mk(3)], xMode: 'index' }))).toBe(2);
  });

  it('lines after the fourth also differ by pattern, and gaps in a running total are counted', async () => {
    const { patternFor } = await import('../src/components/Chart'); const { gapsInside } = await import('../src/lib/transforms');
    expect([0, 3].map(patternFor)).toEqual([undefined, undefined]);
    expect(new Set([0, 4, 8].map(patternFor)).size).toBe(3);
    expect(patternFor(4)).not.toBe('7 4');   // the simulation pattern
    expect(gapsInside([null, 1, null, null, 2, null])).toBe(2);
    expect(gapsInside([null, null])).toBe(0);
  });
});

describe('home page columns', () => {
  it('lists as many outbreaks under the map as fit, and never goes back and forth', async () => {
    const { rowsToFill } = await import('../src/pages/Overview');
    expect(rowsToFill(6, 520, 170, 6, 20)).toBe(9);      // three more fit
    expect(rowsToFill(9, 10, 170, 6, 20)).toBe(9);       // done
    expect(rowsToFill(9, -169, 170, 6, 20)).toBe(9);     // less than one row too long: stay
    expect(rowsToFill(9, -400, 170, 6, 20)).toBe(7);
    expect(rowsToFill(6, -4000, 170, 6, 20)).toBe(6);
    expect(rowsToFill(6, 9999, 170, 6, 14)).toBe(14);
    expect(rowsToFill(6, 500, 0, 6, 20)).toBe(6);
    expect(rowsToFill(6, 500, 170, 3, -2)).toBe(1);     // measured before the list arrived: never empties it
  });
});

describe('weekly regional map', () => {
  it('adds up four weeks only when all four have a report', async () => {
    const { windowSum, lastComplete } = await import('../src/components/RegionsWeekly');
    expect(windowSum([1, 2, 3, 4, 5], 4)).toBe(14);
    expect(windowSum([1, null, 3, 4, 5], 4)).toBeNull();
    expect(windowSum([1, 2], 1)).toBeNull();
    expect(lastComplete({ periods: ['2026-01-05', '2026-01-12', '2026-01-19'], incomplete_from: '2026-01-19' })).toBe(1);
  });
  it('lists the newest reports first and does not rank countries by count', async () => {
    const { recentRows } = await import('../src/components/Recent');
    const p = (to: string, value: number) => ({ skey: 'k', period_type: 'M', from: to, to, n_periods: 1, value, year_before: null });
    const f = { disease: 'x', source_ids: [], method: { name: 'recent_reports', version: '1' }, places: { B: p('2026-10-01', 9), A: p('2026-10-01', 1), C: p('2026-11-01', 0) } };
    expect(recentRows(f, (k) => k).map((r) => r[0])).toEqual(['C', 'A', 'B']);
  });
});
