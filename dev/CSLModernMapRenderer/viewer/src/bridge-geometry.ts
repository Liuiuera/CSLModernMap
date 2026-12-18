import type {Preview3DData} from './preview-terrain';
import type {XYZ} from './routing/types';

type Bridge = Preview3DData['bridges'][number];
type Section = [XYZ, XYZ];
const END_OVERLAP = .15;

/** 西北来光。深河谷按桥宽限制偏移，避免投影远离桥面。接地端直接淡出。 */
export function bridgeShadowSection([a, b]: Section, ground: (x: number, z: number) => number) {
  const dx = (a[0]-b[0])/2, dz = (a[2]-b[2])/2;
  const radius = Math.hypot(dx, dz);
  const clearance = Math.max(0, (a[1]-ground(a[0],a[2]) + b[1]-ground(b[0],b[2]))/2 - .25);
  const offset = Math.min(clearance, 1.7*radius)*Math.SQRT1_2;
  const x = (a[0]+b[0])/2-offset, z = (a[2]+b[2])/2-offset;
  const diffusion = Math.min(1, clearance/32);
  const spread = 1.45 + 1.55*diffusion;
  const opacity = Math.min(1, clearance/5) * (1 - .28*diffusion);
  return [{x: x+dx*spread, z: z+dz*spread, opacity}, {x: x-dx*spread, z: z-dz*spread, opacity}];
}

/** 保留桥跨原有纵坡，仅在桥头接地。沿长直段也取样，避免山脊穿透整条路面。 */
export function bridgeSections(bridge: Bridge, ground: (x: number, z: number) => number, heightScale: number): Section[] {
  const {points, width, groundStart, groundEnd} = bridge;
  const path: [number, number, number, number][] = [];
  let length = 0;
  for (let i = 0; i < points.length; i++) {
    const [x,y,z] = points[i], prev = path.at(-1);
    if (!prev) { path.push([x,y,z,0]); continue; }
    const gap = Math.hypot(x-prev[0], z-prev[2]);
    // CS2 会给同一平面位置导出多个略有高差的点。末尾保留节点标高。
    if (gap < .001) {
      if (i === points.length-1) prev[1] = y;
      continue;
    }
    const count = Math.max(groundStart && groundEnd && !length ? 2 : 1, Math.ceil(gap/10));
    for (let j = 1; j < count; j++) {
      const t = j/count;
      path.push([prev[0]+(x-prev[0])*t, prev[1]+(y-prev[1])*t, prev[2]+(z-prev[2])*t, length+gap*t]);
    }
    length += gap;
    path.push([x,y,z,length]);
  }
  if (!length || width <= 0) return [];
  const first = path[0], last = path.at(-1)!;
  const startY = ground(first[0], first[2]), endY = ground(last[0], last[2]);
  const ramp = Math.min(28, groundStart && groundEnd ? length/2 : length);
  return path.map(([x,y,z,s], i) => {
    const a = path[i-1] ?? first, b = path[i+1] ?? last;
    let dx = b[0]-a[0], dz = b[2]-a[2];
    if (!dx && !dz) { dx = x-a[0]; dz = z-a[2]; }
    const scale = width/(2*Math.hypot(dx,dz));
    dx *= scale; dz *= scale;
    // 相邻横断面略作搭接，转角处不为填补小缝重建路口。
    const overlap = i === 0 ? -2*END_OVERLAP : i === path.length-1 ? 2*END_OVERLAP : 0;
    x += dx*overlap; z += dz*overlap;
    const fromStart = groundStart ? s/ramp : 1;
    const fromEnd = groundEnd ? (length-s)/ramp : 1;
    const t = Math.min(1, fromStart, fromEnd);
    const landing = fromStart < fromEnd ? startY : endY;
    const deck = Math.max(landing*(1-t) + y*heightScale*t, ground(x,z) + 4*t);
    function edge(side: number): XYZ {
      const u = x+side*dz, v = z-side*dx;
      const surface = ground(u,v);
      return [u, t === 0 ? surface+.25 : Math.max(surface+.25, deck), v];
    }
    return [edge(-1), edge(1)];
  });
}

// 按中心线里程同时约束两侧路缘，保留接地端的第一段坡面。
export function simplifyBridgeSections(sections: Section[], bridge: Bridge): Section[] {
  if (sections.length <= 2) return sections;
  const distance = [0];
  for (let i = 1; i < sections.length; i++) {
    const [a,b] = sections[i-1], [c,d] = sections[i];
    const dx = c[0]-a[0]+d[0]-b[0], dz = c[2]-a[2]+d[2]-b[2];
    distance.push(distance[i-1] + Math.hypot(dx,dz)/2);
  }
  const first = bridge.groundStart ? 1 : 0;
  const last = sections.length - (bridge.groundEnd ? 2 : 1);
  const result = sections.slice(0, first);
  function simplify(start: number, end: number) {
    if (start >= end) return;
    let maxErrorSq = .1 ** 2, split = -1;
    for (let i = start+1; i < end; i++) {
      const t = (distance[i]-distance[start])/(distance[end]-distance[start]);
      for (let side = 0; side < 2; side++) {
        const a = sections[start][side], b = sections[end][side], p = sections[i][side];
        let errorSq = 0;
        for (let j = 0; j < 3; j++) errorSq += (p[j]-a[j]-(b[j]-a[j])*t)**2;
        if (errorSq > maxErrorSq) { maxErrorSq = errorSq; split = i; }
      }
    }
    if (split < 0) { result.push(sections[start]); return; }
    simplify(start, split);
    simplify(split, end);
  }
  simplify(first, last);
  return result.concat(sections.slice(last));
}

/** 普通二度节点两侧共用一套墩距，避免短段连续的高架缺墩或接头处出现双墩。 */
export function pierDistances(bridges: Bridge[]): Map<Bridge, number[]> {
  const nodes = new Map<number, Bridge[]>(), pending = new Set(bridges);
  const result = new Map<Bridge, number[]>();
  for (const bridge of bridges) {
    for (const node of [bridge.start, bridge.end]) {
      if (!nodes.has(node)) nodes.set(node, []);
      nodes.get(node)!.push(bridge);
    }
  }
  function terminal(node: number) {
    const ends = nodes.get(node)!;
    return ends.length !== 2 || ends.some(b => node === b.start ? b.groundStart : b.groundEnd);
  }
  function place(first: Bridge, node: number) {
    const chain = [], excluded: [number, number][] = [];
    let length = 0, bridge: Bridge | undefined = first;
    while (bridge && pending.delete(bridge)) {
      const start = length, reverse = node === bridge.end;
      const points = bridge.points;
      for (let i = 1; i < points.length; i++) {
        length += Math.hypot(points[i][0]-points[i-1][0], points[i][2]-points[i-1][2]);
      }
      for (const [a,b] of bridge.pierExclusions ?? []) {
        excluded.push(reverse ? [length-b, length-a] : [start+a, start+b]);
      }
      chain.push({bridge, start, end: length, reverse});
      node = reverse ? bridge.start : bridge.end;
      if (terminal(node)) break;
      bridge = nodes.get(node)!.find(b => pending.has(b));
    }
    if (length < 52) return;
    const spans = Math.max(2, Math.round(length/48));
    let index = 0;
    for (let i = 1; i < spans; i++) {
      const d = i*length/spans;
      if (excluded.some(([a,b]) => d >= a && d <= b)) continue;
      while (chain[index].end < d) index++;
      const part = chain[index];
      if (!result.has(part.bridge)) result.set(part.bridge, []);
      result.get(part.bridge)!.push(part.reverse ? part.end-d : d-part.start);
    }
  }
  for (const bridge of bridges) {
    if (!pending.has(bridge)) continue;
    if (terminal(bridge.start)) place(bridge, bridge.start);
    else if (terminal(bridge.end)) place(bridge, bridge.end);
  }
  for (const bridge of pending) place(bridge, bridge.start); // 闭环
  return result;
}

/** 直接从已接坡的桥面内插墩顶，墩脚伸入显示地表。每墩三圈，顶部稍向两侧展开。 */
export function bridgePiers(sections: Section[], width: number, distances: number[],
                            ground: (x: number, z: number) => number): XYZ[] {
  const vertices: XYZ[] = [];
  const center = ([a,b]: Section): XYZ => [(a[0]+b[0])/2, (a[1]+b[1])/2, (a[2]+b[2])/2];
  const stations = [...distances].sort((a,b) => a-b);
  let distance = -width*END_OVERLAP, next = 0;
  for (let i = 1; i < sections.length && next < stations.length; i++) {
    const [x0,y0,z0] = center(sections[i-1]), [x1,y1,z1] = center(sections[i]);
    const len = Math.hypot(x1-x0, z1-z0);
    distance += len;
    if (stations[next] > distance) continue;
    const dx = (x1-x0)/len, dz = (z1-z0)/len;
    const back = stations[next++]-distance;
    const x = x1+dx*back, z = z1+dz*back, slope = (y1-y0)/len;
    const top = y1+slope*back-.8, foot = ground(x,z);
    // 默认视角下，低于约半幅桥宽的短墩大多被桥面挡住。
    if (top-foot < Math.min(6.5, Math.max(4, width*.5+.5))) continue;
    const depth = Math.min(1.8, width*.12), shaft = Math.min(2.5, width*.16);
    const head = top-Math.min(2.4, (top-foot)*.25);
    const corners = [[-depth,-1], [depth,-1], [depth,1], [-depth,1]];
    let base = foot;
    for (const [u,side] of corners) {
      base = Math.min(base, ground(x+u*dx+side*shaft*dz, z+u*dz-side*shaft*dx));
    }
    for (const [halfWidth, y] of [[shaft,base-2], [shaft,head], [width*.34,top]]) {
      for (const [u,side] of corners) {
        const v = side*halfWidth;
        vertices.push([x+u*dx+v*dz, y === top ? y+slope*u : y, z+u*dz-v*dx]);
      }
    }
  }
  return vertices;
}
