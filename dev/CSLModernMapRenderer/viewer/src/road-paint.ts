import {metersPerPixelAtZero} from './routing/geometry';
import type {ExpressionSpecification as Expr} from 'maplibre-gl';
import {trafficRamp} from './traffic-paint';

type RoadPaint = { fill: string; border: string; lineWidth: number; borderPx: number; dash?: number[] | null; enabled: boolean };
export type RoadTheme = { background: string; sizeContract: 'pixel-v2'; opacity?: number; levels: Record<string, RoadPaint> };

type Theme = RoadTheme | undefined;
export type RoadLayer = {id: string; role: string; rank?: number; type: 'line' | 'fill';
  paint: 'border' | 'fill'; flatOrder?: number; physicalAxis?: boolean};

// 每层级先画外沿再画路面。回退组按 sortKey 排序，保留原生路面与中心线的覆盖顺序。
const roles = [
  ['road-surface', 'road-boundary', 'road-surface'],
  ['road', 'road-edge', 'road-edge'],
  ['road-axis', 'road-axis', 'road-axis'],
  ['road-piece', 'road-piece', 'road-piece'],
  ['road-transition', 'road-transition', 'road-transition'],
] as const;
export function buildRoadLayers(features: {properties?: any; lod?: {district?: unknown}}[]): RoadLayer[] {
  const ranks = new Map<number, Map<number | undefined, Set<string>>>();
  for (const {properties: p, lod} of features) {
    const rank = Number(p?.rank ?? 0);
    if (!ranks.has(rank)) ranks.set(rank, new Map([[undefined, new Set()]]));
    const orders = ranks.get(rank)!;
    orders.get(undefined)!.add(p?.geometryRole);
    if (lod?.district) orders.get(undefined)!.add('road-axis');
    if (p?.flatGroup === undefined) continue;
    if (!orders.has(p.sortKey)) orders.set(p.sortKey, new Set());
    orders.get(p.sortKey)!.add(p.geometryRole);
    if (lod?.district) orders.get(p.sortKey)!.add('road-axis');
  }
  const layers: RoadLayer[] = [];
  for (const [rank, orders] of [...ranks].sort(([a], [b]) => a-b)) {
    const suffix = rank === 0 ? '' : `-rank-${rank}`;
    const variants = [...orders].sort(([a], [b]) => (a ?? -Infinity) - (b ?? -Infinity));
    for (const paint of ['border', 'fill'] as const) {
      for (const [flatOrder, present] of variants) {
        for (const [base, border, fill] of roles) {
          const role = paint === 'border' ? border : fill;
          if (!present.has(role)) continue;
          const id = base + (paint === 'border' ? '-casing' : '-fill') + suffix;
          layers.push({id: flatOrder === undefined ? id : `${id}-flat-${flatOrder}`, role, rank, paint,
            type: role === 'road-surface' ? 'fill' : 'line', flatOrder});
        }
      }
    }
  }
  return layers;
}

function roadToken(theme: Theme, field: keyof RoadPaint, fallback: string | number | boolean): Expr {
  const key = field === 'enabled' ? ['coalesce', ['get', 'sourceStyleKey'], ['get', 'styleKey']] : ['get', 'styleKey'];
  const value: unknown[] = ['match', key];
  for (const [name, paint] of Object.entries(theme?.levels ?? {})) value.push(name, paint[field]);
  value.push(fallback);
  return value as Expr;
}
function enabled(theme: Theme): Expr { return ['==', roadToken(theme, 'enabled', true), true]; }
export function roadFilter(theme: Theme, layer: RoadLayer, bridgeIds?: number[]): Expr {
  const filter: Expr = ['all', enabled(theme), ['==', ['get', 'geometryRole'], layer.role]];
  if (layer.rank !== undefined) {
    filter.push(['==', ['coalesce', ['get', 'rank'], 0], layer.rank],
      layer.flatOrder === undefined ? ['!', ['has', 'flatGroup']]
        : ['all', ['has', 'flatGroup'], ['==', ['get', 'sortKey'], layer.flatOrder]]);
  }
  if (bridgeIds) {
    filter.push(['!=', ['get', 'mode'], 'tunnel']);
    // 路口会借用相邻道路的颜色，按原始路段同时移除已立体化的面、边线和过渡片。
    if (bridgeIds.length) filter.push(['match', ['get', 'roadId'], bridgeIds, false, true]);
  }
  return filter;
}
export function roadColor(theme: Theme, layer: RoadLayer): Expr {
  const {paint} = layer;
  if (layer.role === 'road-axis' && paint === 'fill') {
    return ['case', ['any', ['has', 'physicalWidth'], ['==', ['get', 'level'], 'highway']],
      roadToken(theme, 'fill', '#A4ADBD'),
      roadToken(theme, 'border', '#ADB6C2')];
  }
  return roadToken(theme, paint, paint === 'border' ? '#c3c8d2' : '#fff');
}
export function roadWidth(theme: Theme, layer: RoadLayer, zoom?: number): Expr {
  if (layer.role === 'road-axis') {
    const width: Expr = layer.paint === 'border' ? ['case', ['==', ['get', 'level'], 'highway'], 3.25, 0]
      : ['match', ['get', 'level'], 'highway', 2.25, 'main', 1.5, 1.125];
    if (zoom === undefined) return width;
    const physical: Expr = ['max', 1, ['*', ['get', 'physicalWidth'], 2 * pixelsPerMeter(zoom)]];
    return ['case', ['has', 'physicalWidth'],
      layer.paint === 'border' ? ['+', physical, roadToken(theme, 'borderPx', 0)] : physical,
      width];
  }
  if (layer.role === 'road-boundary') return roadToken(theme, 'borderPx', 0);
  const width = roadToken(theme, 'lineWidth', 0);
  return layer.paint === 'border' ? ['+', width, roadToken(theme, 'borderPx', 0)] : width;
}

const pixelsPerMeter = (z: number) => 2 ** z / (2 * metersPerPixelAtZero);
const zoomStops = Array.from({length: 25}, (_, z) => z);
function byZoom(value: (z: number) => Expr, stops = zoomStops): Expr {
  return ['interpolate', ['exponential', 2], ['zoom'], ...stops.flatMap(z => [z, value(z)])] as Expr;
}
export function navigationWidth(theme: Theme, casing: boolean, alternative = false): Expr {
  const width = roadToken(theme, 'lineWidth', 0);
  return byZoom(z => ['case', ['==', ['get', 'mode'], 'RIDE'], casing ? 10 : 6,
    ['==', ['get', 'mode'], 'OVERVIEW'], (casing ? 6 : 0) + (alternative ? 5 : 8),
    ['+', casing ? 6 : 0, ['max', alternative ? 5 : 8,
      ['*', alternative ? 1.3 : 1.6, ['case', ['>', ['get', 'surfaceWidth'], 0],
        ['*', ['get', 'surfaceWidth'], pixelsPerMeter(z)], width]]]]]);
}
export function navigationWidthMeters(theme: Theme, properties: Record<string, unknown>): number {
  if (Number(properties.surfaceWidth) > 0) return Number(properties.surfaceWidth)/2;
  const paint = theme?.levels?.[String(properties.styleKey)];
  return Number(paint?.lineWidth ?? 0)/(pixelsPerMeter(18)*2);
}

type TrafficLayer = {id: string; direction?: 'forward' | 'backward'; casing: boolean};
export const trafficLayers: TrafficLayer[] = [
  {id: 'traffic-base', casing: false},
  ...[true, false].flatMap(casing => (['forward', 'backward'] as const).map(direction => ({
    id: `traffic-${direction}-${casing ? 'casing' : 'fill'}`, direction, casing,
  }))),
];
export function trafficColor(layer: TrafficLayer, paint: Record<string, any>): string | Expr {
  if (!layer.direction) return paint.noDataColor;
  return layer.casing ? '#52635B' : trafficRamp(['get', `${layer.direction}Congestion`], paint.ramp);
}

// 有路面的路段按米宽分组，其余保留主题键，换主题时无需重建数据源。单向路居中。
export type TrafficProfile = {width: number | string; side: number};
type TrafficProperties = {
  surface: boolean; physicalWidth: number; styleKey: string;
  splitDirections: boolean; forwardSide?: number; trafficProfile?: number;
};
export function indexTrafficProfiles(features: {properties: TrafficProperties}[]): TrafficProfile[] {
  const indices = new Map<string, number>();
  const profiles: TrafficProfile[] = [];
  for (const {properties: p} of features) {
    const width = p.surface ? p.physicalWidth : p.styleKey;
    const side = p.splitDirections ? p.forwardSide ?? 1 : 0;
    const key = JSON.stringify([width, side]);
    let index = indices.get(key);
    if (index === undefined) {
      index = profiles.length;
      indices.set(key, index);
      profiles.push({width, side});
    }
    p.trafficProfile = index;
  }
  return profiles;
}

export function trafficStyles(profiles: TrafficProfile[], theme: Theme, hideRoads: boolean,
                              lineScaleAt: (z: number) => number) {
  // MapLibre 会随每个瓦片回传复合表达式。预先计算各组线宽和偏移，让表达式只做查表和插值。
  const stops = zoomStops.map(z => {
    const scale = lineScaleAt(z), pxPerMeter = pixelsPerMeter(z)*2;
    return profiles.map(({width, side}) => {
      const raw = typeof width === 'number' ? width * pxPerMeter : scale * (theme?.levels[width]?.lineWidth ?? 0);
      const road = hideRoads ? Math.min(14*scale, raw) : raw;
      const band = side ? Math.min(6*scale, Math.max(.5*scale, .34*road))
        : Math.min(10*scale, Math.max(.8*scale, .8*road));
      const outer = band + 2*Math.min(.65*scale, .2*band);
      const offset = side * Math.max(0, (road-outer)/2);
      return {road, band, outer, forward: -offset, backward: offset};
    });
  });
  function curve(field: keyof typeof stops[number][number]): Expr | number {
    if (!profiles.length) return 0;
    const values = stops.map(row => row.map(entry => entry[field]));
    // 底数为 2 时，所有组的相邻增量都恰好翻倍才可省略中间节点。
    const keys = zoomStops.filter(z => z === 0 || z === values.length-1 ||
      values[z].some((v, i) => values[z+1][i] - v !== 2*(v - values[z-1][i])));
    return byZoom(z => ['at', ['get', 'trafficProfile'], ['literal', values[z]]], keys);
  }
  const base = curve('road'), outer = curve('outer'), band = curve('band');
  const offsets = {forward: curve('forward'), backward: curve('backward')};
  return trafficLayers.map(layer => {
    const {direction, casing} = layer;
    const filter: Expr = ['all', enabled(theme), ['==', ['get', 'geometryRole'], 'traffic']];
    if (direction) filter.push(['>=', ['get', `${direction}Congestion`], 0]);
    return {layer, filter,
      width: direction ? casing ? outer : band : base,
      offset: direction ? offsets[direction] : 0};
  });
}
