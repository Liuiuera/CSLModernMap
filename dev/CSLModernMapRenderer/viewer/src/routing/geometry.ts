import type {Edge, NavigationPackage, RouteResult, XYZ} from './types';

export const distance = (a: XYZ, b: XYZ): number => Math.hypot(a[0]-b[0], a[1]-b[1], a[2]-b[2]);
export const planarDistance = (a: XYZ, b: XYZ): number => Math.hypot(a[0]-b[0], a[2]-b[2]);
export const metersPerDegree = 111195;
export const metersScale = (2 * Math.PI * 6378137 / 360) / metersPerDegree;
// MapLibre 使用 512 像素瓦片。路线笔画保留历史 256 像素基准。
export const metersPerPixelAtZero = 360 * metersPerDegree / 512;
export const geo = (p: XYZ): [number, number] => [-p[2]/metersPerDegree, p[0]/metersPerDegree];
export const fromGeo = ([lng, lat]: readonly number[]): XYZ => [lat*metersPerDegree, 0, -lng*metersPerDegree];

export function geoBounds([x0, z0, x1, z1]: [number, number, number, number]): [[number, number], [number, number]] {
  return [geo([x0, 0, z1]), geo([x1, 0, z0])];
}

export function geoCorners([x0, z0, x1, z1]: [number, number, number, number]):
    [[number, number], [number, number], [number, number], [number, number]] {
  return [geo([x1, 0, z1]), geo([x1, 0, z0]), geo([x0, 0, z0]), geo([x0, 0, z1])];
}

export function cumulative(points: XYZ[]): number[] {
  const result = [0];
  for (let i = 1; i < points.length; i++) result.push(result[i-1] + distance(points[i-1], points[i]));
  return result;
}

export function pointAt(points: XYZ[], lengths: number[], fraction: number): XYZ {
  let lo = 0, hi = points.length-1;
  const target = Math.max(0, fraction)*lengths[hi];
  if (target >= lengths[hi]) return [...points[hi]];
  // 首个严格超过目标里程的点作为右端，跳过连续零长度段。
  while (hi-lo > 1) {
    const mid = Math.floor((lo+hi)/2);
    if (lengths[mid] <= target) lo = mid;
    else hi = mid;
  }
  const t = (target-lengths[lo])/(lengths[hi]-lengths[lo]);
  return points[lo].map((v, k) => v + t*(points[hi][k]-v)) as XYZ;
}

export function slice(points: XYZ[], lengths: number[], from: number, to: number): XYZ[] {
  const reverse = from > to;
  const a = Math.min(from, to), b = Math.max(from, to), total = lengths.at(-1)!;
  const result = [pointAt(points, lengths, a),
    ...points.filter((_, i) => lengths[i] > a*total && lengths[i] < b*total),
    pointAt(points, lengths, b)];
  return reverse ? result.reverse() : result;
}

// 已加载的路网在一次导航会话中固定。驾车、公共交通和新场景各自持有独立边数组。
const edgeIndexes = new WeakMap<Edge[], ReadonlyMap<string, Edge>>();
export function edgesById(edges: Edge[]): ReadonlyMap<string, Edge> {
  const existing = edgeIndexes.get(edges);
  if (existing) return existing;
  const index = new Map<string, Edge>();
  for (const edge of edges) index.set(edge.id, edge);
  edgeIndexes.set(edges, index);
  return index;
}

export function traversalPoints(data: Pick<NavigationPackage, 'geometries'>, edge: Edge,
                                part: RouteResult['traversals'][number]): XYZ[] {
  const points = data.geometries[edge.geometryRef];
  const fraction = (value: number) => edge.reverse ? 1 - value : value;
  return slice(points, cumulative(points), fraction(part.fromFraction), fraction(part.toFraction));
}
