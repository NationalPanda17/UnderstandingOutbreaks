/** The figures come first on the interactive map: the basemap's tiles and label fonts are larger than the country shapes,
 *  and loading them first left an empty box on screen for seconds on a slow connection. */
import { h, render } from 'preact';
import { expect, it, vi } from 'vitest';

const maps: any[] = [];
vi.mock('maplibre-gl/dist/maplibre-gl.css', () => ({}));
vi.mock('maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url', () => ({ default: 'worker.js' }));
vi.mock('../src/lib/app', async (original) => { const app = await original<any>(); return { ...app, SITE: { ...app.SITE, basemapUrl: 'https://tiles.test/world.pmtiles', basemapGlyphsUrl: 'https://tiles.test/{fontstack}/{range}.pbf' } }; });
vi.mock('maplibre-gl', () => {
  class Map {
    handlers: Record<string, ((e?: any) => void)[]> = {}; sources: Record<string, any> = {}; layers: any[] = [];
    keyboard = { enable() {} }; canvas = document.createElement('canvas');
    constructor(options: any) { maps.push(this); this.sources = { ...options.style.sources }; this.layers = [...options.style.layers]; }
    on(type: string, a: any, b?: any) { (this.handlers[b ? `${type}:${a}` : type] ??= []).push(b ?? a); return this; }
    once(type: string, f: any) { const g = (e: any) => { this.off(type, g); f(e); }; return this.on(type, g); }
    off(type: string, f: any) { this.handlers[type] = (this.handlers[type] ?? []).filter((x) => x !== f); return this; }
    fire(type: string, e?: any) { [...(this.handlers[type] ?? [])].forEach((f) => f(e)); }
    addControl() {} addImage() {} setProjection() {} setFeatureState() {} remove() {} removeLayer() {} removeSource() {} easeTo() {} jumpTo() {}
    addSource(id: string, s: any) { if (this.sources[id]) throw new Error(`source ${id} added twice`); this.sources[id] = { ...s, setData() {} }; }
    addLayer(l: any, before?: string) {
      const at = before ? this.layers.findIndex((x) => x.id === before) : this.layers.length;
      if (at < 0) throw new Error(`no layer ${before}`);
      this.layers.splice(at, 0, l);
    }
    getSource(id: string) { return this.sources[id]; } getLayer(id: string) { return this.layers.find((l) => l.id === id); }
    getStyle() { return { layers: this.layers }; } getCanvas() { return this.canvas; }
    getCenter() { return { lng: 15, lat: 18 }; } getZoom() { return 1.1; } isSourceLoaded() { return false; }
  }
  return { Map, NavigationControl: class {}, setWorkerUrl() {}, addProtocol() {} };
});

it('draws the country shapes before it asks for the basemap, and then puts the basemap around them', async () => {
  (HTMLCanvasElement.prototype as any).getContext = () => new Proxy({}, { get: (_t, k) => (k === 'getImageData' ? () => ({}) : () => {}), set: () => true });
  const { default: MapView } = await import('../src/components/MapView');
  const root = document.createElement('div'); document.body.append(root);
  render(h(MapView as any, { values: { FRA: 3 } }), root);
  await vi.waitFor(() => expect(maps).toHaveLength(1));
  await vi.waitFor(() => expect(Object.keys(maps[0].handlers)).toContain('moveend'));
  expect(maps[0].sources.countries).toBeUndefined();
  maps[0].fire('style.load');
  expect(maps[0].sources.countries?.data).toMatch(/boundaries\.geojson$/);
  // nothing from the basemap competes with the shapes until they are on screen
  expect(maps[0].sources.protomaps).toBeUndefined();
  maps[0].fire('idle');
  await vi.waitFor(() => expect(maps[0].sources.protomaps?.url).toBe('pmtiles://https://tiles.test/world.pmtiles'));
  const ids: string[] = maps[0].layers.map((l: any) => l.id);
  const basemap = maps[0].layers.filter((l: any) => l.source === 'protomaps');
  const at = (l: any) => ids.indexOf(l.id);
  const land = basemap.filter((l: any) => l.type !== 'symbol'), names = basemap.filter((l: any) => l.type === 'symbol');
  expect(land.length).toBeGreaterThan(0); expect(names.length).toBeGreaterThan(0);
  expect(Math.max(...land.map(at))).toBeLessThan(ids.indexOf('c-fill'));
  expect(Math.min(...names.map(at))).toBeGreaterThan(ids.indexOf('c-sel'));
  expect(Math.max(...names.map(at))).toBeLessThan(ids.indexOf('l-line'));
  expect(basemap.some((l: any) => l['source-layer'] === 'boundaries')).toBe(false);
  render(null, root);
});
