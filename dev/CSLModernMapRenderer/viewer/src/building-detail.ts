import type {ExpressionSpecification, Map as MapLibreMap, GeoJSONSource} from 'maplibre-gl';

export const BUILDING_FILL_ZOOM = [12.5, 12.75] as const;
export const BUILDING_OUTLINE_ZOOM = [14, 14.25] as const;

export function fadeByZoom([start, full]: readonly [number, number],
                           hidden: number | string, shown: number | string | ExpressionSpecification): ExpressionSpecification {
  return ['interpolate', ['linear'], ['zoom'], start, hidden, full, shown];
}

// Keep the search and navigation collection complete. Only tile workers receive
// a subset. The minimum zoom filter also applies on the way back out.
export function splitBuildings(map: MapLibreMap, features: GeoJSON.Feature[], fail: (error: unknown) => void, onStopOnly = false) {
  const base: GeoJSON.Feature[] = [];
  const cells = new Map<string, {z: number; west: number; east: number; north: number; south: number; items: GeoJSON.Feature[]}>();
  for (const feature of features) {
    const z = feature.properties?.minDisplayZoom;
    const shape = feature.geometry;
    if (!z || shape.type !== 'Polygon') { base.push(feature); continue; }
    const ring = shape.coordinates[0];
    const key = [z, Math.floor(ring[0][0]*200), Math.floor(ring[0][1]*200)].join('/');
    let cell = cells.get(key);
    if (!cell) {
      cell = {z, west: Infinity, east: -Infinity, north: -Infinity, south: Infinity, items: []};
      cells.set(key, cell);
    }
    cell.items.push(feature);
    for (const [x,y] of ring) {
      cell.west = Math.min(cell.west,x); cell.east = Math.max(cell.east,x);
      cell.south = Math.min(cell.south,y); cell.north = Math.max(cell.north,y);
    }
  }
  let timer = 0, last = 0, stopped = false, busy = false, again = false;
  function schedule() {
    clearTimeout(timer);
    const delay = map.isMoving() ? Math.min(95, Math.max(0, last + 650 - performance.now())) : 0;
    timer = window.setTimeout(load, delay);
  }
  function stop() {
    stopped = true;
    clearTimeout(timer);
    map.off('move', schedule); map.off('moveend', schedule); map.off('resize', schedule);
  }
  async function load() {
    if (onStopOnly && map.isMoving()) return;
    if (map.getZoom() < BUILDING_FILL_ZOOM[0]) return;
    if (busy) { again = true; return; }
    const source = map.getSource<GeoJSONSource>('buildings');
    if (!source || stopped) return;
    last = performance.now();
    const b = map.getBounds();
    const dx = (b.getEast()-b.getWest())*.23+.0015, dy = (b.getNorth()-b.getSouth())*.23+.0015;
    let level = Math.floor(map.getZoom());
    if (map.getPitch()) for (const t of map.coveringTiles({tileSize:512, maxzoom:18}))
      level = Math.max(level, t.canonical.z);
    const add: GeoJSON.Feature[] = [];
    for (const [key,c] of cells) {
      if (c.z > level || c.west > b.getEast()+dx || c.east < b.getWest()-dx ||
          c.south > b.getNorth()+dy || c.north < b.getSouth()-dy) continue;
      add.push(...c.items);
      cells.delete(key);
    }
    if (!add.length) return;
    busy = true;
    try { await source.updateData({add}); }
    catch (error) { if (!stopped) { stop(); fail(error); } }
    finally {
      busy = false;
      if (!cells.size) stop();
      if (!stopped && again) { again = false; schedule(); }
    }
  }
  if (!onStopOnly) map.on('move', schedule);
  map.on('moveend', schedule); map.on('resize', schedule);
  schedule();
  return {base, stop};
}
