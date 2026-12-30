import {metersScale} from './routing/geometry';
import type {IControl, Map as MapLibreMap, ExpressionSpecification} from 'maplibre-gl';
import {fadeByZoom} from './building-detail';
import {BUILDING_TRANSITION, CITY_SOURCE} from './vector-tiles';
import {i18n} from './i18n';
import './preview-3d.css';

export const BUILDINGS_3D = 'buildings-3d';
export const CAMERA_TRANSITION_MS = 400;
const EXTRUSION_ZOOM = [12.5, 12.75] as const;
const EXTRUSION_ENTER_PITCH = 6;
const EXTRUSION_LEAVE_PITCH = 2;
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
  private tilted = false;
  private tileOpacity = 0;
  onToggle: (mode: ViewMode) => void = () => {};
  onOptionsChanged: () => void = () => {};
  onViewChanged: () => void = () => {};

  constructor(private readonly outputBearing: () => number,
              private readonly byDistance: (filter: ExpressionSpecification) => ExpressionSpecification) {}
  get canChooseView(): boolean { return this.available && !this.suspended; }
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
    this.notice.className = 'preview-3d-notice'; this.notice.setAttribute('role', 'status');
    this.closeNotice.type = 'button'; this.closeNotice.className = 'preview-3d-notice-close';
    this.closeNotice.textContent = '×';
    this.closeNotice.onclick = () => { this.noticeDismissed = true; this.translate(); map.getCanvas().focus(); };
    this.notice.append(this.noticeText, this.closeNotice);
    this.status.className = 'preview-3d-progress'; this.status.setAttribute('role', 'status');
    this.statusText.id = 'preview-3d-stage';
    this.progress.setAttribute('aria-labelledby', this.statusText.id);
    this.retry.type = 'button';
    this.retry.onclick = () => { map.getCanvas().focus(); this.onViewChanged(); };
    this.status.append(this.statusText, this.progress, this.retry);
    this.root.append(this.notice, this.status);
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
    map.on('pitch', this.updateTilt);
    i18n.on('languageChanged', this.translate); this.translate();
    return this.root;
  }
  onRemove(): void {
    this.endDrag(); this.abort.abort(); i18n.off('languageChanged', this.translate);
    this.map.off('pitch', this.updateTilt);
    if (this.map.getLayer(BUILDINGS_3D)) this.map.removeLayer(BUILDINGS_3D);
    this.root.remove();
  }
  private readonly updateTilt = (): void => {
    const pitch = this.map.getPitch();
    const tilted = this.tilted ? pitch > EXTRUSION_LEAVE_PITCH : pitch >= EXTRUSION_ENTER_PITCH;
    if (tilted === this.tilted) return;
    this.tilted = tilted;
    if (this.showsBuildings) this.refresh();
  };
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
    else this.onOptionsChanged();
  }
  setBuildings(features: Array<{properties?: Record<string, unknown>}>, sceneId: string): void {
    this.setBuildingHeight(features.length > 0, features.some(item => {
      const height = item.properties?.height_m;
      return typeof height === 'number' && Number.isFinite(height) && height > 0;
    }), sceneId);
  }
  setBuildingHeight(present: boolean, measured: boolean, sceneId: string): void {
    if (sceneId !== this.buildingSceneId) this.noticeDismissed = false;
    this.buildingSceneId = sceneId;
    this.missing = present && !measured;
    this.translate();
  }
  setTileOpacity(opacity: number): void {
    this.tileOpacity = opacity;
    if (this.map.getLayer(BUILDINGS_3D)?.source === CITY_SOURCE)
      this.map.setPaintProperty(BUILDINGS_3D, 'fill-extrusion-opacity', opacity);
  }
  setRouting(routing: boolean): void {
    if (routing === (this.exploreView !== null)) return;
    if (routing) {
      this.exploreView = this.snapshot();
      if (this.view === 'terrain') this.setMode('buildings', false);
      else this.onOptionsChanged();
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
    this.refresh(); this.translate(); this.onOptionsChanged();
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
    const visible = this.showsBuildings && this.tilted && map.getLayer('buildings')
      && map.getLayoutProperty('buildings', 'visibility') !== 'none';
    if (!visible) { if (map.getLayer(BUILDINGS_3D)) map.removeLayer(BUILDINGS_3D); return; }
    const color = map.getPaintProperty('buildings', 'fill-color') as string | ExpressionSpecification;
    const footprint = map.getLayer('buildings')!;
    const vector = footprint.source === CITY_SOURCE;
    const top: ExpressionSpecification = ['coalesce', ['get', 'extrusionTop'], ['get', 'height_m'], 0];
    const filter = this.byDistance(['>', top, 0]);
    if (!map.getLayer(BUILDINGS_3D)) {
      map.addLayer({id: BUILDINGS_3D, type: 'fill-extrusion', source: footprint.source,
        ...(vector && {'source-layer': footprint.sourceLayer}),
        minzoom: vector ? footprint.minzoom : EXTRUSION_ZOOM[0], filter,
        paint: {'fill-extrusion-height': ['*', top, metersScale],
          'fill-extrusion-base': ['*', ['coalesce', ['get', 'extrusionBase'], 0], metersScale],
          'fill-extrusion-color': color,
          ...(vector && {'fill-extrusion-opacity-transition': BUILDING_TRANSITION}),
          'fill-extrusion-opacity': vector ? this.tileOpacity : fadeByZoom(EXTRUSION_ZOOM, 0, 1)}});
    }
    else {
      map.setFilter(BUILDINGS_3D, filter);
      map.setPaintProperty(BUILDINGS_3D, 'fill-extrusion-color', color);
    }
    map.moveLayer(BUILDINGS_3D);
    for (const layer of map.getStyle().layers) if (layer.type === 'symbol') map.moveLayer(layer.id);
  }
}
