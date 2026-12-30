import {metersPerPixelAtZero} from './routing/geometry';
import type {ExpressionSpecification as Expr} from 'maplibre-gl';
import {resolveTrafficRamp, trafficRamp} from './traffic-paint';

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

export type TrafficLayer = {
  id: string;
  role: 'base' | 'overview' | 'district' | 'forward' | 'backward';
  minzoom?: number;
  maxzoom?: number;
  cap: 'round' | 'butt';
  join: 'round' | 'bevel';
  sortField?: 'trafficSortMax' | 'trafficSortForward' | 'trafficSortBackward';
};

// 方案 A（柔墨嵌线）：按道路多级 LOD 切换，远/区景单中线，中/近景零描边贴中线双带。
export const trafficLayers: TrafficLayer[] = [
  {id: 'traffic-base', role: 'base', cap: 'round', join: 'round'},
  {id: 'traffic-overview', role: 'overview', maxzoom: 12.5, cap: 'round', join: 'round', sortField: 'trafficSortMax'},
  {id: 'traffic-district', role: 'district', minzoom: 12.5, maxzoom: 14.5, cap: 'round', join: 'round', sortField: 'trafficSortMax'},
  {id: 'traffic-forward-fill', role: 'forward', minzoom: 14.5, cap: 'butt', join: 'bevel', sortField: 'trafficSortForward'},
  {id: 'traffic-backward-fill', role: 'backward', minzoom: 14.5, cap: 'butt', join: 'bevel', sortField: 'trafficSortBackward'},
];

const TRAFFIC_LEVEL_RANK: Record<string, number> = {highway: 3, main: 2, branch: 1, special: 0};

export type TrafficProperties = {
  surface?: boolean; physicalWidth?: number; styleKey?: string; level?: string;
  splitDirections?: boolean; forwardSide?: number;
  forwardCongestion?: number; backwardCongestion?: number;
  trafficMaxCongestion?: number; trafficArterial?: boolean;
  trafficSplit?: boolean; trafficDirSign?: number;
  trafficSortMax?: number; trafficSortForward?: number; trafficSortBackward?: number;
};

export function prepareTrafficFeatures(features: {properties: TrafficProperties}[]): void {
  for (const {properties: p} of features) {
    const fc = typeof p.forwardCongestion === 'number' ? p.forwardCongestion : -1;
    const bc = typeof p.backwardCongestion === 'number' ? p.backwardCongestion : -1;
    const maxC = Math.max(fc, bc);
    const level = p.level ?? p.styleKey?.split(':')[0] ?? 'branch';
    const rank = TRAFFIC_LEVEL_RANK[level] ?? 1;
    const split = Boolean(p.splitDirections && fc >= 0 && bc >= 0);
    p.trafficMaxCongestion = maxC;
    p.trafficArterial = level === 'highway' || level === 'main';
    p.trafficSplit = split;
    p.trafficDirSign = split ? p.forwardSide ?? 1 : 0;
    p.trafficSortMax = Math.round(Math.max(0, maxC) * 100) + rank * 18;
    p.trafficSortForward = Math.round(Math.max(0, fc) * 100) + rank * 18;
    p.trafficSortBackward = Math.round(Math.max(0, bc) * 100) + rank * 18;
  }
}

export function trafficColor(layer: TrafficLayer, paint: Record<string, any>, dark = false): string | Expr {
  if (layer.role === 'base') return paint.noDataColor ?? (dark ? '#44556B' : '#DCDFD9');
  const ramp = resolveTrafficRamp(paint.ramp, dark);
  const field = layer.role === 'forward' || layer.role === 'backward'
    ? `${layer.role}Congestion` : 'trafficMaxCongestion';
  return trafficRamp(['get', field], ramp);
}

export function trafficOpacity(layer: TrafficLayer, dark = false, fade = 1): number | Expr {
  if (layer.role === 'base') return fade;
  const free = (dark ? .84 : .88) * fade;
  const busy = (dark ? .96 : .97) * fade;
  const mid = (free + busy) * .55;
  const field = layer.role === 'forward' || layer.role === 'backward'
    ? `${layer.role}Congestion` : 'trafficMaxCongestion';
  const cong: Expr = ['interpolate', ['linear'], ['get', field], 0, free, .3, mid, .55, busy];
  if (layer.role === 'overview') return cong;
  if (layer.role === 'district') {
    return ['interpolate', ['linear'], ['zoom'],
      12.5, ['case', ['get', 'trafficArterial'], cong, 0],
      13.4, ['case', ['get', 'trafficArterial'], cong, ['*', cong, .8]],
      14.5, ['case', ['get', 'trafficArterial'], cong, ['*', cong, .92]]] as Expr;
  }
  return ['case', ['get', 'trafficArterial'], cong, ['*', cong, .88]] as Expr;
}

const trafficLevelFactor: Expr = ['match', ['get', 'level'], 'highway', 1, 'main', .94, 'branch', .78, .72];
function clampExpr(expr: Expr, lo: number, hi: number): Expr { return ['min', hi, ['max', lo, expr]]; }

export function trafficStyles(theme: Theme, hideRoads: boolean, lineScaleAt: (z: number) => number) {
  const roadAt = (z: number): Expr => {
    const scale = lineScaleAt(z);
    const raw: Expr = ['case', ['==', ['get', 'surface'], true],
      ['*', ['coalesce', ['get', 'physicalWidth'], 12], pixelsPerMeter(z) * 2],
      ['*', scale, roadToken(theme, 'lineWidth', 4)]];
    return hideRoads ? ['min', 14 * scale, raw] : raw;
  };
  const nearBandAt = (z: number): Expr => {
    const scale = lineScaleAt(z), rp = roadAt(z);
    const dual = clampExpr(['*', rp, ['*', .27, trafficLevelFactor]], 1.25 * scale, 4.6 * scale);
    const single = clampExpr(['*', rp, ['*', .54, trafficLevelFactor]], 1.8 * scale, 6.4 * scale);
    return ['case', ['get', 'trafficSplit'], dual, single];
  };
  const nearOffsetAt = (z: number, sign: -1 | 1): Expr => {
    const scale = lineScaleAt(z), band = nearBandAt(z);
    const sep: Expr = ['min', ['+', ['*', band, .6], .55 * scale], ['*', roadAt(z), .24]];
    return ['case', ['get', 'trafficSplit'], ['*', sign, ['get', 'trafficDirSign'], sep], 0];
  };

  const baseWidth: Expr = ['interpolate', ['linear'], ['zoom'],
    10.5, ['*', lineScaleAt(10.5), ['match', ['get', 'level'], 'highway', 2.4, 'main', 1.7, 1.1]],
    12.5, ['*', lineScaleAt(12.5), ['match', ['get', 'level'], 'highway', 3.2, 'main', 2.2, 1.5]],
    14.5, roadAt(14.5), 16, roadAt(16), 18, roadAt(18)];
  const overviewWidth: Expr = ['interpolate', ['linear'], ['zoom'],
    10.5, ['*', lineScaleAt(10.5), ['match', ['get', 'level'], 'highway', 2, 'main', 1.35, .85]],
    12.5, ['*', lineScaleAt(12.5), ['match', ['get', 'level'], 'highway', 2.7, 'main', 1.85, 1.2]]];
  const districtWidth: Expr = ['interpolate', ['linear'], ['zoom'],
    12.5, ['*', lineScaleAt(12.5), ['match', ['get', 'level'], 'highway', 2.7, 'main', 1.85, 1.2]],
    13.8, ['*', lineScaleAt(13.8), ['match', ['get', 'level'], 'highway', 3.9, 'main', 2.75, 1.75]],
    14.5, clampExpr(['*', roadAt(14.5), ['match', ['get', 'level'], 'highway', .46, 'main', .42, .35]],
      1.8 * lineScaleAt(14.5), 5.4 * lineScaleAt(14.5))];
  const nearZ = [14.5, 16, 18] as const;
  const nearWidth: Expr = ['interpolate', ['linear'], ['zoom'], ...nearZ.flatMap(z => [z, nearBandAt(z)])] as Expr;
  const offsets: Record<'forward' | 'backward', Expr> = {
    forward: ['interpolate', ['linear'], ['zoom'], ...nearZ.flatMap(z => [z, nearOffsetAt(z, -1)])] as Expr,
    backward: ['interpolate', ['linear'], ['zoom'], ...nearZ.flatMap(z => [z, nearOffsetAt(z, 1)])] as Expr,
  };

  return trafficLayers.map(layer => {
    const filter: Expr = ['all', enabled(theme), ['==', ['get', 'geometryRole'], 'traffic']];
    if (layer.role === 'overview') filter.push(['>=', ['get', 'trafficMaxCongestion'], 0], ['==', ['get', 'trafficArterial'], true]);
    else if (layer.role === 'district') filter.push(['>=', ['get', 'trafficMaxCongestion'], 0]);
    else if (layer.role === 'forward' || layer.role === 'backward') filter.push(['>=', ['get', `${layer.role}Congestion`], 0]);
    const width = layer.role === 'base' ? baseWidth
      : layer.role === 'overview' ? overviewWidth
      : layer.role === 'district' ? districtWidth : nearWidth;
    const offset = layer.role === 'forward' || layer.role === 'backward' ? offsets[layer.role] : 0;
    return {layer, filter, width, offset};
  });
}
