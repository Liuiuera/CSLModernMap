import {metersScale} from './routing/geometry';
import type {IControl, Map as MapLibreMap, ExpressionSpecification} from 'maplibre-gl';
import {i18n} from './i18n';
import {setButtonContent} from './control-icons';
import './preview-3d.css';

export const BUILDINGS_3D = 'buildings-3d';
export const CAMERA_TRANSITION_MS = 400;
export type ViewMode = 'flat' | 'buildings' | 'terrain';
export type NavigationViewMode = 'flat' | 'tilt' | 'buildings';
type DisplayMode = ViewMode | NavigationViewMode;
export type Preview3DState = {mode: DisplayMode; enabled: boolean; pitch: number; bearing: number};
export type Preview3DStage = 'reading' | 'preparing' | 'rendering' | 'failed';
const text = (key: 'title' | 'help' | 'missing' | Preview3DStage) => i18n.t(`preview3d_${key}`);

/** 共享预览状态和建筑拉伸；导航只选择视图，不再拥有另一份建筑图层。 */
export class Preview3D implements IControl {
  private map!: MapLibreMap;
  private readonly root = document.createElement('div');
  private readonly button = document.createElement('button');
  private readonly notice = document.createElement('div');
  private readonly noticeText = document.createElement('span');
  private readonly closeNotice = document.createElement('button');
  private readonly status = document.createElement('div');
  private readonly statusText = document.createElement('span');
  private readonly progress = document.createElement('progress');
  private readonly retry = document.createElement('button');
  private stage?: Preview3DStage;
  private readonly abort = new AbortController();
  private view: DisplayMode = 'flat';
  terrainAvailable = false;
  private exploreView: Preview3DState | null = null;
  private available = false;
  private missing = false;
  private noticeDismissed = false;
  private buildingSceneId: string | null = null;
  private suspended: Preview3DState | null = null;
  private drag: {id: number; x: number; y: number; pitch: number; bearing: number} | null = null;
  private pending: PointerEvent | null = null;
  private frame = 0;
  onToggle: (mode: ViewMode) => void = () => {};
  onViewChanged: () => void = () => {};

  constructor(private readonly outputBearing: () => number) {}
  get canShowTerrain(): boolean { return this.terrainAvailable && this.exploreView === null; }
  get mode(): DisplayMode { return this.view; }
  get enabled(): boolean { return this.view !== 'flat'; }
  private get showsBuildings(): boolean { return this.view === 'buildings' || this.view === 'terrain'; }
  get dragging(): boolean { return this.drag !== null; }
  snapshot(): Preview3DState {
    return {mode: this.view, enabled: this.enabled, pitch: this.map.getPitch(), bearing: this.map.getBearing()};
  }
  onAdd(map: MapLibreMap): HTMLElement {
    this.map = map;
    this.root.className = 'maplibregl-ctrl maplibregl-ctrl-group preview-3d';
    this.button.type = 'button'; this.button.className = 'preview-3d-toggle';
    this.button.onclick = () => {
      const mode = this.enabled ? 'flat' : this.canShowTerrain ? 'terrain' : 'buildings';
      // 先退出导航跟随，避免停止入场动画时取消新的镜头过渡。
      this.onToggle(mode);
      this.setMode(mode, true, CAMERA_TRANSITION_MS);
    };
    this.notice.className = 'preview-3d-notice'; this.notice.setAttribute('role', 'status');
    this.closeNotice.type = 'button'; this.closeNotice.className = 'preview-3d-notice-close';
    this.closeNotice.textContent = '×';
    this.closeNotice.onclick = () => { this.noticeDismissed = true; this.translate(); this.button.focus(); };
    this.notice.append(this.noticeText, this.closeNotice);
    this.status.className = 'preview-3d-progress'; this.status.setAttribute('role', 'status');
    this.statusText.id = 'preview-3d-stage';
    this.progress.setAttribute('aria-labelledby', this.statusText.id);
    this.retry.type = 'button';
    this.retry.onclick = () => { this.button.focus(); this.onViewChanged(); };
    this.status.append(this.statusText, this.progress, this.retry);
    this.root.append(this.button, this.notice, this.status);
    const canvas = map.getCanvas(), options = {signal: this.abort.signal};
    canvas.addEventListener('pointerdown', event => {
      if (event.button !== 1 || !this.enabled || !this.available || this.suspended) return;
      event.preventDefault(); map.stop();
      this.drag = {id: event.pointerId, x: event.clientX, y: event.clientY,
        pitch: map.getPitch(), bearing: map.getBearing()};
      canvas.setPointerCapture(event.pointerId); canvas.style.cursor = 'grabbing';
    }, options);
    canvas.addEventListener('pointermove', event => {
      if (!this.drag || this.drag.id !== event.pointerId) return;
      if (!(event.buttons & 4)) { this.endDrag(); return; }
      this.pending = event;
      if (!this.frame) this.frame = requestAnimationFrame(() => { this.frame = 0; this.flushDrag(); });
    }, options);
    canvas.addEventListener('pointerup', event => {
      if (event.button === 1 && event.pointerId === this.drag?.id) {
        this.pending = event; this.endDrag();
      }
    }, options);
    for (const name of ['pointercancel', 'lostpointercapture']) canvas.addEventListener(name, this.endDrag, options);
    window.addEventListener('blur', this.endDrag, options);
    for (const name of ['mousedown', 'auxclick'] as const) canvas.addEventListener(name, event => {
      if (event.button === 1 && this.enabled && this.available) event.preventDefault();
    }, options);
    i18n.on('languageChanged', this.translate); this.translate();
    return this.root;
  }
  onRemove(): void {
    this.endDrag(); this.abort.abort(); i18n.off('languageChanged', this.translate);
    if (this.map.getLayer(BUILDINGS_3D)) this.map.removeLayer(BUILDINGS_3D);
    this.root.remove();
  }
  private flushDrag(): void {
    const event = this.pending, drag = this.drag; this.pending = null;
    if (!event || !drag) return;
    this.map.jumpTo({bearing: drag.bearing + (event.clientX-drag.x)*.5,
      pitch: Math.max(0, Math.min(60, drag.pitch-(event.clientY-drag.y)*.3))}, {originalEvent: event});
  }
  private readonly endDrag = (): void => {
    if (this.frame) cancelAnimationFrame(this.frame);
    this.frame = 0; this.flushDrag();
    const drag = this.drag; this.drag = null;
    if (!drag) return;
    const canvas = this.map.getCanvas();
    if (canvas.hasPointerCapture(drag.id)) canvas.releasePointerCapture(drag.id);
    canvas.style.cursor = '';
  };
  private readonly translate = (): void => {
    setButtonContent(this.button, text('title'), '3d-cube-sphere'); this.button.title = text('help');
    this.button.setAttribute('aria-label', text('title'));
    this.button.setAttribute('aria-pressed', String(this.enabled));
    this.button.disabled = !this.available || this.suspended !== null;
    this.noticeText.textContent = text('missing');
    this.closeNotice.setAttribute('aria-label', i18n.t('controls_close')); this.closeNotice.title = i18n.t('controls_close');
    this.retry.textContent = i18n.t('navigation_retry');
    this.setStage(this.stage);
  };
  setStage(stage?: Preview3DStage): void {
    this.stage = stage;
    this.status.hidden = !stage;
    this.statusText.textContent = stage ? text(stage) : '';
    this.progress.hidden = stage === 'failed';
    this.retry.hidden = stage !== 'failed';
    this.notice.hidden = !!stage || !this.showsBuildings || !this.missing || this.noticeDismissed;
  }
  setAvailable(available: boolean): void {
    if (this.available === available) return;
    this.available = available;
    if (!available) this.reset();
    else this.translate();
  }
  setBuildings(features: Array<{properties?: Record<string, unknown>}>, sceneId: string): void {
    if (sceneId !== this.buildingSceneId) this.noticeDismissed = false;
    this.buildingSceneId = sceneId;
    this.missing = features.length > 0 && !features.some(item => {
      const height = item.properties?.height_m;
      return typeof height === 'number' && Number.isFinite(height) && height > 0;
    });
    this.translate();
  }
  setRouting(routing: boolean): void {
    if (routing === (this.exploreView !== null)) return;
    if (routing) {
      this.exploreView = this.snapshot();
      if (this.view === 'terrain') this.setMode('buildings', false);
    } else {
      const state = this.exploreView!;
      this.exploreView = null;
      this.setMode(state.mode, false);
      if (state.pitch !== this.map.getPitch() || state.bearing !== this.map.getBearing()) {
        this.map.easeTo({pitch: state.pitch, bearing: state.bearing, duration: CAMERA_TRANSITION_MS});
      }
    }
  }
  setMode(mode: DisplayMode, camera = true, duration = 0): void {
    if (mode === 'terrain' && !this.canShowTerrain) return;
    const previous = this.view;
    this.endDrag(); this.view = this.available ? mode : 'flat';
    if (previous !== this.view) this.onViewChanged();
    if (camera) {
      const target = this.enabled ? {pitch: 52} : {pitch: 0, bearing: this.outputBearing()};
      if (duration) this.map.easeTo({...target, duration});
      else this.map.jumpTo(target);
    }
    this.refresh(); this.translate();
  }
  reset(camera = true): void { this.suspended = null; this.setMode('flat', camera); }
  restore(state: Preview3DState): void {
    this.setMode(state.mode, false);
    this.map.jumpTo({pitch: state.pitch, bearing: state.bearing});
  }
  suspendSelection(): void {
    if (!this.available || this.suspended) return;
    this.suspended = this.snapshot(); this.setMode('flat');
  }
  restoreSelection(): void {
    if (!this.suspended) return;
    const state = this.suspended; this.suspended = null; this.restore(state);
  }
  refresh(): void {
    const map = this.map;
    const visible = this.showsBuildings && map.getLayer('buildings')
      && map.getLayoutProperty('buildings', 'visibility') !== 'none';
    if (!visible) { if (map.getLayer(BUILDINGS_3D)) map.removeLayer(BUILDINGS_3D); return; }
    const color = map.getPaintProperty('buildings', 'fill-color') as string | ExpressionSpecification;
    if (!map.getLayer(BUILDINGS_3D)) map.addLayer({id: BUILDINGS_3D, type: 'fill-extrusion', source: 'buildings',
      filter: ['>', ['coalesce', ['get', 'height_m'], 0], 0],
      paint: {'fill-extrusion-height': ['*', ['get', 'height_m'], metersScale], 'fill-extrusion-base': 0,
        'fill-extrusion-color': color, 'fill-extrusion-opacity': 1}});
    else map.setPaintProperty(BUILDINGS_3D, 'fill-extrusion-color', color);
    map.moveLayer(BUILDINGS_3D);
    for (const layer of map.getStyle().layers) if (layer.type === 'symbol') map.moveLayer(layer.id);
  }
}
