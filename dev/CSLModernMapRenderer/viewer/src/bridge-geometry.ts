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

// 将真实轮廓投到已有纵坡。首尾断面的搭接仅供普通桥面绘制，不计入里程。
function deckProfile(bridge: Bridge, sections: Section[], ground: (x: number, z: number) => number) {
  const path = sections.map(([a,b], i): XYZ => {
    const end = i === 0 ? bridge.points[0] : i === sections.length-1 ? bridge.points.at(-1) : undefined;
    return [end?.[0] ?? (a[0]+b[0])/2, (a[1]+b[1])/2, end?.[2] ?? (a[2]+b[2])/2];
  });
  return ([x,z]: [number, number]): XYZ => {
    let best = Infinity, height = -Infinity;
    for (let i = 1; i < path.length; i++) {
      const a = path[i-1], b = path[i], dx = b[0]-a[0], dz = b[2]-a[2];
      const t = Math.max(0, Math.min(1, ((x-a[0])*dx+(z-a[2])*dz)/(dx*dx+dz*dz)));
      const d = (x-a[0]-dx*t)**2 + (z-a[2]-dz*t)**2;
      if (d < best) { best = d; height = a[1]+(b[1]-a[1])*t; }
    }
    return [x, Math.max(height, ground(x,z)+.25), z];
  };
}

// 将接缝的高度修正沿外缘逐渐衰减到原纵坡，避免分叉尖端不足一米的短边形成台阶。
function blendEdges(ring: XYZ[], original: number[], inner: number[], width: number,
                    ground: (x: number, z: number) => number) {
  const n = ring.length;
  for (let k = 0; k < inner.length; k++) {
    const first = inner[k]+1, last = inner[k+1] ?? inner[0]+n;
    if (last <= first+1) continue;
    const distance = [0];
    for (let i = first; i < last; i++) {
      const a = ring[i%n], b = ring[(i+1)%n];
      distance.push(distance.at(-1)! + Math.hypot(b[0]-a[0], b[2]-a[2]));
    }
    const length = distance.at(-1)!, ramp = Math.min(length, Math.max(12, width));
    const dy0 = ring[first%n][1]-original[first%n], dy1 = ring[last%n][1]-original[last%n];
    function fade(s: number) {
      const t = Math.max(0, 1-s/ramp);
      return t*t*(3-2*t);
    }
    for (let i = first+1; i < last; i++) {
      const p = ring[i%n], s = distance[i-first];
      p[1] = Math.max(ground(p[0],p[2])+.25, p[1]+dy0*fade(s)+dy1*fade(length-s));
    }
  }
}

// 以切口两端的平面坐标找到对应断面，避免依赖两端浮点细分后的数组下标。
function spliceSections(dense: Section[], left: XYZ, right: XYZ, start: boolean): Section[] {
  const distance = (a: XYZ, b: XYZ) => (a[0]-b[0])**2 + (a[2]-b[2])**2;
  const [a,b] = start ? [left,right] : [right,left];
  let cut = 1, best = Infinity;
  for (let i = 1; i < dense.length-1; i++) {
    const error = distance(dense[i][0], a) + distance(dense[i][1], b);
    if (error < best) { cut = i; best = error; }
  }
  // 切口与尾段共用 XYZ，保留原始断面供布墩和投影使用。
  a[1] = dense[cut][0][1];
  b[1] = dense[cut][1][1];
  const tail: Section[] = [[left,right]];
  if (start) return tail.concat(dense.slice(cut+1));
  for (let i = cut-1; i >= 0; i--) tail.push([dense[i][1],dense[i][0]]);
  return tail;
}

/** 在按配色分批前固定公共点的显示高度。不同层的跨线桥不共享节点组。 */
export function junctionDecks(bridges: Bridge[], ground: (x: number, z: number) => number, heightScale: number) {
  const decks = new Map<Bridge, {dense: Section[]; ring: XYZ[]; original: number[]; tail?: Section[]}>();
  const seams = new Map<string, XYZ[]>(), caps = new Map<number, Section>();
  for (const bridge of bridges) {
    const deck = bridge.deck;
    if (!deck) continue;
    const dense = bridgeSections(bridge, ground, heightScale);
    const ring = deck.ring.map(deckProfile(bridge, dense, ground));
    const original = ring.map(p => p[1]);
    let tail: Section[] | undefined;
    const shared = new Set<number>();
    for (const i of deck.inner) {
      const j = (i+1)%ring.length;
      if (i === deck.splice?.index) {
        tail = spliceSections(dense, ring[j], ring[i], deck.splice.start);
      } else if (i === deck.cap?.[1]) {
        const node = deck.cap[0], start = bridge.start === node;
        const other = caps.get(node);
        if (other) {
          [ring[i],ring[j]] = [other[1],other[0]];
        } else {
          const landing = start ? bridge.groundStart : bridge.groundEnd;
          const [a,b] = start ? dense[0] : dense.at(-1)!;
          for (const p of [ring[i],ring[j]]) {
            const surface = ground(p[0], p[2])+.25;
            p[1] = landing ? surface : Math.max(surface, (a[1]+b[1])/2);
          }
          if (!landing) caps.set(node, [ring[i],ring[j]]);
        }
      } else {
        shared.add(i); shared.add(j);
      }
    }
    decks.set(bridge, {dense, ring, original, tail});
    for (const i of shared) {
      const p = ring[i], key = `${deck.group}:${p[0]}:${p[2]}`;
      if (!seams.has(key)) seams.set(key, []);
      seams.get(key)!.push(p);
    }
  }
  for (const points of seams.values()) {
    const y = points.reduce((sum,p) => sum+p[1], 0)/points.length;
    for (const p of points) p[1] = y;
  }
  for (const [bridge, {ring, original}] of decks) {
    blendEdges(ring, original, bridge.deck!.inner, bridge.width, ground);
  }
  return {decks, caps};
}

// 普通桥段只替换与真实轮廓相接的端部，不移动布墩所用的原始断面。
export function joinBridgeEnds(sections: Section[], bridge: Bridge, caps: Map<number, Section>) {
  const start = caps.get(bridge.start), end = caps.get(bridge.end);
  if ((!start && !end) || !sections.length) return sections;
  // 真实轮廓逆时针排列，普通桥段位于公共边右侧。略过已经落入轮廓内的密集断面。
  function inside([a,b]: Section, section: Section) {
    return section.some(p => (b[0]-a[0])*(p[2]-a[2]) >= (b[2]-a[2])*(p[0]-a[0]));
  }
  let first = 1, last = sections.length-1;
  while (start && first < last && inside(start, sections[first])) first++;
  while (end && first < last && inside(end, sections[last-1])) last--;
  const head: Section = start ? [start[1],start[0]] : sections[0];
  return [head, ...sections.slice(first, last), end ?? sections.at(-1)!];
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

// 分合流的桥面具有横坡，墩顶按实际三角面插值，不能只从中心线推算四角。
export function deckHeight(ring: XYZ[], triangles: number[]) {
  return (x: number, z: number) => {
    for (let i = 0; i < triangles.length; i += 3) {
      const a = ring[triangles[i]], b = ring[triangles[i+1]], c = ring[triangles[i+2]];
      const u = (b[0]-x)*(c[2]-z)-(c[0]-x)*(b[2]-z);
      const v = (c[0]-x)*(a[2]-z)-(a[0]-x)*(c[2]-z);
      const w = (a[0]-x)*(b[2]-z)-(b[0]-x)*(a[2]-z);
      if (u >= 0 && v >= 0 && w >= 0 || u <= 0 && v <= 0 && w <= 0) {
        return (u*a[1]+v*b[1]+w*c[1])/(u+v+w);
      }
    }
  };
}

/** 直接从已接坡的桥面内插墩顶，墩脚伸入显示地表。每墩三圈，顶部稍向两侧展开。 */
export function bridgePiers(sections: Section[], width: number, distances: number[],
                            ground: (x: number, z: number) => number,
                            surface?: (x: number, z: number) => number | undefined): XYZ[] {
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
    const centerY = y1+slope*back, foot = ground(x,z);
    // 默认视角下，低于约半幅桥宽的短墩大多被桥面挡住。
    if (centerY-.8-foot < Math.min(6.5, Math.max(4, width*.5+.5))) continue;
    const top = (surface?.(x,z) ?? centerY)-.8;
    const depth = Math.min(1.8, width*.12), shaft = Math.min(2.5, width*.16);
    const head = top-Math.min(2.4, (top-foot)*.25);
    const corners = [[-depth,-1], [depth,-1], [depth,1], [-depth,1]];
    let base = foot;
    for (const [u,side] of corners) {
      base = Math.min(base, ground(x+u*dx+side*shaft*dz, z+u*dz-side*shaft*dx));
    }
    for (const [halfWidth, y] of [[shaft,base-2], [shaft,head], [width*.34,top]]) {
      for (const [u,side] of corners) {
        const v = side*halfWidth, px = x+u*dx+v*dz, pz = z+u*dz-v*dx;
        let height = y;
        if (y === top) {
          const deck = surface?.(px,pz);
          height = deck === undefined ? top+slope*u : deck-.8;
        }
        vertices.push([px, height, pz]);
      }
    }
  }
  return vertices;
}
