import {addProtocol, removeProtocol, type CanvasSourceSpecification, type ErrorEvent, type Map as MapLibreMap} from 'maplibre-gl';
import {BridgeLayer} from './preview-bridges';
import type {Preview3DStage} from './preview-3d';
import {geoCorners, metersPerDegree as UNIT} from './routing/geometry';
import type {ResourceProvider} from './scene-resources';

export type Preview3DData = {
  terrain: {cols: number; rows: number; origin: [number, number]; cell: number; heights: string};
  bridges: Array<{id: number; start: number; end: number; width: number; styleKey: string;
    points: [number, number, number][]; groundStart: boolean; groundEnd: boolean;
    // 逆时针开环。inner 是不画侧壁和描边的边起点，cap 为与普通断面相接的节点和边起点。
    deck?: {group: number; ring: [number, number][]; inner: number[]; triangles: number[]; cap?: [number, number];
      // 段内切口的边起点。start 表示真实轮廓位于道路起点一侧。
      splice?: {index: number; start: boolean}};
    pierExclusions?: [number, number][]}>;
};
const HEIGHT_SCALE = .75;
const TILE_SIZE = 256;
const DEM = 'preview-dem';
export const SHADE = 'preview-relief';
// 投影落到地面路和轨道上，立体桥面、建筑和文字仍在上方。
export const BRIDGE_SHADOW_BEFORE = 'procedural-objects';

function decodeTerrain({cols, rows, origin, cell, heights}: Preview3DData['terrain']) {
  const raw = atob(heights);
  if (!Number.isInteger(cols) || !Number.isInteger(rows) || cols < 2 || rows < 2 ||
      raw.length !== cols * rows * 4 || !(cell > 0) || !Number.isFinite(cell) ||
      origin.length !== 2 || !origin.every(Number.isFinite)) throw new Error('Invalid preview3d terrain grid');
  const bytes = new Uint8Array(raw.length);
  for (let i = 0; i < bytes.length; i++) bytes[i] = raw.charCodeAt(i);
  const grid = new Float32Array(bytes.buffer);
  const [x0, z0] = origin;
  // CMM 在格心取样，列向 +X（北），行向 +Z（西）。桥头和 DEM 共用同一显示高程。
  const ground = (x: number, z: number): number => {
    const u = Math.min(cols-1, Math.max(0, (x-x0)/cell - .5));
    const v = Math.min(rows-1, Math.max(0, (z-z0)/cell - .5));
    const i = Math.min(cols-2, Math.floor(u)), j = Math.min(rows-2, Math.floor(v));
    const k = j*cols+i, a = u-i, b = v-j;
    return HEIGHT_SCALE * ((grid[k]*(1-a) + grid[k+1]*a)*(1-b)
      + (grid[k+cols]*(1-a) + grid[k+cols+1]*a)*b);
  };
  return {ground, grid};
}

type Ground = ReturnType<typeof decodeTerrain>['ground'];
function installDEM(ground: Ground): void {
  // Worker 会立即取回像素解码高度，直接传 CPU 像素，避免每个瓦片都等一次 GPU 回读。
  const image = new ImageData(TILE_SIZE, TILE_SIZE), pixels = image.data;
  addProtocol(DEM, async request => {
    const [level, tx, ty] = request.url.split('/').slice(-3).map(Number);
    const n = 2**level;
    for (let row = 0; row < TILE_SIZE; row++) {
      const y = (ty+(row+.5)/TILE_SIZE)/n;
      const x = Math.atan(Math.sinh(Math.PI*(1-2*y)))*180/Math.PI*UNIT;
      for (let col = 0; col < TILE_SIZE; col++) {
        const z = (180-360*(tx+(col+.5)/TILE_SIZE)/n)*UNIT;
        const k = (row*TILE_SIZE+col)*4;
        // MapLibre 的 Terrain-RGB 编码以 -10000 m 为零点，精度 0.1 m。
        const value = Math.round((ground(x,z)+10000)*10);
        pixels[k] = value >> 16; pixels[k+1] = (value >> 8) & 255;
        pixels[k+2] = value & 255; pixels[k+3] = 255;
      }
    }
    return {data: await createImageBitmap(image)};
  });
}

function reliefSource({cols, rows, origin, cell}: Preview3DData['terrain'], grid: Float32Array): CanvasSourceSpecification {
  const canvas = document.createElement('canvas');
  canvas.width = rows; canvas.height = cols;
  const context = canvas.getContext('2d')!;
  const image = context.createImageData(rows, cols), pixels = image.data;
  const [x0,z0] = origin, x1 = x0+cell*cols, z1 = z0+cell*rows;
  // Horn 梯度按 1:2:1 加权相邻三行/列。西北 45° 入光，减去平地亮度，保留底图原色。
  const scale = HEIGHT_SCALE / (4*cell);
  function light(x: number, z: number, step: number): number {
    const south = Math.max(0, x-step), north = Math.min(cols-1, x+step);
    const east = Math.max(0, z-step)*cols, west = Math.min(rows-1, z+step)*cols;
    const seNW = grid[east+south] - grid[west+north];
    const swNE = grid[west+south] - grid[east+north];
    const nx = (seNW + swNE + 2*(grid[z*cols+south] - grid[z*cols+north])) * scale / (north-south);
    const nz = (seNW - swNE + 2*(grid[east+x] - grid[west+x])) * scale / ((west-east)/cols);
    return (1 + (nx+nz)*Math.SQRT1_2) / Math.sqrt(1 + nx*nx + nz*nz) - 1;
  }
  const broad = Math.max(2, Math.round(48/cell));
  for (let z = 0; z < rows; z++) {
    for (let x = 0; x < cols; x++) {
      const k = ((cols-1-x)*rows + rows-1-z)*4;
      const shade = .55*light(x,z,broad) + .45*light(x,z,1);
      pixels[k] = shade > 0 ? 255 : 8;
      pixels[k+1] = shade > 0 ? 252 : 16;
      pixels[k+2] = shade > 0 ? 238 : 28;
      // 部分主题已烘焙山影，陡坡也只叠加约 16%。
      pixels[k+3] = 42*Math.abs(shade) / Math.sqrt(.14 + shade*shade);
    }
  }
  context.putImageData(image, 0, 0);
  return {type: 'canvas', canvas, animate: false,
    coordinates: geoCorners([x0, z0, x1, z1])};
}

export class PreviewTerrain {
  private request?: AbortController;
  private prepared?: {key: string; ground: Ground; relief: CanvasSourceSpecification; bridges: BridgeLayer; ready: boolean};
  bridges?: BridgeLayer;
  ids?: number[];
  get ground(): Ground | undefined { return this.bridges ? this.prepared?.ground : undefined; }

  constructor(private readonly map: MapLibreMap, private readonly changed: () => void,
              private readonly progress: (stage?: Preview3DStage) => void) {}

  async load(key: string, provider: ResourceProvider, url: string): Promise<void> {
    if (this.bridges && this.prepared?.key === key) return;
    this.clear(key);
    const request = new AbortController();
    this.request = request;
    try {
      if (!this.prepared) {
        this.progress('reading');
        const data: Preview3DData = await provider.json(new URL(url, provider.base), undefined, request.signal);
        if (request.signal.aborted) return;
        this.progress('preparing');
        // 大图解码前先让进度提示绘制，并允许取消。
        await new Promise<void>(resolve => requestAnimationFrame(() => setTimeout(resolve, 0)));
        if (request.signal.aborted) return;
        const {ground, grid} = decodeTerrain(data.terrain);
        const bridges = new BridgeLayer(data.bridges, ground, HEIGHT_SCALE);
        this.prepared = {key, ground, bridges, relief: reliefSource(data.terrain, grid), ready: false};
      }
      const {ground, bridges, relief, ready} = this.prepared;
      if (!ready) this.progress('rendering');
      this.map.on('error', this.onError);
      installDEM(ground);
      this.map.addSource(DEM, {type: 'raster-dem', tiles: [DEM+'://tile/{z}/{x}/{y}'],
        tileSize: TILE_SIZE, maxzoom: 14, encoding: 'mapbox'});
      this.map.addSource(SHADE, relief);
      this.map.addLayer({id: SHADE, source: SHADE, type: 'raster', paint: {'raster-fade-duration': 0}}, 'forest');
      this.map.setTerrain({source: DEM, exaggeration: 1});
      this.bridges = bridges;
      this.ids = [...bridges.ids];
      if (bridges.ids.size) this.map.addLayer(bridges.shadow, BRIDGE_SHADOW_BEFORE);
      this.map.addLayer(bridges);
      this.changed();
      await this.waitForTerrain(request.signal, ready);
      if (request.signal.aborted) return;
      this.prepared.ready = true;
      this.progress();
    } catch (error) {
      if (request.signal.aborted) return;
      this.clear();
      this.progress('failed');
      throw error;
    }
  }

  private waitForTerrain(signal: AbortSignal, cached: boolean): Promise<void> {
    return new Promise((resolve, reject) => {
      // 同城再次打开只重建地图资源。小图能迅速画好，不闪现进度条。
      const delay = cached ? window.setTimeout(() => this.progress('rendering'), 500) : undefined;
      const timeout = window.setTimeout(() => {
        cleanup();
        reject(new Error('Timed out waiting for 3D terrain tiles'));
      }, 30_000);
      const cleanup = () => {
        window.clearTimeout(delay); window.clearTimeout(timeout);
        this.map.off('render', rendered);
        signal.removeEventListener('abort', finish);
      };
      const finish = () => { cleanup(); resolve(); };
      // 只等本次地形的瓦片，导航动画和其它图层更新不应延长初始化。
      const rendered = () => {
        if (this.map.isSourceLoaded(DEM) && this.map.isSourceLoaded(SHADE)) finish();
      };
      this.map.on('render', rendered);
      signal.addEventListener('abort', finish, {once: true});
    });
  }
  private readonly onError = (event: ErrorEvent): void => {
    if (!('sourceId' in event) || (event.sourceId !== DEM && event.sourceId !== SHADE)) return;
    const request = this.request;
    queueMicrotask(() => {
      if (!request || request.signal.aborted) return;
      this.clear();
      this.progress('failed');
    });
  };

  clear(keepKey?: string): void {
    // 退出 3D 时卸载所有地图资源，仅当前城市保留解码后的高度和桥面网格。
    this.progress();
    if (this.prepared?.key !== keepKey) this.prepared = undefined;
    if (!this.request) return;
    this.request.abort(); this.request = undefined;
    this.map.off('error', this.onError);
    if (this.bridges && this.map.getLayer(this.bridges.id)) this.map.removeLayer(this.bridges.id);
    if (this.bridges && this.map.getLayer(this.bridges.shadow.id)) this.map.removeLayer(this.bridges.shadow.id);
    this.bridges = undefined; this.ids = undefined;
    if (this.map.getTerrain()) this.map.setTerrain(null);
    if (this.map.getLayer(SHADE)) this.map.removeLayer(SHADE);
    if (this.map.getSource(SHADE)) this.map.removeSource(SHADE);
    if (this.map.getSource(DEM)) this.map.removeSource(DEM);
    removeProtocol(DEM);
    this.changed();
  }
}
