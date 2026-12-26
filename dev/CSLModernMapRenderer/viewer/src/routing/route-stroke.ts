import {trafficGrade} from '../traffic-paint';
import {cumulative, distance, geo, slice} from './geometry';
import type {Edge, XYZ} from './types';

export type RouteStroke = {edge: Edge; points: XYZ[]; lengths: number[]; properties: Record<string, unknown>};
const roadModes = new Set(['GROUND', 'ELEVATED', 'TUNNEL']);
const width = (part: RouteStroke): number => Number(part.properties.surfaceWidth || part.properties.physicalWidth || 0);

export function canSimplify(feature: GeoJSON.Feature): feature is GeoJSON.Feature<GeoJSON.LineString> {
  return feature.geometry.type === 'LineString' && feature.geometry.coordinates.length > 2
    && roadModes.has(String(feature.properties?.mode));
}

// 本地地图位于赤道附近；经纬度距离对应屏幕距离。保留原始下标，以便按里程定位路况。
function simplify(points: GeoJSON.Position[], zoom: number, pixels: number): number[] {
  const toleranceSquared = (pixels * 360 / (512 * 2**Math.floor(zoom)))**2;
  const last = points.length-1, keep = new Set([0, last]), pending = [[0, last]];
  while (pending.length) {
    const [start, end] = pending.pop()!, a = points[start], b = points[end];
    const dx = b[0]-a[0], dy = b[1]-a[1], span = dx*dx+dy*dy;
    let maximum = toleranceSquared, furthest = -1;
    for (let i = start+1; i < end; i++) {
      const p = points[i], t = span ? Math.max(0, Math.min(1, ((p[0]-a[0])*dx+(p[1]-a[1])*dy)/span)) : 0;
      const distanceSquared = (p[0]-a[0]-t*dx)**2+(p[1]-a[1]-t*dy)**2;
      if (distanceSquared > maximum) { maximum = distanceSquared; furthest = i; }
    }
    if (furthest >= 0) { keep.add(furthest); pending.push([start, furthest], [furthest, end]); }
  }
  return [...keep].sort((a, b) => a-b);
}

export function renderRouteFeatures(features: GeoJSON.Feature[], zoom: number): GeoJSON.Feature[] {
  return features.map(feature => {
    if (!canSimplify(feature)) return feature;
    const points = feature.geometry.coordinates;
    return {...feature, geometry: {...feature.geometry, coordinates: simplify(points, zoom, .375).map(i => points[i])}};
  });
}

// 远景先简化整条路线，再按原始里程切出同色段。路口和路况边界不会把细小偏移固定在折线上。
export function overviewStrokes(geometry: XYZ[], strokes: GeoJSON.Feature[]): GeoJSON.Feature<GeoJSON.LineString>[] {
  const lengths = cumulative(geometry), total = lengths.at(-1)!;
  if (!total) return [];
  const runs: {start: number; end: number; congestion: number}[] = [];
  for (const stroke of strokes) {
    const {routeStart, routeEnd, congestion} = stroke.properties!, last = runs.at(-1);
    if (last && trafficGrade(last.congestion) === trafficGrade(congestion)) last.end = routeEnd;
    else runs.push({start: routeStart, end: routeEnd, congestion});
  }
  const indices = simplify(geometry.map(geo), 13, 1.25);
  const points = indices.map(i => geometry[i]), meters = indices.map(i => lengths[i]);
  return runs.map(({start, end, congestion}) => ({
    type: 'Feature',
    properties: {mode: 'OVERVIEW', routeProfile: strokes[0].properties!.routeProfile,
      routeStart: start, routeEnd: end, congestion, trafficNeighbor: congestion, trafficBlend: 0},
    geometry: {type: 'LineString', coordinates: slice(points, meters, start/total, end/total).map(geo)},
  }));
}

export function routeStrokeFeatures(parts: RouteStroke[], maxLength = Infinity): GeoJSON.Feature[] {
  let offset = 0;
  return parts.flatMap((part, index) => {
    const {lengths} = part, total = lengths.at(-1)!, base = width(part);
    if (index) offset += distance(parts[index-1].points.at(-1)!, part.points[0]);
    const routeStart = offset; offset += total;
    const neighborAt = (neighbor: RouteStroke | undefined, atStart: boolean): RouteStroke | undefined => {
      if (!neighbor || !roadModes.has(String(neighbor.properties.mode))) return;
      const a = atStart ? part.points[0] : part.points.at(-1)!;
      const b = atStart ? neighbor.points.at(-1)! : neighbor.points[0];
      return distance(a, b) < 1e-6 ? neighbor : undefined;
    };
    const previous = neighborAt(parts[index-1], true), next = neighborAt(parts[index+1], false);
    const before = Math.max(base, previous ? width(previous) : base), after = Math.max(base, next ? width(next) : base);
    const congestion = part.properties.congestion ?? -1;
    const feature = (points: XYZ[], scale = 1, trafficNeighbor: unknown = congestion, trafficBlend = 0,
      start = 0, end = total): GeoJSON.Feature => ({type: 'Feature',
      properties: {...part.properties, physicalWidth: Number(part.properties.physicalWidth ?? 0)*scale,
        surfaceWidth: Number(part.properties.surfaceWidth ?? 0)*scale, trafficNeighbor, trafficBlend,
        routeStart: routeStart+start, routeEnd: routeStart+end},
      geometry: {type: 'LineString', coordinates: points.map(geo)}});
    if (!roadModes.has(String(part.properties.mode)) || total <= 0)
      return [feature(part.points)];
    // 沿用道路预览的短渐宽方式：只加宽窄侧，最多占本段的 45%，分为八片。
    const span = (target: number) => base > 0 && target > base ? Math.min(Math.max(12, Math.min(30, 1.5*target)), total*.45) : 0;
    const head = span(before), tail = span(after), cuts = [0, total];
    for (let at = maxLength; at < total; at += maxLength) cuts.push(at);
    if (head) for (let i = 1; i <= 8; i++) cuts.push(head*i/8);
    if (tail) for (let i = 0; i < 8; i++) cuts.push(total-tail+tail*i/8);
    // 两侧各自从原色混到交界的等比例混色；短路段保留中间的原色。
    const colorSpan = Math.min(30, total*.45);
    // 原始拥堵值不同但显示为同一等级时，交界处无需切出同色渐变。
    const grade = trafficGrade(Number(congestion));
    const colorHead = previous && trafficGrade(Number(previous.properties.congestion)) !== grade ? colorSpan : 0;
    const colorTail = next && trafficGrade(Number(next.properties.congestion)) !== grade ? colorSpan : 0;
    if (colorHead) for (let i = 1; i <= 16; i++) cuts.push(colorHead*i/16);
    if (colorTail) for (let i = 0; i < 16; i++) cuts.push(total-colorTail+colorTail*i/16);
    const sorted = [...new Set(cuts)].sort((a, b) => a-b);
    return sorted.slice(1).map((end, i) => {
      const start = sorted[i], middle = (start+end)/2;
      const w = middle < head ? before+(base-before)*middle/head
        : middle > total-tail ? base+(after-base)*(middle-(total-tail))/tail : base;
      const neighbor = middle < colorHead ? previous : middle > total-colorTail ? next : undefined;
      const blend = middle < colorHead ? .5*(1-middle/colorHead)
        : middle > total-colorTail ? .5*(1-(total-middle)/colorTail) : 0;
      return feature(slice(part.points, lengths, start/total, end/total), base > 0 ? w/base : 1,
        neighbor?.properties.congestion ?? congestion, blend, start, end);
    });
  });
}
