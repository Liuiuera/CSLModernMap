import {MercatorCoordinate, type CustomLayerInterface, type CustomRenderMethodInput, type Map as MapLibreMap} from 'maplibre-gl';
import {bridgePiers, bridgeSections, bridgeShadowSection, deckHeight, joinBridgeEnds, junctionDecks,
  pierDistances, simplifyBridgeSections} from './bridge-geometry';
import {BridgeShadowLayer} from './bridge-shadow';
import type {Preview3DData} from './preview-terrain';
import {geo} from './routing/geometry';
import type {XYZ} from './routing/types';
import type {RoadTheme} from './road-paint';
import {program, rgb} from './surface-distance-layer';

type Span = {id: number; first: number; end: number; begin: number; limit: number;
  x: number; y: number; z: number; radius: number};
type Batch = {key: string; first: number; count: number; spans: Span[]};
type Bridges = Preview3DData['bridges'];

function appendDeck(vertices: number[], indices: number[], deck: NonNullable<Bridges[number]['deck']>, ring: XYZ[]) {
  const {triangles} = deck, n = ring.length, inner = new Set(deck.inner);
  const points = ring.map(p => MercatorCoordinate.fromLngLat(geo(p), p[1]));
  const cache = new Map<number, number>();
  // 第四分量沿用普通桥面的着色约定。只有外缘两端取 1，内部三角边不产生描边。
  function vertex(i: number, edge: number) {
    const key = 3*i+edge;
    let index = cache.get(key);
    if (index === undefined) {
      const p = points[i];
      index = vertices.length/4;
      vertices.push(p.x-.5, p.y-.5, edge === 2 ? p.z-1.5*p.meterInMercatorCoordinateUnits() : p.z, edge);
      cache.set(key, index);
    }
    return index;
  }
  function outer(i: number, j: number) {
    return ((i+1)%n === j && !inner.has(i)) || ((j+1)%n === i && !inner.has(j));
  }
  for (let i = 0; i < triangles.length; i += 3) {
    const a = triangles[i], b = triangles[i+1], c = triangles[i+2];
    const ab = outer(a,b), bc = outer(b,c), ca = outer(c,a);
    if (Number(ab)+Number(bc)+Number(ca) <= 1) {
      indices.push(vertex(a, ab || ca ? 1 : 0), vertex(b, ab || bc ? 1 : 0), vertex(c, bc || ca ? 1 : 0));
    } else {
      // 尖角的两条外边不能共用同一个插值量，否则整个三角形都会变成描边。
      const center = vertices.length/4;
      const p = points[a], q = points[b], r = points[c];
      vertices.push((p.x+q.x+r.x)/3-.5, (p.y+q.y+r.y)/3-.5, (p.z+q.z+r.z)/3, 0);
      for (const [u,v] of [[a,b],[b,c],[c,a]]) {
        const edge = outer(u,v) ? 1 : 0;
        indices.push(vertex(u,edge), vertex(v,edge), center);
      }
    }
  }
  for (let i = 0; i < n; i++) {
    if (inner.has(i)) continue;
    const j = (i+1)%n;
    indices.push(vertex(i,1), vertex(i,2), vertex(j,1), vertex(j,1), vertex(i,2), vertex(j,2));
  }
}

function appendStrip(vertices: number[], indices: number[], sections: [XYZ, XYZ][]) {
  for (const [index, section] of sections.entries()) {
    const k = vertices.length/4;
    // 每个横断面按左上、左下、右上、右下排列。第四分量供着色器区分侧壁和顶面。
    for (const [i,[x,y,z]] of section.entries()) {
      const side = i === 0 ? -1 : 1;
      const p = MercatorCoordinate.fromLngLat(geo([x, y, z]), y);
      vertices.push(p.x-.5, p.y-.5, p.z, side, p.x-.5, p.y-.5, p.z-1.5*p.meterInMercatorCoordinateUnits(), side*2);
    }
    if (index > 0) indices.push(k-4,k-2,k, k,k-2,k+2, k-4,k-3,k, k,k-3,k+1, k-2,k-1,k+2, k+2,k-1,k+3);
  }
}

function mesh(bridges: Bridges, ground: (x: number, z: number) => number, heightScale: number) {
  const vertices: number[] = [], indices: number[] = [], batches: Batch[] = [], ids = new Set<number>();
  const shadows: number[] = [], strips = [];
  const groups = new Map<string, Bridges>();
  const stations = pierDistances(bridges);
  const {decks, caps} = junctionDecks(bridges, ground, heightScale);
  for (const bridge of bridges) {
    if (!groups.has(bridge.styleKey)) groups.set(bridge.styleKey, []);
    groups.get(bridge.styleKey)!.push(bridge);
  }
  for (const [key, group] of groups) {
    const first = indices.length, spans: Span[] = [];
    const offset = shadows.length/4;
    for (const bridge of group) {
      const start = indices.length, begin = vertices.length;
      const deck = decks.get(bridge);
      const dense = deck?.dense ?? bridgeSections(bridge, ground, heightScale);
      const simplified = simplifyBridgeSections(dense, bridge);
      const sections = deck ? simplified : joinBridgeEnds(simplified, bridge, caps);
      // 局部重建的轮廓与尾段属于同一个可拾取路段。投影和桥墩仍按整座桥各生成一次。
      if (deck) {
        appendDeck(vertices, indices, bridge.deck!, deck.ring);
        if (deck.tail) appendStrip(vertices, indices, deck.tail);
      } else {
        appendStrip(vertices, indices, sections);
      }
      for (const [index,section] of sections.entries()) {
        const shadow = bridgeShadowSection(section, ground);
        for (const [i,s] of shadow.entries()) {
          const side = i === 0 ? -1 : 1;
          const q = MercatorCoordinate.fromLngLat(geo([s.x, 0, s.z]));
          shadows.push(q.x-.5, q.y-.5, side, s.opacity);
          // 重复首尾顶点，用退化三角形把同配色的多段投影连成一次绘制。
          if ((index === 0 && i === 0) || (index === sections.length-1 && i === 1)) {
            shadows.push(q.x-.5, q.y-.5, side, s.opacity);
          }
        }
      }
      if (indices.length !== start) {
        // 以首尾路缘的中点作包围球中心，鼠标移动时只投影附近的桥面。
        const limit = vertices.length;
        const x = (vertices[begin]+vertices[limit-4])/2;
        const y = (vertices[begin+1]+vertices[limit-3])/2;
        const z = (vertices[begin+2]+vertices[limit-2])/2;
        let r2 = 0;
        for (let i = begin; i < limit; i += 4) {
          r2 = Math.max(r2, (vertices[i]-x)**2 + (vertices[i+1]-y)**2 + (vertices[i+2]-z)**2);
        }
        spans.push({id: bridge.id, first: start, end: indices.length, begin, limit, x, y, z, radius: Math.sqrt(r2)});
        ids.add(bridge.id);
        // 和桥面同批绘制，在拾取范围之外追加墩身。
        const distances = stations.get(bridge);
        if (!distances) continue;
        // 简化后的直段可能跨过多个墩位，布墩仍用原始断面。
        const piers = bridgePiers(dense, bridge.width, distances, ground,
          deck && deckHeight(deck.ring, bridge.deck!.triangles));
        for (const [i,[x,y,z]] of piers.entries()) {
          const p = MercatorCoordinate.fromLngLat(geo([x, y, z]), y);
          const k = vertices.length/4;
          vertices.push(p.x-.5, p.y-.5, p.z, 3);
          if (i%12 >= 8) continue;
          const next = i%4 === 3 ? k-3 : k+1;
          indices.push(k,next,k+4, k+4,next,next+4);
        }
      }
    }
    if (spans.length) {
      batches.push({key, first, count: indices.length-first, spans});
      strips.push({key, first: offset, count: shadows.length/4-offset});
    }
  }
  return {ids, vertices: new Float32Array(vertices), indices: new Uint32Array(indices), batches,
    shadow: new BridgeShadowLayer(new Float32Array(shadows), strips)};
}

const vertex = `#version 300 es
  layout(location = 0) in vec4 position;
  uniform mat4 matrix;
  out float edge;
  out vec3 world;
  void main() {
    gl_Position = matrix * vec4(position.xyz, 1.0);
    edge = position.w;
    world = position.xyz * 1e5;
  }`;
const fragment = `#version 300 es
  precision highp float;
  in float edge;
  in vec3 world;
  uniform vec4 fill, border;
  uniform float borderWidth;
  out vec4 color;
  void main() {
    // 墨卡托平面向东、南为正。按三角形绕序恢复法线，旋转视角时保持光向不变。
    vec3 n = normalize(cross(dFdx(world), dFdy(world)));
    float sun = dot(n.xy, vec2(-0.7071));
    float pixel = max(fwidth(edge), 0.0001);
    float w = min(0.65, pixel * borderWidth * 0.5);
    vec4 paint;
    if (edge > 2.5) {
      float facing = sun * (gl_FrontFacing ? 1.0 : -1.0);
      vec3 road = mix(fill.rgb, border.rgb, 0.4);
      float grey = 0.18 + dot(road, vec3(0.19, 0.38, 0.07));
      vec3 stone = mix(vec3(grey), road, 0.2);
      paint = vec4(stone * (0.94 + 0.12 * facing), fill.a);
    } else if (abs(edge) > 1.0) {
      float facing = sun * sign(edge) * (gl_FrontFacing ? -1.0 : 1.0);
      float light = 0.75 + facing * 0.13 - (abs(edge) - 1.0) * 0.08;
      paint = vec4(mix(fill.rgb, border.rgb, 0.5) * light, fill.a);
    } else {
      float line = smoothstep(-0.5, 0.5, (abs(edge) + w - 1.0) / pixel);
      paint = mix(fill, border, line * min(1.0, borderWidth));
      float slope = sun * sign(n.z);
      vec3 tint = slope > 0.0 ? vec3(1.0, 0.99, 0.94) : vec3(0.15, 0.25, 0.41);
      paint.rgb = mix(paint.rgb, tint, 0.04 * smoothstep(0.0, 0.2, abs(slope)));
    }
    color = vec4(paint.rgb * paint.a, paint.a);
  }`;

export class BridgeLayer implements CustomLayerInterface {
  readonly id = 'preview-bridges';
  readonly type = 'custom';
  readonly renderingMode = '3d';
  private readonly data: ReturnType<typeof mesh>;
  private theme?: RoadTheme;
  private opacity = 1;
  private map?: MapLibreMap;
  private draw!: WebGLProgram;
  private uniforms!: Record<string, WebGLUniformLocation | null>;
  private positions!: WebGLBuffer;
  private triangles!: WebGLBuffer;
  private vao!: WebGLVertexArrayObject;
  private readonly local = new Float32Array(16);
  private readonly screen: Float32Array;
  get ids(): Set<number> { return this.data.ids; }
  get shadow(): BridgeShadowLayer { return this.data.shadow; }

  constructor(bridges: Bridges, ground: (x: number, z: number) => number, heightScale: number) {
    this.data = mesh(bridges, ground, heightScale);
    let longest = 0;
    for (const batch of this.data.batches) {
      for (const span of batch.spans) longest = Math.max(longest, span.limit-span.begin);
    }
    this.screen = new Float32Array(longest);
  }

  updatePaint(theme: RoadTheme | undefined, opacity: number) {
    this.theme = theme;
    this.opacity = opacity;
    this.shadow.updatePaint(theme, opacity);
    this.map?.triggerRepaint();
  }

  onAdd(map: MapLibreMap, gl: WebGL2RenderingContext) {
    this.map = map;
    this.draw = program(gl, vertex, fragment);
    this.uniforms = Object.fromEntries(['matrix','fill','border','borderWidth'].map(
      name => [name, gl.getUniformLocation(this.draw, name)]));
    this.positions = gl.createBuffer();
    this.triangles = gl.createBuffer();
    this.vao = gl.createVertexArray();
    gl.bindVertexArray(this.vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.positions);
    gl.bufferData(gl.ARRAY_BUFFER, this.data.vertices, gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 4, gl.FLOAT, false, 16, 0);
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, this.triangles);
    gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, this.data.indices, gl.STATIC_DRAW);
    gl.bindVertexArray(null);
  }

  render(gl: WebGL2RenderingContext, options: CustomRenderMethodInput) {
    if (!this.opacity) return;
    const m = options.defaultProjectionData.mainMatrix;
    this.local.set(m);
    for (let i = 0; i < 4; i++) this.local[12+i] = m[12+i] + .5*(m[i]+m[i+4]);
    gl.disable(gl.CULL_FACE);
    gl.useProgram(this.draw);
    gl.bindVertexArray(this.vao);
    gl.uniformMatrix4fv(this.uniforms.matrix, false, this.local);
    for (const {key,first,count} of this.data.batches) {
      const paint = this.theme?.levels[key];
      if (paint?.enabled === false) continue;
      gl.uniform4f(this.uniforms.fill, ...rgb(paint?.fill ?? '#fff'), this.opacity);
      gl.uniform4f(this.uniforms.border, ...rgb(paint?.border ?? '#c3c8d2'), this.opacity);
      gl.uniform1f(this.uniforms.borderWidth, (paint?.borderPx ?? 0)*this.map!.getPixelRatio());
      gl.drawElements(gl.TRIANGLES, count, gl.UNSIGNED_INT, first*4);
    }
    gl.bindVertexArray(null);
  }

  onRemove(_map: MapLibreMap, gl: WebGL2RenderingContext) {
    gl.deleteVertexArray(this.vao);
    gl.deleteBuffer(this.positions);
    gl.deleteBuffer(this.triangles);
    gl.deleteProgram(this.draw);
    this.map = undefined;
  }

  // 自定义图层不进入 queryRenderedFeatures。用和绘制相同的矩阵和三角形取最近路面。
  pick(x: number, y: number): number | undefined {
    if (!this.map || !this.opacity) return;
    const canvas = this.map.getCanvas(), m = this.local, screen = this.screen;
    const px = 2*x/canvas.clientWidth - 1, py = 1 - 2*y/canvas.clientHeight;
    const {vertices, indices, batches} = this.data;
    // 在齐次坐标中，光标所在的水平、垂直平面为 X-px*W=0 和 Y-py*W=0。
    function plane(i: number, p: number) {
      const a = m[i]-p*m[3], b = m[i+4]-p*m[7], c = m[i+8]-p*m[11], d = m[i+12]-p*m[15];
      const length = Math.hypot(a,b,c);
      return (s: Span) => Math.abs(a*s.x + b*s.y + c*s.z + d) <= length*s.radius;
    }
    const hitX = plane(0,px), hitY = plane(1,py);
    let nearest = 1, result: number | undefined;
    for (const {key,spans} of batches) {
      if (this.theme?.levels[key]?.enabled === false) continue;
      for (const span of spans) {
        if (!hitX(span) || !hitY(span)) continue;
        for (let i = span.begin; i < span.limit; i += 4) {
          const k = i-span.begin, a = vertices[i], b = vertices[i+1], c = vertices[i+2];
          const w = m[3]*a + m[7]*b + m[11]*c + m[15];
          if (w <= 0) { screen[k] = NaN; continue; }
          screen[k] = (m[0]*a + m[4]*b + m[8]*c + m[12])/w - px;
          screen[k+1] = (m[1]*a + m[5]*b + m[9]*c + m[13])/w - py;
          screen[k+2] = (m[2]*a + m[6]*b + m[10]*c + m[14])/w;
        }
        for (let j = span.first; j < span.end; j += 3) {
          const a = indices[j]*4-span.begin, b = indices[j+1]*4-span.begin, c = indices[j+2]*4-span.begin;
          const u = screen[b]*screen[c+1] - screen[c]*screen[b+1];
          const v = screen[c]*screen[a+1] - screen[a]*screen[c+1];
          const w = screen[a]*screen[b+1] - screen[b]*screen[a+1];
          if (!(u >= 0 && v >= 0 && w >= 0 || u <= 0 && v <= 0 && w <= 0)) continue;
          const depth = (u*screen[a+2] + v*screen[b+2] + w*screen[c+2])/(u+v+w);
          if (depth >= -1 && depth < nearest) { nearest = depth; result = span.id; }
        }
      }
    }
    if (result === undefined) return;
    const hit = this.map.unproject([x,y]);
    const p = MercatorCoordinate.fromLngLat(hit, this.map.queryTerrainElevation(hit) ?? 0);
    const a = p.x-.5, b = p.y-.5;
    const depth = (m[2]*a + m[6]*b + m[10]*p.z + m[14])/(m[3]*a + m[7]*b + m[11]*p.z + m[15]);
    if (nearest > depth + 1e-6) return;
    return result;
  }
}
