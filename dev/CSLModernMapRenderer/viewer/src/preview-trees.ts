import {MercatorCoordinate, type CustomLayerInterface, type CustomRenderMethodInput, type Map as MapLibreMap} from 'maplibre-gl';
import {geo, metersPerDegree as UNIT} from './routing/geometry';
import type {Preview3D} from './preview-3d';
import type {ResourceProvider, SceneManifest} from './scene-resources';
import {program} from './surface-distance-layer';
import {treeFragment, treeModel, treeVertex} from './tree-models';

const BLOCK = 256;
export const TREE_MIN_ZOOM = 16;
const TREE_FULL_ZOOM = 16.5;
const ID = 'preview-trees';
type Ground = (x: number, z: number) => number;
type Block = {x: number; z: number; start: number; end: number};

function decode({v, blocks, count, data}: {v: number; blocks: number; count: number; data: string}) {
  const raw = atob(data);
  if (v !== 1 || !Number.isInteger(blocks) || !Number.isInteger(count) || blocks < 1 ||
      count < blocks || raw.length !== blocks*8 + count*6) throw new Error('Invalid trees3d data');
  const bytes = new Uint8Array(raw.length);
  for (let i = 0; i < bytes.length; i++) bytes[i] = raw.charCodeAt(i);
  const view = new DataView(bytes.buffer);
  const tiles: Block[] = [];
  for (let k = 0; k < blocks; k++) {
    const x = view.getInt16(k*8, true)*BLOCK, z = view.getInt16(k*8+2, true)*BLOCK;
    const first = view.getUint32(k*8+4, true);
    const next = k+1 === blocks ? count : view.getUint32(k*8+12, true);
    if ((!k && first) || first >= next || next > count) throw new Error('Invalid trees3d index');
    tiles.push({x, z, start: blocks*8 + first*6, end: blocks*8 + next*6});
  }
  for (let p = blocks*8; p < raw.length; p += 6) {
    if (bytes[p+1] > 15 || bytes[p+3] > 15 || bytes[p+5] > 4) throw new Error('Invalid trees3d instance');
    if (bytes[p+5] === 4) bytes[p+5] = 0; // 竹类沿用通用树冠。
  }
  return {view, tiles};
}

type Batch = {vao: WebGLVertexArrayObject; model: WebGLBuffer; instances: WebGLBuffer; vertices: number;
  count: number; values: Float32Array};

class TreeLayer implements CustomLayerInterface {
  readonly id = ID;
  readonly type = 'custom';
  readonly renderingMode = '3d';
  private map!: MapLibreMap;
  private draw!: WebGLProgram;
  private matrix!: WebGLUniformLocation | null;
  private form!: WebGLUniformLocation | null;
  private opacityUniform!: WebGLUniformLocation | null;
  opacity = 0;
  private readonly local = new Float32Array(16);
  private batches: Batch[] = [];
  private area = '';

  constructor(private readonly data: ReturnType<typeof decode>, private ground?: Ground) {}

  setGround(ground?: Ground) {
    if (ground === this.ground) return;
    this.ground = ground;
    this.area = '';
    this.map.triggerRepaint();
  }

  onAdd(map: MapLibreMap, gl: WebGL2RenderingContext) {
    this.map = map;
    this.draw = program(gl, treeVertex, treeFragment);
    this.matrix = gl.getUniformLocation(this.draw, 'matrix');
    this.form = gl.getUniformLocation(this.draw, 'form');
    this.opacityUniform = gl.getUniformLocation(this.draw, 'treeOpacity');
    this.area = '';
    this.batches = [0, 1, 2, 3].map(form => {
      const vao = gl.createVertexArray(), model = gl.createBuffer(), instances = gl.createBuffer();
      const mesh = treeModel(form);
      gl.bindVertexArray(vao);
      gl.bindBuffer(gl.ARRAY_BUFFER, model);
      gl.bufferData(gl.ARRAY_BUFFER, mesh, gl.STATIC_DRAW);
      gl.enableVertexAttribArray(0);
      gl.vertexAttribPointer(0, 4, gl.FLOAT, false, 16, 0);
      gl.bindBuffer(gl.ARRAY_BUFFER, instances);
      gl.enableVertexAttribArray(1);
      gl.vertexAttribPointer(1, 4, gl.FLOAT, false, 20, 0);
      gl.vertexAttribDivisor(1, 1);
      gl.enableVertexAttribArray(2);
      gl.vertexAttribPointer(2, 1, gl.FLOAT, false, 20, 16);
      gl.vertexAttribDivisor(2, 1);
      gl.bindVertexArray(null);
      return {vao, model, instances, vertices: mesh.length/4, count: 0, values: new Float32Array(0)};
    });
  }

  private update(gl: WebGL2RenderingContext) {
    // 只在视口跨块时重建实例。高倾角下限制远端范围，避免把整个城市上传到 GPU。
    const box = this.map.getBounds(), center = this.map.getCenter();
    const cx = center.lat*UNIT, cz = -center.lng*UNIT;
    const low = (v: number, c: number) => Math.floor(Math.max(v-64, c-1400)/BLOCK)*BLOCK;
    const high = (v: number, c: number) => Math.ceil(Math.min(v+64, c+1400)/BLOCK)*BLOCK;
    const x0 = low(box.getSouth()*UNIT, cx), x1 = high(box.getNorth()*UNIT, cx);
    const z0 = low(-box.getEast()*UNIT, cz), z1 = high(-box.getWest()*UNIT, cz);
    const area = [x0, z0, x1, z1].join(',');
    if (this.area === area) return;
    this.area = area;
    const {tiles, view} = this.data;
    const visible = tiles.filter(b => b.x >= x0 && b.x < x1 && b.z >= z0 && b.z < z1);
    const sizes = [0, 0, 0, 0];
    for (const {start, end} of visible) {
      for (let p = start; p < end; p += 6) sizes[view.getUint8(p+5)]++;
    }
    this.batches.forEach((batch, i) => {
      batch.count = 0;
      if (batch.values.length < sizes[i]*5) batch.values = new Float32Array(sizes[i]*5);
    });
    for (const tile of visible) {
      for (let p = tile.start; p < tile.end; p += 6) {
        const x = tile.x + view.getUint16(p, true)/16, z = tile.z + view.getUint16(p+2, true)/16;
        const h = view.getUint8(p+4), batch = this.batches[view.getUint8(p+5)];
        const seed = Math.sin(x*12.9898 + z*78.233 + h)*43758.5453;
        const base = MercatorCoordinate.fromLngLat(geo([x, 0, z]), this.ground?.(x, z) ?? 0);
        const a = batch.values, i = batch.count++ * 5;
        a[i] = base.x-.5; a[i+1] = base.y-.5; a[i+2] = base.z;
        a[i+3] = (h === 0 ? 11 : Math.min(h/2, 127)) * base.meterInMercatorCoordinateUnits();
        a[i+4] = seed - Math.floor(seed);
      }
    }
    for (const batch of this.batches) {
      if (!batch.count) continue;
      gl.bindBuffer(gl.ARRAY_BUFFER, batch.instances);
      gl.bufferData(gl.ARRAY_BUFFER, batch.values, gl.DYNAMIC_DRAW, 0, batch.count*5);
    }
  }

  render(gl: WebGL2RenderingContext, options: CustomRenderMethodInput) {
    const zoom = (this.map.getZoom() - TREE_MIN_ZOOM) / (TREE_FULL_ZOOM - TREE_MIN_ZOOM);
    const alpha = this.opacity * Math.min(1, zoom);
    if (alpha <= 0) return;
    this.update(gl);
    const m = options.defaultProjectionData.mainMatrix;
    this.local.set(m);
    for (let i = 0; i < 4; i++) this.local[12+i] = m[12+i] + .5*(m[i]+m[i+4]);
    gl.disable(gl.CULL_FACE);
    gl.useProgram(this.draw);
    gl.uniformMatrix4fv(this.matrix, false, this.local);
    gl.uniform1f(this.opacityUniform, alpha);
    if (alpha < 1) {
      // 先写入最近表面的深度，避免树冠和背面反复混色。
      gl.colorMask(false, false, false, false);
      this.drawBatches(gl);
      gl.colorMask(true, true, true, true);
    }
    this.drawBatches(gl);
    gl.bindVertexArray(null);
  }

  private drawBatches(gl: WebGL2RenderingContext) {
    this.batches.forEach((batch, form) => {
      if (!batch.count) return;
      gl.bindVertexArray(batch.vao);
      gl.uniform1i(this.form, form);
      gl.drawArraysInstanced(gl.TRIANGLES, 0, batch.vertices, batch.count);
    });
  }

  onRemove(_map: MapLibreMap, gl: WebGL2RenderingContext) {
    for (const batch of this.batches) {
      gl.deleteVertexArray(batch.vao);
      gl.deleteBuffer(batch.model);
      gl.deleteBuffer(batch.instances);
    }
    gl.deleteProgram(this.draw);
  }
}

export class PreviewTrees {
  enabled = true;
  private key?: string;
  private request?: {controller: AbortController; ground?: Ground; provider: ResourceProvider};
  private data?: ReturnType<typeof decode>;
  private layer?: TreeLayer;
  private frame = 0;
  private target = 0;

  constructor(private readonly map: MapLibreMap) {}

  clear(keepKey?: string) {
    cancelAnimationFrame(this.frame);
    this.target = 0;
    this.request?.controller.abort();
    this.request = undefined;
    if (this.layer && this.map.getLayer(ID)) this.map.removeLayer(ID);
    this.layer = undefined;
    if (keepKey !== this.key) this.data = undefined;
    this.key = keepKey;
  }

  private fade(layer: TreeLayer, target: 0 | 1, duration: number) {
    if (target === this.target) return;
    this.target = target;
    cancelAnimationFrame(this.frame);
    const from = layer.opacity, start = performance.now();
    const ms = matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : duration * Math.abs(target - from);
    const step = () => {
      const t = ms ? Math.min(1, (performance.now() - start) / ms) : 1;
      layer.opacity = from + (target - from) * t;
      if (t < 1) this.frame = requestAnimationFrame(step);
      else if (!target) return this.clear(this.key);
      this.map.triggerRepaint();
    };
    step();
  }

  async sync(manifest: SceneManifest, provider: ResourceProvider, mode: Preview3D['mode'], ground: Ground | undefined, duration: number) {
    const source = manifest.trees3d;
    if (!source) return this.clear();
    const key = JSON.stringify([manifest.sceneId, manifest.world.bounds, source.url]);
    if (this.map.getZoom() < TREE_MIN_ZOOM) return this.clear(key);
    const show = this.enabled && (mode === 'buildings' || (mode === 'terrain' && !!ground));
    if (key === this.key) {
      if (this.layer) {
        this.layer.setGround(ground);
        return this.fade(this.layer, show ? 1 : 0, duration);
      }
      if (show && this.request?.provider === provider && this.request.ground === ground) return;
    }
    this.clear(key);
    if (!show) return;
    if (!this.data) {
      const controller = new AbortController();
      this.request = {controller, ground, provider};
      try {
        const data = await provider.json(new URL(source.url, provider.base), undefined, controller.signal);
        if (controller.signal.aborted) return;
        this.data = decode(data);
      } catch (error) {
        if (controller.signal.aborted) return;
        throw error;
      } finally {
        if (this.request?.controller === controller) this.request = undefined;
      }
    }
    this.layer = new TreeLayer(this.data, ground);
    this.map.addLayer(this.layer);
    this.fade(this.layer, 1, duration);
  }
}
