import {enableMobileResolution} from './mobile-resolution';
import {BUILDING_TRANSITION, CITY_SOURCE, citySource} from './vector-tiles';
import {BUILDING_FILL_ZOOM, BUILDING_OUTLINE_ZOOM, fadeByZoom, splitBuildings} from './building-detail';
// 初始化 MapLibre 预览器并处理地图交互命令。
import { i18n, setLanguage } from './i18n';
import * as maplibregl from 'maplibre-gl';
import { type ExpressionSpecification, type Map as MapLibreMap, type Marker } from 'maplibre-gl';
import './style.css';
import type {Point} from './transit-badge-layout.js';
import {createLabelLayout} from './label-layout';
import {badgeMetrics, badgeStyle, paintTransitBadge, sizeTransitBadge, placeTransitBadges} from './transit-badges';
import { PreviewPerformance } from './performance';
import {GrowthTrack, growthGeometry, growthSources, type GrowthSource, type GrowthBounds, type GrowthFeature} from './growth-replay';
import {BRIDGE_SHADOW_BEFORE, PreviewTerrain, SHADE} from './preview-terrain';
import {syncPoiSource, featureIds, ridePoiFilter, ridePoiVisible, stationAnchors, stationFacilityOffset, stationIconOffset, stationStopIds} from './poi-anchors';
import { setUiAppearance, prefersDark, observeMapAppearance } from './ui-appearance';
import { SurfaceDistanceLayer } from './surface-distance-layer';
import { AreaSurfaceLayer } from './area-surface-layer';
import { NavigationControl, ROUTE_STOP_LAYER } from './routing/ui';
import {routeRoadLine, searchRoadLayers, type NavigationRoadStyle} from './routing/route-layers';
import { Preview3D, BUILDINGS_3D, CAMERA_TRANSITION_MS } from './preview-3d';
import { PreviewControls, type LayerPreset } from './preview-controls';
import { showObjectCard } from './object-card';
import {SearchMap} from './search-map';
import type {SearchFeature} from './preview-search';
import { queryRenderedFeatures, queryRenderedFeaturesOnce, setFeatureQueryErrorHandler } from './rendered-features';
import {ArtworkView, type ArtworkDelivery, type ArtworkTool, type ArtworkObserveAction, type ArtworkPick} from './artwork-view';
import {chunkedProvider, embeddedProvider, httpProvider, resolveOfflineBoot, type ResourceProvider,
  type FullTheme, type SceneManifest, type EmbeddedPayload, type ChunkedSceneMeta, type ChunkTransport, type ResolvedOfflineBoot} from './scene-resources';
import {fromGeo, geoBounds, geoCorners} from './routing/geometry';
import {buildRoadLayers, roadFilter, roadColor, roadWidth,
  navigationWidth, navigationWidthMeters, trafficLayers, prepareTrafficFeatures,
  trafficStyles, trafficColor, trafficOpacity, type RoadLayer} from './road-paint';
import {applyPreviewQuality, htmlPreviewQuality, previewTolerance, readPreviewQuality, DEFAULT_PREVIEW_QUALITY,
  type PreviewQuality} from './preview-quality';
import type { Edge, Endpoint, RouteResult } from './routing/types';
import './interface-style.css';
import {PreviewTrees, TREE_MIN_ZOOM} from './preview-trees';
import {installMapControls, savedSizes} from './map-controls';
import {browseCamera} from './browse-camera';
import './responsive.css';

const QUALITY_SAMPLE = new URLSearchParams(window.location.search).has('qualitySample');
if (QUALITY_SAMPLE) {
  const read = async (path: string) => {
    const response = await fetch(new URL(path, window.location.href));
    if (!response.ok) throw new Error(`Quality sample: HTTP ${response.status}`);
    return response;
  };
  const [scene, worker] = await Promise.all([
    read('./assets/preview-quality-sample.json').then(response => response.json()),
    read('./assets/maplibre-gl-csp-worker.js').then(response => response.text()),
  ]);
  window.__CSL_SCENE__ = scene;
  window.__CSL_SCENE_WORKER_SRC__ = worker;
  document.body.classList.add('quality-sample');
}
const offlineBoot = resolveOfflineBoot();
const cityTiles = offlineBoot?.kind === 'chunked' ? offlineBoot.manifest.vectorTiles : undefined;
const EMBEDDED = offlineBoot !== null;
const browsing = EMBEDDED && !QUALITY_SAMPLE;
// 导出时指定的初始区域有自己的取景和裁剪边界。
const coverMap = browsing && !offlineBoot!.manifest.initialRegion;
void setLanguage(document.documentElement.lang || 'zh-CN');
if (EMBEDDED) {
  try {
    const workerSource = String((globalThis as any).__CSL_SCENE_WORKER_SRC__ ?? '');
    maplibregl.setWorkerUrl(URL.createObjectURL(
      new Blob([workerSource], { type: 'text/javascript' })));
  } catch (error) {
    throw new Error(i18n.t("main_ui_2bce5cc92a"), { cause: error });
  }
} else {
  maplibregl.setWorkerUrl(new URL('./assets/maplibre-gl-csp-worker.js', window.location.href).href);
}


type PreviewCommand = { type: string; inspectorSession?: number; sceneId?: string; revision?: number; manifestUrl?: string; preserveArtwork?: boolean;
  artwork?: ArtworkDelivery; documentEpoch?: number; artworkRevision?: number;
  observation?: {scale?: number; x?: number; y?: number};
  tool?: ArtworkTool; action?: ArtworkObserveAction;
  quality?: PreviewQuality; requestId?: string;
  theme?: FullTheme; layer?: string; visible?: boolean; mode?: string;
  options?: Record<string, any>; appearance?: 'light' | 'dark';
  language?: string; rotation?: number; worldBounds?: [number, number, number, number];
  featureId?: string; selection?: any; locate?: boolean; data?: GeoJSON.FeatureCollection;
  job?: string; stage?: number; assets?: Record<string, string>; growthLayers?: string[];
  layers?: Record<string, boolean>; symbolLayers?: Record<string, boolean>;
  enabled?: boolean; rotationEnabled?: boolean; guideAvailable?: boolean; pendingLayers?: string[]; lockedLayers?: string[];
  immersive?: boolean; road?: boolean; district?: boolean; gameNames?: boolean; textOnly?: boolean;
  icons?: Record<string, boolean>; names?: Record<string, boolean> };
declare global { interface Window { cslPreview: { dispatch: (command: PreviewCommand) => Promise<void> };
  chrome?: { webview?: { postMessage: (message: string) => void;
    addEventListener: (name: string, listener: (event: MessageEvent) => void) => void } };
  webkit?: { messageHandlers?: { cslPreview?: { postMessage: (message: unknown) => void } } };
  __cmmObserve?: (map: MapLibreMap) => void;
  __CSL_CHUNK_SCENE__?: ChunkedSceneMeta; __CSL_CHUNK_TRANSPORT__?: ChunkTransport;
  __CSL_SCENE__?: EmbeddedPayload; __CSL_SCENE_WORKER_SRC__?: string;
  __CSL_PREVIEW_QUALITY__?: PreviewQuality;
  __CSL_NATIVE_CAMERA__?: () => {enabled: boolean; pitch: number; bearing: number; moving: boolean; extrusion: boolean} } }

const status = document.querySelector<HTMLDivElement>('#status')!;
let offlineStarting = EMBEDDED;
let offlineFailed = false;

function setError(text: string): void {
  delete status.dataset.loading;
  status.textContent = text;
  status.hidden = text === '';
}
const selection = document.querySelector<HTMLDivElement>('#selection')!;
type PaintProperty = Parameters<MapLibreMap['setPaintProperty']>[1];

const sourceIds: Record<string, string> = { roads: 'roads',
  buildings: 'buildings', naturalLandscape: 'natural-landscape', functionalAreas: 'functional-areas', builtArea: 'built-area', forest: 'forest',
  water: 'water', railway: 'railway', transit: 'transit', stations: 'stations', traffic: 'traffic',
  districts: 'districts', zones: 'zones', pois: 'pois',
  transitViewPois: 'transit-view-pois', labels: 'labels',
  inspectorSelection: 'inspector-selection', searchSelection: 'search-selection',
  buildingHighlight: 'building-highlight' };
let initialQualityRecovery: string[] = [];
let previewQuality = EMBEDDED ? savedSizes(htmlPreviewQuality(offlineBoot!.manifest.htmlQuality ?? 'standard'))
  : readPreviewQuality(window.__CSL_PREVIEW_QUALITY__ ?? DEFAULT_PREVIEW_QUALITY,
      DEFAULT_PREVIEW_QUALITY, fields => { initialQualityRecovery = fields; });
const railwayLayers: string[] = [];
const groups: Record<string, string[]> = {
  satellite: ['satellite'], terrain: ['terrain', SHADE, 'forest'], built_area: ['built-area', 'built-area-surface'], forest: ['forest-surface'], poi_area: ['poi-area'],
  water: ['water-fill', 'water-shore'], building: ['buildings', 'buildings-outline'],
  natural_landscape: ['natural-landscape-fill', 'natural-landscape-outline'],
  road: [], railway: railwayLayers, traffic: trafficLayers.map(layer => layer.id),
  transit: ['tv-line', 'tv-station', 'tv-station-interchange', 'tv-poi'],
  metro: ['transit', 'stations'],
  district: ['district-fill', 'district-border'], zone: ['zone-fill', 'zone-border'],
  poi: ['pois', 'transit-pois'], label: ['district-labels', 'road-labels'], watermark: [] };
// 后端分组只用于绘制顺序；可见性和上下文分组有独立语义，不能成为第二套图层堆叠。
const renderGroups: Record<string, string[]> = {
  satellite: ['satellite'], terrain: ['terrain', SHADE, 'forest'], built_area: ['built-area', 'built-area-surface'], forest: ['forest-surface'],
  poi_area: ['poi-area'],
  water: ['water-fill', 'water-shore'], building: ['buildings', 'buildings-outline'],
  natural_landscape: groups.natural_landscape,
  road: [],
  railway: railwayLayers, traffic: trafficLayers.map(layer => layer.id),
  district: ['district-fill', 'district-border', 'district-surface'],
  zone: ['zone-fill', 'zone-border', 'zone-surface'],
  transit: ['transit', 'stations', 'tv-line', 'tv-station', 'tv-station-interchange'],
  poi: ['pois', 'transit-pois', 'tv-poi'], label: ['district-labels', 'road-labels'], watermark: [],
};
const customLayers: string[] = [];
type LabelMarker = {marker: Marker; group: string; labelType: string; featureColor?: string; transitStationName?: boolean};
const markers = new Map<string, LabelMarker>();
let currentSceneId = '', currentRevision = -1, loadGeneration = 0;
let presentedRevision = -1;
let focusAnimationGeneration = 0;
let sourceData: Record<string, any> = {};
type Replay = {manifest: SceneManifest; job: string; stage: number; userLayers: Record<string, boolean>;
  present: Record<string, any>; tracks: Map<GrowthSource, GrowthTrack>; allowed: Set<string>;
  bounds?: GrowthBounds; symbolStage?: number; roadLabels?: GrowthFeature[]; poiSymbols?: GrowthFeature[]};
let replay: Replay | null = null;
let replayGeneration = 0;
let cancelGrowthPaint: (() => void) | undefined;
let scheduledSeek = 0;
let replayLines: {url: string; data: Record<string, GrowthFeature[]>} | undefined;
let mapPoiDisplayFeatures: any[] = [];
let transitPoiDisplayFeatures: any[] = [];
const roadFeatures = new Map<string, GeoJSON.Feature<GeoJSON.Geometry, Record<string, any>>>();
let sceneProvider: ResourceProvider | null = null;
let trafficRequest: AbortController | null = null;
let trafficSource: {revision: number; noData: GeoJSON.Feature[]; standalone: boolean} | null = null;
let transitStationDisplayFeatures: any[] = [];
let registeredIcons = new Map<string, ImageData>();
let sharedAtlasUrl: string | undefined;
let labelLayoutKey = '';
let transitBadgeLayoutKey = '';
let labelLayoutTime = -Infinity, labelTimer = 0, labelDirty = false;
let labelQueryRetry = false;
const symbolFadeDuration = 300;
let poiAnchorInputs: unknown[] = [];
const labelMeasure = document.createElement('canvas').getContext('2d')!;
const labelWidths = new Map<string, {font: string; width: number}>();
let currentManifest: SceneManifest | null = null, currentTheme: FullTheme | null = null;
let artworkBrowseTheme: FullTheme | null = null;
let artworkBrowseLayers: Record<string, boolean> | null = null;
const roadWarning = document.createElement('div');
roadWarning.className = 'road-warning'; roadWarning.hidden = true;
roadWarning.setAttribute('role', 'status'); document.body.appendChild(roadWarning);
function updateRoadWarning(): void {
  roadWarning.hidden = !EMBEDDED || !currentManifest?.roadOrder?.flatGroups?.length;
  roadWarning.textContent = roadWarning.hidden ? '' : i18n.t('roads_local_flat_fallback');
}
i18n.on('languageChanged', updateRoadWarning);
let selectedWorldBounds: [number, number, number, number] | null = null;
let selectionStart: { x: number; y: number } | null = null, selectionMode = false;
let suppressNextClick = false;
let hoverFrame = 0;
let hoverPoint: {x: number; y: number} | null = null;
let contextMode: 'map' | 'transit' = 'map';
const hiddenMapTransitModes = {map: new Set<string>(), transit: new Set<string>()};
let contextOptions: Record<string, any> = {};
let builtSurfaceLayer: SurfaceDistanceLayer | null = null;
let forestSurfaceLayer: SurfaceDistanceLayer | null = null;
const areaSources = {district: 'districts', zone: 'zones'} as const;
const areaKinds = ['district', 'zone'] as const;
const areaSurfaces: Partial<Record<keyof typeof areaSources, AreaSurfaceLayer>> = {};
function usesAreaSurfaces(manifest: SceneManifest | null): boolean {
  return !EMBEDDED && !QUALITY_SAMPLE && manifest?.areaSurfaces === true;
}
let objectCard: maplibregl.Popup | undefined;
let inspectorSelectionId = '';
let inspectorSelectedFeature: any | null = null;
const watermark = document.createElement('div');
watermark.className = 'preview-watermark'; document.body.appendChild(watermark);

function postEvent(type: string, payload: Record<string, unknown> = {}): void {
  const event = { type, sceneId: currentSceneId, revision: currentRevision, ...payload };
  if (QUALITY_SAMPLE && window.parent !== window) {
    window.parent.postMessage(event, window.location.origin); return;
  }
  if (window.chrome?.webview) window.chrome.webview.postMessage(JSON.stringify(event));
  else window.webkit?.messageHandlers?.cslPreview?.postMessage(event);
}
function errorDetails(error: unknown) {
  const message = error instanceof Error ? error.message : String(error);
  return {message, details: error instanceof Error ? error.stack : message};
}
function reportError(error: unknown, identity?: {sceneId?: string; revision?: number; stage?: string}, fatal = true): void {
  const failure = errorDetails(error);
  if (fatal && offlineStarting) {
    offlineFailed = true;
    console.error(error);
    setError(status.dataset.loadFailed ?? 'Could not open the map.');
  } else if (fatal) setError(i18n.t("main_reportError_8a023d6da8", { p0: failure.message }));
  postEvent('renderError', {...failure, fatal, ...identity});
}
const queryNotice = document.createElement('div');
queryNotice.className = 'query-notice'; queryNotice.hidden = true;
queryNotice.setAttribute('role', 'status'); document.body.appendChild(queryNotice);
let queryNoticeScene = '', reportedQueryErrors = new Set<string>();
function reportQueryFailure(error: unknown): void {
  const scene = `${currentSceneId}:${currentRevision}`;
  if (queryNoticeScene !== scene) { queryNoticeScene = scene; reportedQueryErrors.clear(); }
  const details = error instanceof Error ? error.message : String(error);
  if (reportedQueryErrors.has(details)) return;
  reportedQueryErrors.add(details);
  const message = i18n.t('viewer_query_skipped');
  if (EMBEDDED) { queryNotice.textContent = message; queryNotice.hidden = false; }
  postEvent('renderError', {stage: 'featureQuery', message, details, fatal: false, severity: 'info'});
}
setFeatureQueryErrorHandler(reportQueryFailure);
i18n.on('languageChanged', () => { queryNotice.textContent = i18n.t('viewer_query_skipped'); });
const smooth = browsing && offlineBoot!.manifest.htmlQuality === 'smooth';
const transparentOutline = 'rgba(0,0,0,0)';
const fastBuildingOutline = () => smooth && !cityTiles && !artworkBrowseTheme;
const mobileSmooth = smooth && matchMedia('(pointer: coarse)').matches;
function pixelRatio() {
  const ratio = window.devicePixelRatio * previewQuality.pixelScale;
  return mobileSmooth ? Math.min(2, ratio) : ratio;
}
const map: MapLibreMap = new maplibregl.Map({ container: 'map', style: { version: 8, sources: {},
  layers: [{ id: 'background', type: 'background', paint: { 'background-color': '#eef1f4' } }] },
  center: [0, 0], zoom: 12, minZoom: 8, maxZoom: 24, attributionControl: false,
  renderWorldCopies: false, pitchWithRotate: false, dragRotate: false, maxPitch: 60, fadeDuration: symbolFadeDuration,
  localIdeographFontFamily: false, canvasContextAttributes: {antialias: !mobileSmooth || Boolean(cityTiles)},
  pixelRatio: pixelRatio() });
const citySpec = cityTiles && offlineBoot?.kind === 'chunked' ? citySource(cityTiles, offlineBoot.transport) : undefined;
let buildingsVisible = !cityTiles || map.getZoom() >= cityTiles.buildingZoom;
if (cityTiles) map.on('zoom', () => {
  const next = map.getZoom() >= cityTiles.buildingZoom;
  if (next === buildingsVisible) return;
  buildingsVisible = next;
  updateBuildingOpacity();
});
if (mobileSmooth && !cityTiles) enableMobileResolution(map, pixelRatio);
else window.addEventListener('resize', () => {
  const ratio = pixelRatio();
  if (map.getPixelRatio() !== ratio) map.setPixelRatio(ratio);
});
let mapStarted = false;
map.on('error', event => reportError(event.error, undefined, !mapStarted || offlineStarting));
map.on('webglcontextlost', () => postEvent('previewContextLost'));
map.on('webglcontextrestored', () => postEvent('previewContextRestored'));
const artworkView = new ArtworkView(map,
  (type, data) => {
    if (type === 'artworkViewChanged') drawWorldSelection();
    postEvent(type, data);
  }, () => {
    if (selectionMode || selectionStart) clearWorldSelection();
    preview3d.setAvailable(currentManifest !== null && (EMBEDDED || !currentManifest.exportRegion));
    if (artworkBrowseTheme) {
      const theme = artworkBrowseTheme;
      artworkBrowseTheme = null;
      refreshBuildingDetail();
      applyTheme(theme);
    }
    if (artworkBrowseLayers) {
      const layers = artworkBrowseLayers; artworkBrowseLayers = null;
      for (const [layer, visible] of Object.entries(layers)) void setLayerVisibility(layer, visible);
    }
    labelLayoutKey = ''; scheduleLabels(); }, pickObjectAt);
map.addControl(new maplibregl.ScaleControl({ maxWidth: 140, unit: 'metric' }), 'bottom-left');
const preview3d = new Preview3D(() => outputBearing(outputRotation), byDistance);
map.addControl(preview3d, 'bottom-right');
const trees = new PreviewTrees(map, symbolFadeDuration);
const terrain = new PreviewTerrain(map, () => {
  syncTrees();
  syncBridgeStyle();
  if (!terrain.bridges) return;
  map.setLayoutProperty(SHADE, 'visibility', currentManifest?.layers.terrain === false ? 'none' : 'visible');
  map.setPaintProperty(SHADE, 'raster-opacity', Number(token('terrain').opacity ?? 1)*contextFade());
  preview3d.refresh();
}, stage => preview3d.setStage(stage));
function syncTerrain(): void {
  const manifest = currentManifest;
  if (!manifest?.preview3d || !sceneProvider) {
    terrain.clear();
    return;
  }
  const key = JSON.stringify([manifest.sceneId, manifest.world.bounds]);
  if (preview3d.mode !== 'terrain') {
    terrain.clear(key);
    return;
  }
  void terrain.load(key, sceneProvider, manifest.preview3d.url)
    .catch(error => reportError(error, {sceneId: manifest.sceneId, revision: manifest.revision, stage: 'preview3d'}, false));
}

const routeStyle: NavigationRoadStyle = {
  properties: edge => navigationRoadStyle(roadFeatures.get(edge.sourceSegmentId)?.properties, edge),
  width: (casing, alternative) => navigationWidth(currentTheme?.road, casing, alternative),
  widthMeters: edge => navigationWidthMeters(currentTheme?.road, routeStyle.properties(edge)),
};


const treeNotice = document.createElement('div');
treeNotice.className = 'query-notice'; treeNotice.hidden = true;
treeNotice.setAttribute('role', 'status'); document.body.appendChild(treeNotice);
function syncTrees(): void {
  treeNotice.hidden = true;
  const manifest = currentManifest;
  if (!manifest || !sceneProvider || QUALITY_SAMPLE) return trees.clear();
  void trees.sync(manifest, sceneProvider, preview3d.mode, terrain.ground).catch(error => {
    trees.clear();
    reportError(error, {sceneId: manifest.sceneId, revision: manifest.revision, stage: 'trees3d'}, false);
    treeNotice.textContent = i18n.t('map_trees3dFailed');
    treeNotice.hidden = false;
  });
}
let nearTrees = map.getZoom() >= TREE_MIN_ZOOM;
map.on('zoom', () => {
  const near = map.getZoom() >= TREE_MIN_ZOOM;
  if (near !== nearTrees) { nearTrees = near; syncTrees(); }
});
const navigation: NavigationControl = new NavigationControl(map,
  () => selectionMode || selectionStart !== null,
  navigationPlaceAt, routeStyle, preview3d);
navigation.onNavigationOpened = () => {
  requestVectorSearch();
  postEvent('navigationOpened');
};
let rideRoute: RouteResult | null = null;
let rideStopIds = new Set<string>(), rideLineIds = new Set<number>();
let rideBuildingIds = new Set<string>();
navigation.onRideSegmentsOnlyChanged = (route, stations) => {
  if (route === rideRoute) return;
  rideRoute = route;
  const rides = route?.legs?.filter(leg => leg.mode === 'ride') ?? [];
  rideStopIds = new Set(rides.flatMap(leg => leg.stopSequence!.map(stop => stop.stopId)));
  rideLineIds = new Set(rides.map(leg => Number(leg.lineId)));
  rideBuildingIds = new Set(Object.values(stations ?? {}).flatMap(station =>
    station.platforms.some(id => rideStopIds.has(id)) ? station.buildingIds ?? [] : []));
  updateTransitFilters(selectedTransitRouteIds());
  labelLayoutKey = ''; scheduleLabels();
};
preview3d.onToggle = mode => navigation.simulation.setView(mode);
let quickLayersEnabled = EMBEDDED;
let changingExportLayers = false;
let lastPreset: LayerPreset = 'standard';
let quickSymbolLayers: Record<string, boolean> | undefined;
let quickLayerState: Record<string, boolean> | undefined;
let pendingQuickLayers = new Set<string>();
let lockedQuickLayers: string[] = [];
let immersive = false;
let lineInspectionFocus = false;
let searchFocus = false;
const searchMap = new SearchMap(map, features => {
  const active = features.length > 0;
  if (searchFocus !== active) {
    searchFocus = active;
    if (active) for (const item of markers.values())
      if (item.group === 'poi') item.marker.getElement().style.display = 'none';
    browseView?.search(active);
    syncPoiLayerVisibility();
    labelLayoutKey = ''; scheduleLabels();
  }
  setFeatureHighlight('search-selection', features);
}, () => {
  navigation.simulation.stop();
  preview3d.reset(false);
  objectCard?.remove();
});
const previewControls = new PreviewControls(navigation, searchMap, () => {
  if (!replay || replay.stage === 100) {
    requestVectorSearch();
    requestLayerSources?.('poi');
    requestLayerSources?.('district');
  }
}, feature => {
  navigation.simulation.stop(); locateGeometry(feature.geometry);
  setFeatureHighlight('search-selection', [feature]);
}, (layer, visible) => {
  if (EMBEDDED) {
    if (browsing && layer === 'satellite') void changeExportLayers(() => setLayerVisibility(layer, visible));
    else void setLayerVisibility(layer, visible).catch(error => reportError(error, undefined, false)).finally(() => updateQuickLayers());
  } else {
    quickLayerState = {...quickLayerState, [layer]: visible};
    pendingQuickLayers.add(layer);
    updateQuickLayers();
    postEvent('requestLayerVisibility', {layer, visible});
  }
}, (mode, visible) => {
  const hidden = hiddenMapTransitModes[contextMode];
  if (visible) hidden.delete(mode); else hidden.add(mode);
  updateQuickLayers();
  updateTransitViewLayout();
  transitBadgeLayoutKey = ''; labelLayoutKey = ''; scheduleLabels();
}, browsing ? 'map_home' : 'controls_fit', resetMapView, delta => {
  navigation.simulation.stop(); map.zoomTo(map.getZoom() + delta);
}, type => {
  if (type === 'mapInteractionGuideOpened') navigation.simulation.stop();
  postEvent(type);
}, () => map.getCanvas().focus(), EMBEDDED,
  feature => {
    const active = feature?.properties.geometryRole === 'transit-line';
    setFeatureHighlight('search-selection', feature ? [feature] : []);
    if (active === lineInspectionFocus) return;
    lineInspectionFocus = active;
    document.body.classList.toggle('line-inspection-focus', active);
    if (currentManifest && map.getLayer('transit')) applyContextStyling();
  },
  !EMBEDDED && new URLSearchParams(location.search).get('desktopUi') === '1'
    ? delta => postEvent('requestMapRotation', {delta}) : undefined,
  browsing ? preset => void changeExportLayers(() => applyLayerPreset(preset)) : undefined);
map.addControl(previewControls.viewControl, 'bottom-right');
let browseView: ReturnType<typeof browseCamera> | undefined;
let interacted = false;
if (coverMap) map.on('movestart', event => { if (event.originalEvent) interacted = true; });
function resetMapView(): void {
  if (browseView) { preview3d.reset(false); browseView.home(CAMERA_TRANSITION_MS); }
  else fitBounds(CAMERA_TRANSITION_MS);
}
const refreshViews = installMapControls(map, preview3d, previewControls, browsing ? previewQuality : undefined,
  quality => void dispatch({type:'setPreviewQuality',quality}), () => previewControls.handleBack(),
  {
    available: () => !!currentManifest?.trees3d && !QUALITY_SAMPLE,
    enabled: () => trees.enabled,
    setEnabled: enabled => { trees.enabled = enabled; syncTrees(); },
  });
preview3d.onViewChanged = () => {
  if (preview3d.mode === 'terrain') requestVectorSearch(['roads']);
  syncTerrain(); syncTrees();
};
function updateZoomControls(): void {
  previewControls.setZoomAvailability(map.getZoom() < map.getMaxZoom(), map.getZoom() > map.getMinZoom(true));
}
map.on('zoom', updateZoomControls);
map.on('resize', updateZoomControls);
map.on('moveend', updateZoomControls);
updateZoomControls();

const sourceGroups: Record<string, string[]> = {
  satellite: ['satellite'], terrain: ['terrain', 'forest'], built_area: ['builtArea'], water: ['water'],
  road: ['roads'], building: ['buildings'], natural_landscape: ['naturalLandscape'], railway: ['railway'], traffic: ['traffic'],
  metro: ['transit', 'stations'], transit: ['transit', 'stations'], poi_area: ['functionalAreas'],
  label: ['labels'], district_text: ['labels'], poi: ['pois', 'transitViewPois'], district: ['districts'], zone: ['zones'],
};
function updateQuickLayers(): void {
  if (!currentManifest) return;
  const sources = currentManifest.sources;
  const available = new Set<string>(['label', 'watermark']);
  for (const [key, names] of Object.entries(sourceGroups)) if (names.some(name => name in sources)) available.add(key);
  available.delete(contextMode === 'transit' ? 'metro' : 'transit');
  if (currentManifest.terrainCorners?.length) available.add('terrain');
  if (currentManifest.satelliteAvailable || sources.satellite) available.add('satellite');
  if (currentManifest.surfaceFields?.builtArea) available.add('built_area');
  if (currentManifest.surfaceFields?.forest) available.add('forest');
  if (!browsing) available.delete('district_text');
  if (quickSymbolLayers) {
    available.delete('label');
    for (const key of ['poi_text', 'road_text', 'district_text']) available.add(key);
  }
  const layers = {...currentManifest.layers, ...quickLayerState, ...quickSymbolLayers};
  const parent = contextMode === 'transit' ? 'transit' : 'metro';
  let active: LayerPreset | undefined;
  if (browsing) {
    const presets: LayerPreset[] = [lastPreset, 'standard', 'traffic', 'transit'];
    active = presets.find(key => {
      if (key === 'transit' && hiddenMapTransitModes[contextMode].size) return false;
      const layer = key === 'transit' ? parent : key;
      if (key !== 'standard' && (!available.has(layer) || !(layer in layers))) return false;
      return Object.entries(presetLayers(key)).every(([id, value]) => layers[id] === value);
    });
  }
  previewControls.setLayers(layers, available, quickLayersEnabled && !changingExportLayers, pendingQuickLayers, lockedQuickLayers, active);
  const modes = new Set(contextTransitLines().map(line => String(line.properties.kind ?? '').toUpperCase()).filter(Boolean));
  previewControls.setMapTransitModes(modes, hiddenMapTransitModes[contextMode],
    quickLayersEnabled && available.has(parent) && layers[parent] === true);
}

const token = (name: string): Record<string, any> => currentTheme?.[name] ?? {};
function byDistance(filter?: any): any {
  if (!currentManifest?.distanceDetail || artworkBrowseTheme) return filter;
  const zoom = ['<=', ['coalesce', ['get', 'minDisplayZoom'], 0], ['zoom']];
  return filter ? ['all', filter, zoom] : zoom;
}
function add(layer: any): void {
  if (['roads', 'traffic', 'buildings'].includes(layer.source) && currentManifest?.distanceDetail)
    layer.filter = byDistance(layer.filter);
  if (cityTiles && (layer.source === 'roads' || layer.source === 'buildings')) {
    const key = layer.id.startsWith('overview-') ? 'overview' : layer.source;
    layer['source-layer'] = vectorLayer(key);
    layer.source = CITY_SOURCE;
  }
  map.addLayer(layer); customLayers.push(layer.id);
}
function vectorLayer(key: string): string {
  return sceneProvider?.usePaired && cityTiles?.pairedLayers[key] || key;
}
function removeCustomLayer(id: string): void {
  if (map.getLayer(id)) map.removeLayer(id);
  const index = customLayers.indexOf(id);
  if (index >= 0) customLayers.splice(index, 1);
  delete selectableObjects[id];
}
function applyRenderStack(): void {
  const stack = currentManifest?.renderStack;
  if (!stack?.length) return;
  const overlay = map.getLayer('inspector-selection-fill')
    ? 'inspector-selection-fill' : undefined;
  const ordered = [...stack, ...Object.keys(renderGroups).filter(key => !stack.includes(key))];
  for (const key of ordered) {
    for (const id of renderGroups[key] ?? []) {
      if (map.getLayer(id)) map.moveLayer(id, overlay);
    }
  }
  if (terrain.bridges?.ids.size) map.moveLayer(terrain.bridges.shadow.id, BRIDGE_SHADOW_BEFORE);
  if (terrain.bridges) map.moveLayer(terrain.bridges.id);
  preview3d.refresh();
}
function districtFillColor(): ExpressionSpecification {
  const district = token('district');
  const colors = district.fillColors ?? [district.fill ?? '#D9E8CC'];
  return ['to-color', ['at', ['%', ['coalesce', ['get', 'paletteIndex'], 0], colors.length], ['literal', colors]]];
}
function painterOrderedOpacity(value: number): ExpressionSpecification {
  // 自定义图层处于 MapLibre 半透明通道；水层常量透明度为一会被提前移入不透明通道。
  // 使用依赖数据的表达式保持实际透明度，同时阻止通道折叠。
  return ['*', value, ['coalesce',
    ['number', ['get', '__csl_preview_water_opacity']], 1]] as ExpressionSpecification;
}
// 离线浏览沿用紧凑的标注比例，编辑预览及其质量样例使用宿主比例。
function usesDistanceSizing(): boolean { return artworkBrowseTheme === null; }
const distanceZooms = [11, 13, 15, 17] as const;
function distanceSize(middle: number, zoom: number, farSize = middle * .75): number {
  const [far, start, end, near] = distanceZooms;
  if (zoom < start) {
    return farSize + (middle - farSize) * Math.max(0, (zoom - far) / (start - far));
  }
  return middle * (1 + .25 * Math.min(1, Math.max(0, (zoom - end) / (near - end))));
}
type NumericStyle = number | ExpressionSpecification;
function distanceExpression(at: (zoom: number) => NumericStyle): ExpressionSpecification {
  return ['interpolate', ['linear'], ['zoom'], ...distanceZooms.flatMap(z => [z, at(z)])] as ExpressionSpecification;
}
function lineScaleAt(zoom: number): number {
  return usesDistanceSizing() ? distanceSize(previewQuality.linePercent / 100, zoom) : 1;
}
function scaledLine(width: NumericStyle): NumericStyle {
  return usesDistanceSizing() ? distanceExpression(z => ['*', lineScaleAt(z), width]) : width;
}
function roadLineWidth(theme: FullTheme['road'] | undefined, layer: RoadLayer): NumericStyle {
  if (!layer.physicalAxis) return scaledLine(roadWidth(theme, layer));
  return ['interpolate', ['linear'], ['zoom'], ...[11, 13, 14, 15, 16, 17].flatMap(
    z => [z, ['*', lineScaleAt(z), roadWidth(theme, layer, z)]])] as ExpressionSpecification;
}
function previewFontSize(base: number, zoom: number): number {
  const middle = base * previewQuality.textPercent / 100 * (browsing ? .83 : 1);
  return usesDistanceSizing() ? distanceSize(middle, zoom, Math.min(middle * .5, 10)) : base;
}
function navigationRoadStyle(properties: SearchFeature['properties'] | undefined, edge?: Edge) {
  return {physicalWidth: properties?.physicalWidth ?? edge?.widthM ?? 0,
    styleKey: properties?.styleKey ?? (edge && `${edge.level}:${edge.mode.toLowerCase()}`),
    surfaceWidth: properties?.geometryRole === 'road-surface' ? properties.physicalWidth : 0};
}
let roadLayers: RoadLayer[] = [];
let bridgeIds: number[] | undefined;
function syncBridgeStyle(): void {
  // 路况贴地绘制，保留对应的道路并淡化桥面，避免遮挡路况色。
  const traffic = currentManifest?.sources.traffic && currentManifest.layers.traffic !== false;
  const ids = traffic ? undefined : terrain.ids;
  const opacity = currentManifest?.layers.road === false ? 0 : roadOpacity();
  terrain.bridges?.updatePaint(currentTheme?.road, traffic ? opacity * .45 : opacity);
  if (bridgeIds === ids) return;
  bridgeIds = ids;
  for (const layer of roadLayers) map.setFilter(layer.id, byDistance(roadFilter(currentTheme?.road, layer, bridgeIds)));
}
function contextFade(): number {
  return contextMode === 'transit'
    ? Math.max(.08, 1 - Math.max(0, Math.min(1, Number(contextOptions.transit_mask ?? .6)))) : 1;
}
function roadOpacity(): number {
  // MapLibre 5 按图层混合透明度；道路交叠处会叠加，不能等同于整组离屏合成。
  return contextMode === 'transit' && contextOptions.base_road === false ? 0
    : (currentTheme?.road.opacity ?? 1) * contextFade();
}
function addRoads(): void {
  const road = currentTheme?.road;
  const kinds = cityTiles && (sceneProvider?.usePaired && cityTiles.pairedRoadKinds || cityTiles.roadKinds);
  roadLayers = buildRoadLayers(kinds ?? replay?.tracks.get('roads')?.geometry ?? sourceData.roads?.features ?? []);
  if (cityTiles?.continuousRoadAxes || kinds && kinds.some(({properties}) =>
    properties.geometryRole === 'road-axis' && properties.rank === undefined)) {
    const axes: RoadLayer[] = [
      {id: 'road-axis-casing', role: 'road-axis', type: 'line', paint: 'border'},
      {id: 'road-axis-fill', role: 'road-axis', type: 'line', paint: 'fill'},
    ];
    if (cityTiles?.continuousRoadAxes) {
      roadLayers.push(...axes.map(layer => ({...layer, physicalAxis: true})));
    }
    roadLayers.push(...axes.map(layer => ({...layer, id: 'overview-' + layer.id})));
  } else if (cityTiles) {
    roadLayers = roadLayers.flatMap(layer => layer.role === 'road-axis'
      ? [{...layer, id: 'overview-' + layer.id}, layer] : [layer]);
  }
  for (const layer of roadLayers) {
    const {id, role, type, paint} = layer;
    const color = roadColor(road, layer);
    const range = role !== 'road-axis' ? {} : id.startsWith('overview-') ? {maxzoom: 12.5} : {minzoom: 12.5};
    add({id, type, source: 'roads', filter: roadFilter(road, layer, bridgeIds),
      ...range,
      layout: type === 'fill' ? {'fill-sort-key': ['get', 'sortKey']} : {
        'line-cap': role === 'road-edge' || role === 'road-axis' ? 'round' : 'butt',
        'line-join': 'round', 'line-sort-key': ['get', 'sortKey']},
      // 人为多边形切口不能获得 MapLibre 隐式轮廓。
      paint: type === 'fill' ? {'fill-color': color, 'fill-opacity': roadOpacity(), 'fill-antialias': false}
        : {'line-color': color, 'line-opacity': roadOpacity(), 'line-width': roadLineWidth(road, layer)}});
    if (paint === 'fill') selectableObjects[id] = {objectType: 'road', styleLayer: 'road', priority: 75};
  }
  groups.road = renderGroups.road = roadLayers.map(layer => layer.id);
}
function rebuildRoadLayers(): void {
  for (const {id} of roadLayers) removeCustomLayer(id);
  addRoads();
}

function buildingBaseColor(inner: boolean): ExpressionSpecification {
  const building = token('building');
  const fallback = ['to-color', building.fill ?? '#D8D2C6'] as ExpressionSpecification;
  if (building.colorMode === 'uniform') return fallback;
  const paired = cityTiles && sceneProvider?.usePaired && !cityTiles.pairedLayers.buildings;
  const field = paired ? (inner ? 'pairedOuterPoiColor' : 'pairedPoiColor') : (inner ? 'outerPoiColor' : 'poiColor');
  const poiColor = ['get', field] as ExpressionSpecification;
  const automatic = ['case', ['==', poiColor, null], fallback,
    ['interpolate', ['linear'], ['literal', Number(
      building.poiTintMix ?? building.poiTintMixWhite ?? .7)],
    0, ['to-color', poiColor], 1, building.poiTintBase ?? '#ffffff']] as ExpressionSpecification;
  const colors = Object.entries(building.categoryColors ?? {});
  if ((building.colorMode !== 'category') || colors.length === 0) return automatic;
  return ['match', ['get', inner ? 'outerColorCategory' : 'colorCategory'],
    ...colors.flatMap(([category, color]) => [category, ['to-color', color]]), automatic] as unknown as ExpressionSpecification;
}
function buildingColor(): ExpressionSpecification {
  const base = buildingBaseColor(false);
  const amount = token('building').innerLighten;
  if (amount == null) return base;
  return ['case', ['has', 'innerDepth'],
    ['interpolate', ['linear'], ['-', 1, ['^', 1 - amount, ['get', 'innerDepth']]],
      0, buildingBaseColor(true), 1, '#ffffff'],
    base] as ExpressionSpecification;
}
function showsTransportOverlay(): boolean {
  return contextMode === 'transit' ? !browsing || currentManifest?.layers.transit !== false
    : currentManifest?.layers.metro === true && !!contextOptions.layers;
}
function showsPoiTextOnly(): boolean {
  return contextMode === 'map' && currentManifest?.layers.label !== false && token('poiVisibility').textOnly === true;
}
function effectivePoiIcons(): Record<string, boolean> {
  const icons = {...(token('poiVisibility').icons ?? {})} as Record<string, boolean>;
  if (showsTransportOverlay() && !showsPoiTextOnly()) icons.transit = contextOptions.facilities_enabled !== false;
  return icons;
}
function poiLayers(serving: ExpressionSpecification[]): {id: string; source: string; filter: ExpressionSpecification}[] {
  const icons = effectivePoiIcons();
  const groups = ['transit', 'facility', 'ordinary', 'area'];
  const visibleGroups = groups.filter(group => icons[group] !== false);
  const ownGroup: ExpressionSpecification = ['in', ['coalesce', ['get', 'visibilityGroup'], ['get', 'poiGroup'],
    ['case', ['==', ['get', 'owner'], 'transit'], 'transit', 'ordinary']],
    ['literal', visibleGroups]];
  const lines: ExpressionSpecification = ['any', ['!=', ['get', 'lineRelated'], true], ...serving];
  const visible: ExpressionSpecification = ['all', ownGroup, lines,
    ...(rideRoute ? [ridePoiFilter(rideStopIds, rideLineIds, rideBuildingIds)] : []),
    ...groups.filter(group => icons[group] === false)
      .map<ExpressionSpecification>(group => ['!', ['in', group, ['coalesce', ['get', 'visibilityGroups'], ['literal', []]]]])];
  const zoom: ExpressionSpecification = ['zoom'];
  const mapFilter = (owner: '==' | '!='): ExpressionSpecification => ['all', visible, [owner, ['get', 'owner'], 'transit'],
    ['<=', ['get', 'minZoom'], zoom], ['in', zoom, ['get', 'visibleZooms']]];
  return [
    {id: 'pois', source: 'map-pois-displaced', filter: lineInspectionFocus ? alwaysFalseFilter() : mapFilter('!=')},
    {id: 'transit-pois', source: 'map-pois-displaced', filter: showsTransportOverlay() ? alwaysFalseFilter() : mapFilter('==')},
    {id: 'tv-poi', source: 'transit-view-pois-displaced', filter: ['all', visible, ['<=', ['coalesce', ['get', 'minZoom'], 0], zoom],
      ['any', ['==', ['get', 'iconStatus'], 'empty'], ['in', zoom, ['get', 'visibleZooms']]]]},
  ];
}
function contextTransitLines(): SearchFeature[] {
  const lines: SearchFeature[] = sourceData.transit?.features ?? [];
  const typeValues = contextOptions.types as unknown[] | undefined;
  if (typeValues == null && contextOptions.line_ids == null) return lines;
  const requestedTypes = new Set((typeValues ?? []).map((value: unknown) => String(value).toLowerCase()));
  const requestedIds = contextOptions.line_ids == null
    ? null : new Set((contextOptions.line_ids as unknown[]).map(value => Number(value)));
  return lines.filter(({properties}) => (typeValues == null || requestedTypes.has(String(properties.kind).toLowerCase()))
    && (requestedIds === null || requestedIds.has(Number(properties.lineId))));
}
function selectedTransitRouteIds(): number[] {
  const hidden = hiddenMapTransitModes[contextMode];
  return contextTransitLines().filter(({properties}) => !hidden.has(String(properties.kind).toUpperCase()))
    .map(({properties}) => Number(properties.lineId));
}
function servingLineFilters(ids: number[]): ExpressionSpecification[] {
  return ids.map(id => ['in', id, ['get', 'servingLineIds']]);
}
// 道路由路线的内外两层绘制，普通选中线不再重复覆盖。
const lineGeometry: ExpressionSpecification = ['all', ['==', ['geometry-type'], 'LineString'], ['!', ['has', 'surfaceWidth']]];
function updateTransitFilters(ids: number[]): void {
  const serving = servingLineFilters(ids);
  const lines: ExpressionSpecification = ['in', ['to-number', ['get', 'lineId']], ['literal', ids]];
  const hidden = hiddenMapTransitModes[contextMode];
  const stations: ExpressionSpecification | undefined = !hidden.size && contextOptions.line_ids == null && contextOptions.types == null
    ? undefined : ids.length ? ['any', ...serving] : alwaysFalseFilter();
  // 导航图层已经按乘坐区间绘制线路与经停站，底图只提供整线。
  const network: [string, ExpressionSpecification | undefined][] = [
    ['transit', lines], ['tv-line', lines], ['stations', stations],
    ['tv-station', ['!=', ['get', 'isInterchange'], true]], ['tv-station-interchange', ['==', ['get', 'isInterchange'], true]],
  ];
  for (const [id, filter] of network) if (map.getLayer(id)) map.setFilter(id, rideRoute ? alwaysFalseFilter() : filter);
  const highlight: ExpressionSpecification = rideRoute ? ['all', lineGeometry, ['!', ['has', 'lineColor']]]
    : hidden.size ? ['all', lineGeometry, ['!', ['in', ['get', 'lineKind'], ['literal', [...hidden]]]]] : lineGeometry;
  for (const id of ['inspector-selection-line', 'search-selection-line']) if (map.getLayer(id)) map.setFilter(id, highlight);
  updatePoiFilters(serving);
}
// featureId 必为非空字符串。常数比较会被 MapLibre 误判为旧式 filter。
function alwaysFalseFilter(): ExpressionSpecification {
  return ['==', ['get', 'featureId'], ''] as unknown as ExpressionSpecification;
}
function updatePoiFilters(serving: ExpressionSpecification[]): void {
  for (const {id, filter} of poiLayers(serving)) if (map.getLayer(id)) map.setFilter(id, filter);
}

function mapSymbolsEnabled(): boolean {
  return !browsing || currentManifest?.layers.label !== false;
}

function syncPoiLayerVisibility(): void {
  const overlay = showsTransportOverlay(), textOnly = showsPoiTextOnly();
  const visible = currentManifest?.layers.poi !== false && !textOnly;
  const layers: [string, boolean][] = [
    ['pois', visible], ['transit-pois', visible && !overlay],
    ['tv-poi', overlay && !textOnly && contextOptions.facilities_enabled !== false],
  ];
  for (const [id, enabled] of layers) if (map.getLayer(id))
    map.setLayoutProperty(id, 'visibility', enabled && mapSymbolsEnabled() && !searchFocus ? 'visible' : 'none');
}

function updateLabelVisibility({road, district, gameNames, icons, names, textOnly, options}: PreviewCommand): void {
  if (!currentTheme || !currentManifest || !icons || !names) return;
  const label = token('label');
  const previous = label.visibility ?? {};
  if (previous.road !== road || previous.district !== district || previous.gameNames !== gameNames) {
    label.visibility = {...previous, road, district, gameNames};
    updateBaseTextVisibility();
  }
  const poi = {icons, names, ...(textOnly === undefined ? {} : {textOnly})};
  const allowed = !replay || replay.stage === 100 || replay.allowed.has('poi');
  const wantsIcons = currentManifest.layers.label !== false && !textOnly && Object.values(icons).some(Boolean);
  if (replay) replay.userLayers.poi = wantsIcons;
  const poiVisible = allowed && wantsIcons;
  const optionsChanged = options && Object.entries(options).some(([key, value]) => contextOptions[key] !== value);
  if (poiVisible === currentManifest.layers.poi && !optionsChanged
      && JSON.stringify(poi) === JSON.stringify(token('poiVisibility'))) return;
  currentTheme.poiVisibility = poi;
  if (optionsChanged) contextOptions = {...contextOptions, ...options};
  currentManifest.layers.poi = poiVisible;
  if (allowed && (poiVisible || showsPoiTextOnly())) requestLayerSources?.('poi');
  syncPoiLayerVisibility();
  updatePoiFilters(servingLineFilters(selectedTransitRouteIds()));
  labelLayoutKey = '';
  window.clearTimeout(labelTimer);
  labelTimer = 0;
  labelDirty = true;
  map.triggerRepaint();
}

// Historical POIs have no transit anchors. Only send symbols near the camera to the tile workers.
function updateGrowthSymbols(): void {
  const active = replay;
  if (!active || active.stage < 0 || active.stage === 100) return;
  const view = map.getBounds();
  const west = view.getWest(), east = view.getEast(), south = view.getSouth(), north = view.getNorth();
  let bounds = active.bounds;
  if (!bounds || west < bounds[0] || south < bounds[1] || east > bounds[2] || north > bounds[3]
      || bounds[2] - bounds[0] > 4 * (east - west) || bounds[3] - bounds[1] > 4 * (north - south)) {
    const dx = (east - west) / 2, dy = (north - south) / 2;
    active.bounds = bounds = [west - dx, south - dy, east + dx, north + dy];
  } else if (active.symbolStage === active.stage) return;
  active.symbolStage = active.stage;
  for (const [key, field, sourceId] of [['labels', 'roadLabels', 'labels'], ['pois', 'poiSymbols', 'map-pois-displaced']] as const) {
    const symbols = active.tracks.get(key)!.symbols(active.stage, bounds);
    const prior = active[field];
    if (prior?.length === symbols.length && symbols.every((f, i) => f === prior[i])) continue;
    active[field] = symbols;
    const source = map.getSource<maplibregl.GeoJSONSource>(sourceId);
    if (key === 'pois') {
      mapPoiDisplayFeatures = symbols;
      syncPoiSource(source, symbols);
    } else source?.setData({type: 'FeatureCollection', features: symbols});
  }
  labelLayoutKey = '';
}

function updateTransitViewLayout(): void {
  const ids = selectedTransitRouteIds();
  updateTransitFilters(ids);
  updateStationAnchors(ids);
}

function updateStationAnchors(ids: number[]): void {
  if (replay && replay.stage >= 0 && replay.stage < 100) {
    updateGrowthSymbols();
    return;
  }
  const stationSource = map.getSource('transit-view-stations') as maplibregl.GeoJSONSource | undefined;
  const poiSource = map.getSource('transit-view-pois-displaced') as maplibregl.GeoJSONSource | undefined;
  const mapSource = map.getSource('map-pois-displaced') as maplibregl.GeoJSONSource | undefined;
  const inputs = [sourceData.stations, sourceData.pois, sourceData.transitViewPois, sourceData.transit,
    JSON.stringify([contextOptions.line_ids, contextOptions.types, contextOptions.stations,
      currentManifest?.layers.metro, showsTransportOverlay(), contextMode, [...hiddenMapTransitModes[contextMode]]])];
  if (inputs.every((value, index) => value === poiAnchorInputs[index])) return;
  poiAnchorInputs = inputs;
  const selected = new Set(ids);
  const visible = stationVisibility(selected);
  const groupOfLine = new Map<number, number>((sourceData.transit?.features ?? []).map((feature: any) =>
    [Number(feature.properties.lineId), Number(feature.properties.groupId ?? feature.properties.lineId)]));
  const stations = (sourceData.stations?.features ?? []).filter(visible)
    .map((feature: any) => {
      const groups = new Set<number>((feature.properties.servingLineIds ?? [])
        .filter((id: number) => selected.has(Number(id))).map((id: number) => groupOfLine.get(Number(id))));
      groups.delete(undefined as unknown as number);
      return {...feature, properties: {...feature.properties,
        isInterchange: map.hasImage('cmm-station-interchange') && groups.size >= 2}};
    })
    .sort((a: any, b: any) => Number(b.properties?.servingLineCount ?? 0) - Number(a.properties?.servingLineCount ?? 0));
  transitStationDisplayFeatures = stations;
  mapPoiDisplayFeatures = stationAnchors(sourceData.pois?.features ?? [], stations,
    contextOptions.stations !== false && currentManifest?.layers.metro !== false);
  syncPoiSource(mapSource, mapPoiDisplayFeatures);
  if (showsTransportOverlay()) {
    stationSource?.setData({type: 'FeatureCollection', features: stations});
    transitPoiDisplayFeatures = stationAnchors(sourceData.transitViewPois?.features ?? [], stations,
      contextOptions.stations !== false);
    syncPoiSource(poiSource, transitPoiDisplayFeatures);
  }
  labelLayoutKey = '';
}
// 直径包含描边；小圆圈的描边随外径缩小，不再额外撑大符号。
function baseStationMetrics(): {outer: number; radius: number; stroke: number} {
  const outer = Number(contextOptions.station_diameter ?? token('transit').stationSize) / 2;
  const stroke = Math.min(Number(token('transit').stationBorder), outer);
  return {outer, radius: outer - stroke, stroke};
}
function stationScale(outer: number, zoom: number): number {
  if (!usesDistanceSizing() || outer === 0) return 1;
  const middle = outer * previewQuality.linePercent / 100 * (browsing ? .63 : 1);
  return distanceSize(middle, zoom, Math.min(middle * .75, browsing ? 2 : 3)) / outer;
}
function stationRadius(): number {
  const {outer} = baseStationMetrics();
  return outer * stationScale(outer, map.getZoom());
}
function symbolStyle(at: (zoom: number) => number): NumericStyle {
  return zoomingSymbols && usesDistanceSizing() ? distanceExpression(at) : at(map.getZoom());
}
function stationStyle(metric: 'radius' | 'stroke' | 'iconSize'): NumericStyle {
  const base = baseStationMetrics();
  const size = metric === 'iconSize' ? base.outer / 8 : base[metric];
  return symbolStyle(zoom => size * stationScale(base.outer, zoom));
}
function updateStationSizes(): void {
  for (const id of ['stations', 'tv-station']) if (map.getLayer(id)) {
    map.setPaintProperty(id, 'circle-radius', stationStyle('radius'));
    map.setPaintProperty(id, 'circle-stroke-width', stationStyle('stroke'));
  }
  if (map.getLayer('tv-station-interchange'))
    map.setLayoutProperty('tv-station-interchange', 'icon-size', stationStyle('iconSize'));
}
function poiSize(transit: boolean, zoom: number): number {
  const base = transit ? Number(contextOptions.facility_icon_size ?? 24) : Number(token('poi').size ?? 18);
  const middle = base * previewQuality.iconPercent / 100 * (browsing ? .78 : 1);
  return usesDistanceSizing() ? distanceSize(middle, zoom, Math.min(middle * .5, 12)) : base;
}
function poiStyle(transit: boolean): NumericStyle {
  return symbolStyle(zoom => poiSize(transit, zoom) / 24);
}
function poiDimensions(transit: boolean): [number, number] {
  return [poiSize(transit, map.getZoom()), stationRadius() * 2];
}
function updatePoiSizes(): void {
  for (const id of ['pois', 'transit-pois', 'tv-poi']) if (map.getLayer(id)) {
    const transit = id === 'tv-poi';
    map.setLayoutProperty(id, 'icon-size', poiStyle(transit));
    if (!zoomingSymbols) map.setLayoutProperty(id, 'icon-offset', stationIconOffset(...poiDimensions(transit)));
  }
}
function poiScreenOffset(feature: any): [number, number] {
  return feature.properties?.stationAnchor
    ? stationFacilityOffset(...poiDimensions(showsTransportOverlay() && feature.properties.owner === 'transit')) : [0, 0];
}
function poiScreenPoint(feature: any) {
  const point = map.project(feature.geometry.coordinates as [number, number]), offset = poiScreenOffset(feature);
  return {x: point.x + offset[0], y: point.y + offset[1]};
}
function transportLineWidth(overlay = true): NumericStyle {
  const width = Number(token('transit').width ?? 3);
  const selected = overlay ? Number(contextOptions.line_width ?? width) : width;
  const entries = Object.entries(token('transit').typeWidths ?? {});
  if (!entries.length) return scaledLine(selected);
  return scaledLine(['match', ['downcase', ['to-string', ['get', 'kind']]],
    ...entries.flatMap(([kind, value]) => [kind, !overlay ? Number(value) : width ? Number(value) * selected / width : selected]),
    selected] as ExpressionSpecification);
}
function transitLabelStyle() {
  return badgeStyle(token('transit').labelStyle ?? {}, showsTransportOverlay() ? contextOptions.line_label_style : undefined);
}
function baseBadgeSize(style = transitLabelStyle()): number {
  return Math.max(1, Number(contextOptions.line_label_size ?? style.fontSizeBase));
}
function transitBadgeMetrics() {
  const style = transitLabelStyle();
  return badgeMetrics(style, previewFontSize(baseBadgeSize(style), map.getZoom()));
}

function updateTrafficPaint(creating = false): void {
  if (!trafficSource) return;
  const hideRoads = currentManifest?.layers.road === false;
  const dark = Boolean(currentTheme?.terrain?.darkOverlays);
  const fade = contextFade();
  // Only the standalone grey underlay needs segments without measurements.
  if (trafficSource.standalone !== hideRoads) {
    const {noData} = trafficSource;
    if (noData.length) map.getSource<maplibregl.GeoJSONSource>('traffic')!.updateData(hideRoads
      ? {add: noData} : {remove: noData.map(feature => feature.properties!.featureId)});
    trafficSource.standalone = hideRoads;
  }
  const styles = trafficStyles(currentTheme?.road, hideRoads, lineScaleAt);
  for (const {layer, filter, width, offset} of styles) {
    const {id, role, minzoom, maxzoom, cap, join, sortField} = layer;
    const visibility = role !== 'base' || hideRoads ? 'visible' : 'none';
    const color = trafficColor(layer, token('traffic'), dark);
    const opacity = trafficOpacity(layer, dark, fade);
    if (creating) {
      add({id, type: 'line', source: 'traffic', filter,
        ...(minzoom !== undefined ? {minzoom} : {}),
        ...(maxzoom !== undefined ? {maxzoom} : {}),
        layout: {'line-cap': cap, 'line-join': join,
          ...(sortField ? {'line-sort-key': ['get', sortField]} : {}), visibility},
        paint: {'line-color': color, 'line-width': width, 'line-offset': offset, 'line-opacity': opacity}});
    } else if (map.getLayer(id)) {
      map.setLayoutProperty(id, 'visibility', visibility);
      map.setFilter(id, byDistance(filter));
      map.setPaintProperty(id, 'line-color', color);
      map.setPaintProperty(id, 'line-width', width);
      map.setPaintProperty(id, 'line-opacity', opacity);
      if (role === 'forward' || role === 'backward') map.setPaintProperty(id, 'line-offset', offset);
    }
  }
}
function releaseTraffic(): void {
  trafficRequest?.abort(); trafficRequest = null; trafficSource = null;
  for (const {id} of trafficLayers) removeCustomLayer(id);
  if (map.getSource('traffic')) map.removeSource('traffic');
}
async function syncTraffic(): Promise<void> {
  const manifest = currentManifest, provider = sceneProvider;
  if (!manifest || !provider || manifest.layers.traffic === false || !manifest.sources.traffic) {
    releaseTraffic(); return;
  }
  const revision = manifest.sourceRevisions.traffic;
  if (trafficSource && trafficSource.revision === revision) {
    updateTrafficPaint(); return;
  }
  releaseTraffic();
  const request = new AbortController(); trafficRequest = request;
  const generation = loadGeneration;
  try {
    const data = await provider.json(new URL(manifest.sources.traffic, provider.base), undefined, request.signal);
    if (request.signal.aborted || generation !== loadGeneration || currentManifest !== manifest) return;
    prepareTrafficFeatures(data.features);
    const standalone = manifest.layers.road === false;
    const measured: GeoJSON.Feature[] = [], noData: GeoJSON.Feature[] = [];
    for (const feature of data.features) {
      const {forwardCongestion, backwardCongestion} = feature.properties;
      if (forwardCongestion >= 0 || backwardCongestion >= 0) measured.push(feature);
      else noData.push(feature);
    }
    map.addSource('traffic', {type: 'geojson', data: standalone ? data : {...data, features: measured},
      maxzoom: 18, buffer: 32,
      tolerance: .375, promoteId: 'featureId'});
    trafficSource = {revision, noData, standalone};
    updateTrafficPaint(true); applyRenderStack(); applyContextStyling();
  } catch (error) {
    if (!request.signal.aborted) reportError(error, {sceneId: manifest.sceneId, revision: manifest.revision, stage: 'traffic'}, false);
  } finally {
    if (trafficRequest === request) trafficRequest = null;
  }
}
interface RailStroke {
  id: string; kind: string; part: string; color: string; opacity: number;
  width: number; station: boolean | null; pattern: number[] | null; roadLevel?: string;
}
function railStrokes(): RailStroke[] { return token('railway').strokes ?? []; }

function syncRailways(): void {
  const strokes = railStrokes();
  const ids = strokes.map(s => s.id);
  const orderChanged = ids.join() !== railwayLayers.join();
  for (const id of railwayLayers) if (!ids.includes(id)) removeCustomLayer(id);
  railwayLayers.splice(0, railwayLayers.length, ...ids);
  for (const s of strokes) {
    const filter: ExpressionSpecification = ['all', ['==', ['get', 'railType'], s.kind],
      ['==', ['get', 'geometryRole'], s.part === 'casing' || s.roadLevel ? 'road-tram' : 'track']];
    if (s.roadLevel) filter.push(['==', ['get', 'roadLevel'], s.roadLevel]);
    if (s.station !== null) filter.push(['==', ['get', 'station'], s.station]);
    if (map.getLayer(s.id)) {
      map.setFilter(s.id, filter);
      map.setPaintProperty(s.id, 'line-width', scaledLine(s.width));
      map.setPaintProperty(s.id, 'line-dasharray', s.pattern ?? undefined);
    } else {
      add({id: s.id, type: 'line', source: 'railway', filter,
        layout: {'line-cap': 'butt', 'line-join': 'round',
          visibility: currentManifest?.layers.railway === false ? 'none' : 'visible'},
        paint: {'line-color': s.color, 'line-opacity': s.opacity * contextFade(),
          'line-width': scaledLine(s.width), ...(s.pattern ? {'line-dasharray': s.pattern} : {})}});
      if (s.part === 'base' || s.part === 'station') selectableObjects[s.id] = {
        objectType: 'railway', styleLayer: 'railway', priority: s.station ? 82 : 80};
    }
  }
  if (orderChanged) applyRenderStack();
}
function addDomains(): void {
  const land = token('terrain'), water = token('water'), building = token('building');
  const district = token('district'), zone = token('zone');
  const transit = token('transit');
  const ids = selectedTransitRouteIds();
  updateStationAnchors(ids);
  if (!map.getSource('transit-view-stations')) map.addSource('transit-view-stations', {
    type: 'geojson', data: {type: 'FeatureCollection', features: showsTransportOverlay() ? transitStationDisplayFeatures : []},
    maxzoom: 24, buffer: 256, tolerance: 0, promoteId: 'featureId',
  });
  if (!map.getSource('transit-view-pois-displaced')) map.addSource('transit-view-pois-displaced', {
    type: 'geojson', data: {type: 'FeatureCollection', features: transitPoiDisplayFeatures},
    maxzoom: 24, buffer: 256, tolerance: 0, promoteId: 'featureId',
  });
  if (!map.getSource('map-pois-displaced')) map.addSource('map-pois-displaced', {
    type: 'geojson', data: {type: 'FeatureCollection', features: mapPoiDisplayFeatures},
    maxzoom: 24, buffer: 256, tolerance: 0, promoteId: 'featureId',
  });
  if (map.getSource('satellite-image')) add({id: 'satellite', type: 'raster', source: 'satellite-image', paint: {'raster-fade-duration': 0}});
  if (map.getSource('terrain-image')) add({ id: 'terrain', type: 'raster', source: 'terrain-image',
    paint: { 'raster-opacity': land.opacity ?? 1, 'raster-fade-duration': 0 } });
  add({ id: 'forest', type: 'circle', source: 'forest', paint: {
    'circle-color': land.forest ?? '#B8DCA0', 'circle-radius': ['interpolate', ['linear'], ['zoom'], 8, 1, 15, 7],
    'circle-opacity': .58 } });
  if (map.getSource('built-area')) add({ id: 'built-area', type: 'fill', source: 'built-area', paint: {
    'fill-color': token('built_area').fill ?? '#F1F0EB', 'fill-opacity': token('built_area').opacity ?? 1 } });
  add({ id: 'poi-area', type: 'fill', source: 'functional-areas', paint: {
    'fill-color': areaColor(), 'fill-outline-color': 'rgba(0,0,0,0)' } });
  add({ id: 'water-fill', type: 'fill', source: 'water', filter: ['==', ['get', 'geometryRole'], 'water'],
    paint: { 'fill-color': water.fill ?? '#80D4FE',
      'fill-opacity': painterOrderedOpacity(1) } });
  add({ id: 'water-shore', type: 'line', source: 'water', filter: ['==', ['get', 'geometryRole'], 'water'],
    layout: { 'line-cap': 'round', 'line-join': 'round' },
    paint: { 'line-color': water.border ?? '#60C0E8', 'line-width': water.width ?? 1 } });
  if (usesAreaSurfaces(currentManifest)) {
    for (const kind of areaKinds) {
      const surface = new AreaSurfaceLayer(`${kind}-surface`, sourceData[areaSources[kind]].features,
        () => artworkView.observationScale);
      areaSurfaces[kind] = surface;
      add(surface);
    }
  } else {
    add({ id: 'district-fill', type: 'fill', source: 'districts', paint: {
      'fill-color': districtFillColor(), 'fill-opacity': district.opacity ?? .3 } });
    add({ id: 'district-border', type: 'line', source: 'districts', paint: {
      'line-color': district.border ?? '#A6A6AD', 'line-width': district.width ?? 1 } });
    add({ id: 'zone-fill', type: 'fill', source: 'zones', paint: {
      'fill-color': zone.fill ?? '#C8C8C8', 'fill-opacity': zone.opacity ?? .35 } });
    add({ id: 'zone-border', type: 'line', source: 'zones', paint: {
      'line-color': zone.border ?? '#A89880', 'line-width': zone.width ?? 1 } });
  }
  addBuildings();
  const landscape = 'natural-landscape';
  const polygon = ['==', ['geometry-type'], 'Polygon'] as const;
  add({id: 'natural-landscape-fill', type: 'fill', source: landscape, filter: [...polygon],
    paint: {'fill-color': buildingColor(), 'fill-outline-color': 'rgba(0,0,0,0)'}});
  add({id: 'natural-landscape-outline', type: 'line', source: landscape, filter: [...polygon],
    paint: {'line-color': building.border ?? '#B9B2A5', 'line-width': building.width ?? 1}});
  addRoads();
  add({ id: 'transit', type: 'line', source: 'transit', layout: { 'line-cap': 'round', 'line-join': 'round' },
    paint: { 'line-color': ['get', 'color'], 'line-width': transit.width ?? 3 } });
  add({ id: 'stations', type: 'circle', source: 'stations', paint: {
    'circle-radius': stationStyle('radius'), 'circle-color': transit.stationFill ?? '#fff',
    'circle-stroke-color': transit.stationOutline ?? '#39424C', 'circle-stroke-width': stationStyle('stroke') } });
  add({ id: 'tv-line', type: 'line', source: 'transit', filter: alwaysFalseFilter(),
    layout: { 'visibility': 'none', 'line-cap': 'round', 'line-join': 'round' },
    paint: { 'line-color': ['get', 'color'], 'line-width': transit.width ?? 3 } });
  add({ id: 'tv-station', type: 'circle', source: 'transit-view-stations',
    layout: { 'visibility': 'none' }, paint: {
      'circle-radius': stationStyle('radius'), 'circle-color': transit.stationFill ?? '#fff',
      'circle-stroke-color': transit.stationOutline ?? '#39424C', 'circle-stroke-width': stationStyle('stroke') } });
  add({ id: 'tv-station-interchange', type: 'symbol', source: 'transit-view-stations',
    layout: {
      'visibility': 'none', 'icon-image': 'cmm-station-interchange',
      'icon-size': stationStyle('iconSize'),
      'icon-allow-overlap': true, 'icon-ignore-placement': true, 'icon-padding': 0,
      'icon-pitch-alignment': 'viewport', 'icon-rotation-alignment': 'viewport' } });
  for (const {id, source, filter} of poiLayers(servingLineFilters(ids))) {
    const overlay = id === 'tv-poi', transit = id !== 'pois';
    add({id, source, type: 'symbol', filter, layout: {
      visibility: overlay ? 'none' : 'visible', 'icon-image': ['coalesce', ['get', 'iconImage'], ['get', 'iconKey']], 'icon-size': poiStyle(overlay),
      'symbol-sort-key': ['*', -1, ['get', overlay ? 'transitPriority' : 'priority']], 'symbol-z-order': 'source',
      'icon-allow-overlap': transit, 'icon-ignore-placement': transit, 'icon-padding': transit ? 0 : 4,
      'icon-offset': stationIconOffset(...poiDimensions(overlay)),
      'icon-rotation-alignment': 'viewport', 'icon-pitch-alignment': 'viewport'}});
  }
  addBaseTextLayers();
  for (const source of ['building-highlight', 'inspector-selection', 'search-selection']) {
    add({ id: `${source}-fill`, type: 'fill', source,
      filter: ['==', ['geometry-type'], 'Polygon'], paint: {
        'fill-color': '#2772E2', 'fill-opacity': .16,
        'fill-outline-color': '#1E65CB' } });
    if (source === 'search-selection') {
      add({id: 'search-selection-border', type: 'line', source,
        filter: ['==', ['geometry-type'], 'Polygon'],
        paint: {'line-color': '#175dc4', 'line-width': 2.5}});
      for (const [id, casing] of searchRoadLayers)
        add({id, source, filter: ['has', 'surfaceWidth'], ...routeRoadLine(routeStyle, casing)});
    }
    add({ id: `${source}-line`, type: 'line', source,
      filter: lineGeometry, layout: {
        'line-cap': 'round', 'line-join': 'round' }, paint: {
        'line-color': source === 'search-selection' ? ['coalesce', ['get', 'lineColor'], '#2772E2'] : '#2772E2',
        'line-width': 6, 'line-opacity': source === 'search-selection' ? ['case', ['has', 'lineColor'], 1, .86] : .86 } });
    add({ id: `${source}-point`, type: 'circle', source,
      filter: ['==', ['geometry-type'], 'Point'], paint: {
        'circle-radius': 11, 'circle-color': '#2772E2', 'circle-opacity': .18,
        'circle-stroke-color': '#1E65CB', 'circle-stroke-width': 3 } });
  }
}

function forestPaint() {
  const color = token('terrain').forest ?? '#B8DCA0';
  return {color, opacity: color.length === 9 ? parseInt(color.slice(7), 16) / 255 : 1};
}

// Compare geometry and layer options separately from paints that can be applied in place.
function basePaintOptions(theme: FullTheme) {
  const {background, opacity, levels, ...road} = theme.road;
  return {
    road: {...road, levels: Object.fromEntries(Object.entries(levels).map(([id, {fill, border, ...rest}]) => [id, rest]))},
    waterWidth: theme.water?.width,
    railway: (theme.railway?.strokes ?? []).map(({color, opacity, ...stroke}: RailStroke) => stroke),
    districtWidth: theme.district?.width, zoneWidth: theme.zone?.width,
    trafficWidth: theme.traffic?.widthScale, trafficMinLane: theme.traffic?.minLanePx,
  };
}

function updateAreaSurfacePaint(kind: 'district' | 'zone') {
  const paint = token(kind);
  areaSurfaces[kind]?.updatePaint({colors: paint.fillColors ?? [paint.fill ?? (kind === 'district' ? '#D9E8CC' : '#C8C8C8')],
    border: paint.border ?? (kind === 'district' ? '#A6A6AD' : '#A89880'), width: Number(paint.width ?? 1),
    opacity: Number(paint.opacity ?? (kind === 'district' ? .3 : .35)),
    fade: contextMode === 'transit' && contextOptions.base_district === false ? 0 : contextFade()});
}

function addBuildings(): void {
  const building = token('building');
  const visible = currentManifest?.layers.building !== false;
  const opacity = buildingsVisible ? contextFade() : 0;
  add({id: 'buildings', type: 'fill', source: 'buildings',
    minzoom: cityTiles ? cityTiles.buildingZoom - 1 : artworkBrowseTheme ? 0 : BUILDING_FILL_ZOOM[0],
    layout: {visibility: visible ? 'visible' : 'none'},
    paint: {'fill-color': buildingColor(), 'fill-antialias': true, 'fill-outline-color': transparentOutline,
      ...(cityTiles && {'fill-opacity': opacity, 'fill-opacity-transition': BUILDING_TRANSITION})}});
  add({id: 'buildings-outline', type: 'line', source: 'buildings',
    minzoom: cityTiles ? cityTiles.buildingZoom - 1 : artworkBrowseTheme ? 0 : BUILDING_OUTLINE_ZOOM[0],
    layout: {'line-join': 'round', visibility: !visible || fastBuildingOutline() ? 'none' : 'visible'},
    paint: {'line-color': building.border ?? '#B9B2A5', 'line-width': building.width ?? 1,
      ...(cityTiles && {'line-opacity': opacity, 'line-opacity-transition': BUILDING_TRANSITION})}});
}

function updateBuildingOpacity(): void {
  const fade = contextFade();
  if (cityTiles) {
    const opacity = buildingsVisible ? fade : 0;
    setGeometryOpacity('buildings', 'fill-opacity', opacity);
    setGeometryOpacity('buildings-outline', 'line-opacity', opacity);
    preview3d.setTileOpacity(buildingsVisible ? 1 : 0);
  } else {
    setGeometryOpacity('buildings', 'fill-opacity', fade, artworkBrowseTheme ? undefined : BUILDING_FILL_ZOOM);
    setGeometryOpacity('buildings-outline', 'line-opacity', fade, artworkBrowseTheme ? undefined : BUILDING_OUTLINE_ZOOM);
  }
}

function setGeometryOpacity(id: string, prop: 'fill-opacity' | 'line-opacity', opacity: number,
                            zoomRange?: readonly [number, number]): void {
  if (!map.getLayer(id)) return;
  // Late replay tiles still evaluate this expression after detachGrowth clears feature state.
  const previous = map.getPaintProperty(id, prop);
  const endpoint = Array.isArray(previous) && previous[0] === 'interpolate' ? previous.at(-1) : previous;
  const shown: number | ExpressionSpecification = replay || Array.isArray(endpoint)
    ? ['case', ['boolean', ['feature-state', 'growthHidden'], false], 0, opacity] : opacity;
  map.setPaintProperty(id, prop, zoomRange ? fadeByZoom(zoomRange, 0, shown) : shown);
}

function areaColor(): ExpressionSpecification {
  const building = token('building');
  const colors = Object.entries(building.categoryColors ?? {});
  const icon = ['coalesce', ['get', 'poiColor'], building.fill];
  const color = colors.length ? ['match', ['get', 'colorCategory'], ...colors.flat(), icon] : icon;
  return ['interpolate', ['linear'], ['literal', building.areaLighten], 0, ['to-color', color],
    1, building.poiTintBase] as ExpressionSpecification;
}

function setBuildingOutlineVisibility(visible: boolean): void {
  if (map.getLayer('buildings-outline'))
    map.setLayoutProperty('buildings-outline', 'visibility', visible && !fastBuildingOutline() ? 'visible' : 'none');
}

function applyBaseColors(previous?: FullTheme): void {
  const changed = (key: string) => !previous || JSON.stringify(previous[key]) !== JSON.stringify(currentTheme![key]);
  const set = (id: string, prop: PaintProperty, value: any) => {
    if (map.getLayer(id) && value !== undefined) map.setPaintProperty(id, prop, value);
  };
  if (!previous || previous.road.background !== currentTheme!.road.background)
    set('background', 'background-color', currentTheme!.road.background);
  if (!previous || previous.road.opacity !== currentTheme!.road.opacity ||
      JSON.stringify(previous.road.levels) !== JSON.stringify(currentTheme!.road.levels)) {
    for (const layer of roadLayers) {
      setGeometryOpacity(layer.id, `${layer.type}-opacity`, roadOpacity());
      set(layer.id, `${layer.type}-color`, roadColor(currentTheme!.road, layer));
    }
  }
  if (changed('building') || cityTiles) {
    const fill = buildingColor();
    set('buildings', 'fill-color', fill); set('poi-area', 'fill-color', areaColor());
    const building = token('building');
    const border = building.border ?? '#B9B2A5';
    set('buildings', 'fill-outline-color', fastBuildingOutline() && (building.width ?? 1) > 0
      ? fadeByZoom(BUILDING_OUTLINE_ZOOM, transparentOutline, border) : transparentOutline);
    set('buildings-outline', 'line-color', border);
    set('buildings-outline', 'line-width', building.width ?? 1);
  }
  if (changed('water')) {
    set('water-fill', 'fill-color', token('water').fill); set('water-shore', 'line-color', token('water').border);
  }
  if (changed('railway')) {
    for (const s of railStrokes()) {
      set(s.id, 'line-color', s.color);
      setGeometryOpacity(s.id, 'line-opacity', s.opacity * contextFade());
    }
  }
  if ((changed('traffic') || changed('terrain')) && map.getSource('traffic')) {
    const dark = Boolean(currentTheme?.terrain?.darkOverlays);
    const fade = contextFade();
    for (const layer of trafficLayers) {
      set(layer.id, 'line-color', trafficColor(layer, token('traffic'), dark));
      set(layer.id, 'line-opacity', trafficOpacity(layer, dark, fade));
    }
  }
  if (changed('terrain')) {
    set('forest', 'circle-color', token('terrain').forest);
    forestSurfaceLayer?.updatePaint(forestPaint());
    set('terrain', 'raster-opacity', Number(token('terrain').opacity ?? 1) * contextFade());
  }
  if (changed('built_area')) {
    const paint = token('built_area');
    set('built-area', 'fill-color', paint.fill);
    set('built-area', 'fill-opacity', Number(paint.opacity ?? 1) * contextFade());
    builtSurfaceLayer?.updatePaint({color: paint.fill ?? '#F1F0EB', opacity: Number(paint.opacity ?? 1),
      bufferMeters: paint.includeParks ? 0 : Number(paint.bufferMeters ?? 60), edgeMeters: Number(paint.edgeMeters ?? 0)});
  }
  for (const kind of areaKinds) if (changed(kind)) {
    const paint = token(kind);
    set(kind+'-fill', 'fill-color', kind === 'district' ? districtFillColor() : paint.fill);
    set(kind+'-border', 'line-color', paint.border);
    const fade = contextMode === 'transit' && contextOptions.base_district === false ? 0 : contextFade();
    set(kind+'-fill', 'fill-opacity', Number(paint.opacity ?? (kind === 'district' ? .3 : .35)) * fade);
    updateAreaSurfacePaint(kind);
  }
}

function applyArtworkTheme(theme: FullTheme, entering = false): boolean {
  const previous = currentTheme;
  if (!entering && previous && JSON.stringify(basePaintOptions(previous)) === JSON.stringify(basePaintOptions(theme))) {
    currentTheme = theme;
    applyBaseColors(previous);
    return false;
  }
  artworkView.restorePaint();
  applyTheme(theme);
  return true;
}

function applyTheme(theme: FullTheme, {deferContext = false} = {}): void {
  currentTheme = theme; applyBaseColors();
  if (showsPoiTextOnly()) requestLayerSources?.('poi');
  const set = (id: string, prop: PaintProperty, value: any) => { if (map.getLayer(id) && value !== undefined) map.setPaintProperty(id, prop, value); };
  const filter = (id: string, value: any) => { if (map.getLayer(id)) map.setFilter(id, value); };
  for (const layer of roadLayers) {
    filter(layer.id, byDistance(roadFilter(theme.road, layer, bridgeIds)));
    if (layer.type === 'line') set(layer.id, 'line-width', roadLineWidth(theme.road, layer));
  }
  set('water-shore', 'line-width', token('water').width);
  syncRailways();
  set('district-border', 'line-width', Number(token('district').width ?? 1));
  set('zone-border', 'line-width', Number(token('zone').width ?? 1));
  updateTrafficPaint();
  set('transit', 'line-width', transportLineWidth(false));
  for (const id of ['stations', 'tv-station']) {
    set(id, 'circle-color', token('transit').stationFill ?? '#fff');
    set(id, 'circle-stroke-color', token('transit').stationOutline ?? '#39424C');
  }
  set('tv-line', 'line-width', transportLineWidth());
  set('built-area', 'fill-opacity', token('built_area').opacity ?? 1);
  labelLayoutKey = '';
  const wm = token('watermark'); watermark.textContent = String(wm.text ?? 'CSLModernMap');
  watermark.style.opacity = String(wm.opacity ?? .4);
  const dark = token('terrain').darkOverlays;
  watermark.style.color = dark ? wm.color : '';
  watermark.style.webkitTextStrokeColor = dark ? theme.road.background : '';
  watermark.classList.toggle('preview-watermark-left', wm.position === 'bl');
  updateMarkers(true);
  if (!deferContext) applyContextStyling();
  navigation.refreshStyle();
  scheduleLabels();
}
const satelliteBaseLayers = ['terrain', 'water', 'building', 'built_area', 'forest', 'poi_area',
  'road', 'railway', 'traffic'];
let satellitePreviousLayers: Record<string, boolean> | null = null;

async function changeExportLayers(change: () => Promise<void>): Promise<void> {
  if (changingExportLayers) return;
  changingExportLayers = true;
  updateQuickLayers();
  try { await change(); }
  catch (error) { reportError(error, undefined, false); }
  finally { changingExportLayers = false; updateQuickLayers(); }
}

function presetLayers(preset: LayerPreset, manifest = currentManifest): Record<string, boolean> {
  if (!manifest) return {};
  const transit = contextMode === 'transit' ? 'transit' : 'metro';
  const defaults: Record<string, boolean> = {
    terrain: true, built_area: true, forest: true, water: true, building: true,
    natural_landscape: true, road: true, railway: true, poi: true, label: true, district_text: true,
    satellite: false, district: false, zone: false, poi_area: preset === 'standard',
    traffic: preset === 'traffic', metro: false, transit: false, [transit]: preset === 'transit',
  };
  return Object.fromEntries(Object.entries(defaults).filter(([key]) => key in manifest.layers ||
    key === 'metro' && 'transit' in manifest.layers ||
    key === 'district_text' && !!manifest.sources.labels ||
    key === 'natural_landscape' && !!manifest.sources.naturalLandscape));
}

async function applyLayerPreset(preset: LayerPreset): Promise<void> {
  if (!currentManifest) return;
  const layers = presetLayers(preset);
  const current = currentManifest.layers;
  if ('satellite' in layers && current.satellite !== layers.satellite) {
    await setLayerVisibility('satellite', layers.satellite);
    if (current.satellite !== layers.satellite) return;
  }
  for (const [layer, visible] of Object.entries(layers))
    if (layer !== 'satellite' && current[layer] !== visible) await setLayerVisibility(layer, visible);
  lastPreset = preset;
  if (preset === 'transit') {
    hiddenMapTransitModes[contextMode].clear();
    updateTransitViewLayout();
    transitBadgeLayoutKey = ''; labelLayoutKey = ''; scheduleLabels();
  }
}

async function setLayerVisibility(layer: string, visible: boolean,
  {userChange = true, deferContext = false} = {}): Promise<void> {
  if (replay) {
    if (userChange) replay.userLayers[layer] = visible;
    if (replay.stage < 100 && !replay.allowed.has(layer)) visible = false;
  }
  if (layer === 'satellite' && visible && currentManifest?.satelliteSize) {
    const gl = map.getCanvas().getContext('webgl2');
    if (gl) {
      const limit = gl.getParameter(gl.MAX_TEXTURE_SIZE) as number;
      const size = Math.max(...currentManifest.satelliteSize);
      if (size > limit) {
        currentManifest.layers.satellite = false;
        reportError(new Error(i18n.t('satellite_texture_limit', {size, limit})), undefined, false);
        return;
      }
    }
  }
  if (EMBEDDED && layer === 'satellite' && currentManifest && visible !== currentManifest.layers.satellite) {
    if (visible) {
      satellitePreviousLayers = {...currentManifest.layers};
      for (const name of satelliteBaseLayers) await setLayerVisibility(name, false);
    } else if (satellitePreviousLayers) {
      const previous = satellitePreviousLayers; satellitePreviousLayers = null;
      for (const [name, enabled] of Object.entries(previous)) if (name !== 'satellite') await setLayerVisibility(name, enabled);
    }
  }
  for (const id of groups[layer] ?? []) if (map.getLayer(id)) {
    if (id === 'buildings-outline') continue;
    if (id === 'traffic-base' && currentManifest?.layers.road !== false) continue;
    map.setLayoutProperty(id, 'visibility', visible ? 'visible' : 'none');
  }
  if (layer === 'district' || layer === 'zone') {
    const surface = areaSurfaces[layer];
    if (surface) { surface.visible = visible; map.triggerRepaint(); }
  }
  for (const item of markers.values()) if (item.group === layer) item.marker.getElement().style.display = visible ? '' : 'none';
  if (layer === 'watermark') watermark.style.display = visible ? '' : 'none';
  if (currentManifest) currentManifest.layers[layer] = visible;
  if (layer === 'building') setBuildingOutlineVisibility(visible);
  if (layer === 'traffic' || layer === 'road') syncBridgeStyle();
  if (visible) requestLayerSources?.(layer);
  if (layer === 'traffic') {
    for (const checkbox of document.querySelectorAll<HTMLInputElement>('input[data-layer="traffic"]')) checkbox.checked = visible;
    await syncTraffic();
  }
  if (layer === 'road') updateTrafficPaint();
  if (!deferContext && (layer === 'poi' || layer === 'metro' || (browsing && layer === 'transit'))) applyContextStyling();
  if (layer === 'label' || layer === 'district_text') {
    updateBaseTextLayers();
    if (browsing) syncPoiLayerVisibility();
  }
  if (layer === 'building') preview3d.refresh();
  artworkView.keepOverlayLayersHidden();
  labelLayoutKey = '';
  scheduleLabels();
  if (presentedRevision === currentRevision) updateQuickLayers();
}
function applyContextStyling(): void {
  syncBridgeStyle();
  updateBaseTextLayers();
  const active = contextMode === 'transit';
  const overlay = showsTransportOverlay();
  const fade = contextFade();
  for (const kind of areaKinds) updateAreaSurfacePaint(kind);
  if (!map.getLayer('transit')) return;
  builtSurfaceLayer?.setFade(fade);
  forestSurfaceLayer?.setFade(fade);
  const set = (id: string, prop: PaintProperty, value: any) => {
    if (map.getLayer(id)) map.setPaintProperty(id, prop, value);
  };
  set('terrain', 'raster-opacity', Number(token('terrain').opacity ?? 1) * fade);
  set(SHADE, 'raster-opacity', Number(token('terrain').opacity ?? 1) * fade);
  set('forest', 'circle-opacity', .58 * fade);
  set('built-area', 'fill-opacity', Number(token('built_area').opacity ?? 1) * fade);
  set('poi-area', 'fill-opacity', fade);
  const waterFade = active && contextOptions.base_water === false ? 0 : fade;
  const districtFade = active && contextOptions.base_district === false ? 0 : fade;
  set('water-fill', 'fill-opacity', painterOrderedOpacity(waterFade));
  set('water-shore', 'line-opacity', waterFade);
  for (const kind of areaKinds) {
    set(kind+'-fill', 'fill-opacity', Number(token(kind).opacity ?? (kind === 'district' ? .3 : .35)) * districtFade);
    set(kind+'-border', 'line-opacity', districtFade);
  }
  updateBuildingOpacity();
  for (const stroke of railStrokes()) setGeometryOpacity(stroke.id, 'line-opacity', stroke.opacity * fade);
  const darkTraffic = Boolean(currentTheme?.terrain?.darkOverlays);
  for (const layer of trafficLayers) set(layer.id, 'line-opacity', trafficOpacity(layer, darkTraffic, fade));
  for (const layer of roadLayers) setGeometryOpacity(layer.id, `${layer.type}-opacity`, roadOpacity());
  const ordinaryPoiMode = String(contextOptions.ordinary_pois ?? 'hidden');
  set('pois', 'icon-opacity', active ? ordinaryPoiMode === 'visible' ? 1 : ordinaryPoiMode === 'dim' ? fade : 0 : 1);
  set('transit-pois', 'icon-opacity', overlay ? 0 : 1);
  set('transit', 'line-opacity', overlay ? 0 : 1);
  // AFObject/CSLModernMap f9529fe.
  const networkColor = lineInspectionFocus ? '#e1e3e5' : ['get', 'color'];
  set('transit', 'line-color', networkColor);
  set('stations', 'circle-opacity', overlay ? 0 : 1);
  set('tv-line', 'line-opacity', overlay ? 1 : 0);
  set('tv-line', 'line-width', transportLineWidth());
  set('tv-line', 'line-color', networkColor);
  set('inspector-selection-line', 'line-opacity', lineInspectionFocus
    ? ['case', ['has', 'lineColor'], 0, .86] : .86);
  set('tv-station', 'circle-opacity', overlay ? 1 : 0);
  updateStationSizes();
  const poi = token('poi');
  for (const id of ['pois', 'transit-pois', 'tv-poi']) if (map.getLayer(id)) {
    const allowOverlap = (id === 'tv-poi' ? poi.transitOverlapAvoidance : poi.overlapAvoidance) === false;
    map.setLayoutProperty(id, 'icon-allow-overlap', allowOverlap);
    map.setLayoutProperty(id, 'icon-ignore-placement', allowOverlap);
  }
  updateTransitViewLayout();
  updatePoiSizes();
  syncPoiLayerVisibility();
  if (overlay) {
    map.setLayoutProperty('transit', 'visibility', 'none');
    map.setLayoutProperty('stations', 'visibility', 'none');
    map.setLayoutProperty('tv-line', 'visibility',
      contextOptions.layers?.lines !== false ? 'visible' : 'none');
    map.setLayoutProperty('tv-station', 'visibility',
      contextOptions.stations === false ? 'none' : 'visible');
    map.setLayoutProperty('tv-station-interchange', 'visibility',
      contextOptions.stations === false ? 'none' : 'visible');
  } else if (currentManifest) {
    const visible = !active && currentManifest.layers.metro !== false;
    map.setLayoutProperty('transit', 'visibility', visible ? 'visible' : 'none');
    map.setLayoutProperty('stations', 'visibility', visible && contextOptions.stations !== false ? 'visible' : 'none');
    map.setLayoutProperty('tv-line', 'visibility', 'none');
    map.setLayoutProperty('tv-station', 'visibility', 'none');
    map.setLayoutProperty('tv-station-interchange', 'visibility', 'none');
  }
  labelLayoutKey = '';
  scheduleLabels();
}
function setContextMode(mode: string, options: Record<string, any> = {}): void {
  const nextMode = mode === 'transit' ? 'transit' : 'map';
  if (replay && nextMode !== 'map') detachGrowth();
  if (nextMode !== contextMode) {
    navigation.simulation.stop();
    objectCard?.remove();
  }
  contextMode = nextMode;
  contextOptions = {...options};
  applyContextStyling();
  updateQuickLayers();
}
const selectableObjects: Record<string, { objectType: string; styleLayer: string; priority: number }> = {
  [BUILDINGS_3D]: {objectType: 'building', styleLayer: 'building', priority: 98},
  'tv-poi': {objectType: 'poi', styleLayer: 'poi', priority: 108},
  'tv-station': {objectType: 'transit_station', styleLayer: 'metro', priority: 97},
  'tv-station-interchange': {objectType: 'transit_station', styleLayer: 'metro', priority: 97},
  'tv-line': {objectType: 'transit_line', styleLayer: 'metro', priority: 92},
  'transit-pois': {objectType: 'poi', styleLayer: 'poi', priority: 105},
  pois: {objectType: 'poi', styleLayer: 'poi', priority: 100},
  stations: {objectType: 'transit_station', styleLayer: 'metro', priority: 95},
  transit: {objectType: 'transit_line', styleLayer: 'metro', priority: 90},
  'road-surface-fill': {objectType: 'road', styleLayer: 'road', priority: 75},
  'road-transition-fill': {objectType: 'road', styleLayer: 'road', priority: 75},
  'road-fill': {objectType: 'road', styleLayer: 'road', priority: 74},
  buildings: {objectType: 'building', styleLayer: 'building', priority: 60},
  'zone-fill': {objectType: 'zone', styleLayer: 'zone', priority: 50},
  'district-fill': {objectType: 'district', styleLayer: 'district', priority: 40},
  'water-fill': {objectType: 'water', styleLayer: 'water', priority: 30},
};
function bridgeAt(point: {x: number; y: number}) {
  const id = terrain.bridges?.pick(point.x, point.y);
  if (id === undefined) return;
  const feature = roadFeatures.get(String(id));
  if (!feature) return;
  const layer = roadLayers.find(item => item.paint === 'fill' && item.role === feature.properties.geometryRole
    && item.rank === (feature.properties.rank ?? 0));
  if (layer) return {...feature, source: 'roads', layer: {id: layer.id}};
}
function featureById(features: GeoJSON.Feature[] | undefined, id: string) {
  return features?.find(feature => String(feature.properties?.featureId ?? feature.id) === id);
}
function canPickFootprint(feature: maplibregl.MapGeoJSONFeature): boolean {
  return buildingsVisible || feature.source !== CITY_SOURCE || feature.sourceLayer !== vectorLayer('buildings');
}
function navigationPlaceAt(point: {x: number; y: number}): Endpoint['place'] {
  const layers = ['pois', 'transit-pois', 'tv-poi', 'stations', 'tv-station', 'tv-station-interchange', ROUTE_STOP_LAYER,
    BUILDINGS_3D, 'buildings', ...roadLayers.map(layer => layer.id)];
  const features = queryRenderedFeatures(map, layers, [point.x, point.y])?.filter(canPickFootprint);
  if (!features) return undefined;
  for (const station of features) {
    const stopIds = stationStopIds(station.properties);
    if (stopIds.length) return {name: String(station.properties.name || i18n.t('navigation_station')),
      geometry: station.geometry, target: {stopIds}};
  }
  const stationBuilding = features.find(f => f.properties.stationBuilding === true);
  if (stationBuilding) return {name: String(stationBuilding.properties.name || i18n.t('navigation_station')),
    geometry: stationBuilding.geometry, target: {buildingId: String(stationBuilding.properties.sourceId)}};
  const feature = features.find(f => f.properties?.buildingId != null && Number(f.properties.buildingId) > 0)
    ?? features.find(f => f.layer.id === 'buildings');
  if (!feature) {
    const road = bridgeAt(point) ?? features.find(f => f.properties?.roadId != null);
    if (!road) return undefined;
    // Navigation keeps the full fragment even when the endpoint's tile leaves the viewport.
    const id = road.properties.growthId ?? road.properties.featureId ?? road.id;
    const fragment = featureById(sourceData.roads?.features, String(id));
    const properties = fragment?.properties ?? road.properties;
    const roadIds = featureIds(properties.roadIds);
    return {name: String(properties.name || ''), geometry: (fragment ?? road).geometry,
      target: roadIds.length ? {roadIds} : {roadId: String(road.properties.roadId)}};
  }
  const building = sourceData.buildings?.features?.find((f: any) =>
    String(f.properties?.buildingId) === String(feature.properties?.buildingId));
  const selected = building ?? feature;
  return {name: String(selected.properties?.placeName || selected.properties?.name || feature.properties?.name || i18n.t('navigation_building')), geometry: selected.geometry,
    target: {buildingId: selected.properties?.buildingId?.toString()}};
}

function selectableLayerIds(): string[] {
  return Object.keys(selectableObjects).filter(id => map.getLayer(id)
    && (id !== 'water-fill' || contextMode !== 'transit' || contextOptions.base_water !== false));
}
type InspectableFeature = GeoJSON.Feature & {source: string; sourceLayer?: string; layer: {id: string}};
function featureAt(point: {x: number; y: number}): InspectableFeature | null | undefined {
  const layers = selectableLayerIds();
  const radius = 5;
  const left = point.x-radius, right = point.x+radius, top = point.y-radius, bottom = point.y+radius;
  const features = queryRenderedFeatures(map, layers, [[left, top], [right, bottom]]);
  if (features === null) return undefined;
  const unique = new Map<string, maplibregl.MapGeoJSONFeature>();
  for (const feature of features) {
    if (!canPickFootprint(feature)) continue;
    const props = feature.properties;
    if (replay && props.growthId !== undefined) {
      if (replay.stage < props.growthFirst || replay.stage >= props.growthEnd) continue;
      props.featureId = props.growthId;
    }
    const featureId = String(feature.properties?.featureId ?? feature.id ?? '');
    const key = `${feature.layer.id}:${featureId}`;
    if (!unique.has(key)) unique.set(key, feature);
  }
  const picked = [...unique.values()].sort((a, b) =>
    (selectableObjects[b.layer.id]?.priority ?? 0)
    - (selectableObjects[a.layer.id]?.priority ?? 0)
    || Number(b.properties?.rank ?? 0)-Number(a.properties?.rank ?? 0))[0] ?? null;
  if (!picked || selectableObjects[picked.layer.id].priority <= 75) {
    const bridge = bridgeAt(point);
    if (bridge) return bridge;
  }
  if ((picked && picked.layer.id !== 'water-fill') || !areaKinds.some(kind => areaSurfaces[kind]?.visible)) return picked;
  const ring = [[left, top], [right, top], [right, bottom], [left, bottom], [left, top]]
    .map(([x, y]) => map.unproject([x, y]).toArray());
  for (const kind of ['zone', 'district'] as const) {
    const feature = areaSurfaces[kind]?.pick([ring]);
    if (feature) return {...feature, source: areaSources[kind], layer: {id: `${kind}-fill`}};
  }
  return picked;
}
function setInspectorHighlight(feature: any | null): void {
  setFeatureHighlight('inspector-selection', feature ? [feature] : []);
}
function setFeatureHighlight(sourceId: string, features: SearchFeature[]): void {
  const source = map.getSource(sourceId) as maplibregl.GeoJSONSource | undefined;
  if (!source) return;
  source.setData({type: 'FeatureCollection', features: features.map(({geometry, properties, id, searchLine}) => {
    const road = sourceId === 'search-selection' && properties.roadId != null
      && (searchLine || geometry.type === 'LineString' || geometry.type === 'MultiLineString');
    return {type: 'Feature', geometry: road && searchLine ? searchLine : geometry,
      properties: {featureId: String(properties.featureId ?? id ?? ''),
        ...(road ? navigationRoadStyle(properties) : {}),
        ...(properties.geometryRole === 'transit-line'
          ? {lineColor: properties.color, lineKind: String(properties.kind).toUpperCase()} : {})},
    };
  })});
}
let inspectorSession = 0;
function clearInspectorSelection(report = true, artwork?: ArtworkPick): void {
  objectCard?.remove();
  if (!inspectorSelectionId && !report) return;
  inspectorSelectionId = '';
  inspectorSelectedFeature = null;
  setInspectorHighlight(null);
  if (report) postEvent('objectSelectionCleared', {origin: 'user', inspectorSession, ...artwork});
}
function restoreInspectorSelection(selection: any): void {
  if (!selection) return;
  if (selection.source === 'building-catalog' && selection.feature) {
    inspectorSelectionId = selection.featureId;
    inspectorSelectedFeature = selection.feature;
    setInspectorHighlight(selection.feature);
    return;
  }
  const sourceKey = ({'transit-view-pois-displaced': 'transitViewPois', 'map-pois-displaced': 'pois',
    'transit-view-lines': 'transit', 'transit-view-stations': 'stations'} as Record<string, string>)[selection.source]
    ?? Object.keys(sourceIds).find(key => sourceIds[key] === selection.source);
  const candidates = sourceKey ? (sourceData[sourceKey]?.features ?? []) : [];
  const identityKey = ['roadId', 'buildingId', 'poiId', 'stationId', 'lineId', 'areaId']
    .find(key => selection.properties?.[key] != null);
  const exact = sourceKey === 'roads' || !identityKey ? featureById(candidates, String(selection.featureId)) : undefined;
  const feature = exact ?? (identityKey && candidates.find((f: any) =>
    String(f.properties?.[identityKey]) === String(selection.properties[identityKey])));
  if (!feature) { setInspectorHighlight(null); inspectorSelectedFeature = null; return; }
  inspectorSelectionId = String(feature.properties?.featureId ?? feature.id);
  inspectorSelectedFeature = feature;
  setInspectorHighlight(feature);
}
function locateInspectorObject(): void {
  if (inspectorSelectedFeature) locateGeometry(inspectorSelectedFeature.geometry);
}
function locateGeometry(geometry: GeoJSON.Geometry): void {
  preview3d.reset();
  const coordinates = 'coordinates' in geometry ? geometry.coordinates : undefined;
  if (!coordinates) return;
  const points: number[][] = [];
  function collect(value: any): void {
    if (Array.isArray(value) && typeof value[0] === 'number' && typeof value[1] === 'number') points.push(value);
    else if (Array.isArray(value)) value.forEach(collect);
  }
  collect(coordinates);
  if (!points.length) return;
  if (artworkView.active) { artworkView.locate(points as [number, number][]); return; }
  if (points.length === 1) { map.easeTo({center: points[0] as [number, number], zoom: Math.max(map.getZoom(), 15), duration: 260, bearing: outputBearing(outputRotation)}); return; }
  const bounds = new maplibregl.LngLatBounds();
  for (const point of points) bounds.extend(point as [number, number]);
  const width = map.getCanvas().clientWidth;
  map.fitBounds(bounds, {padding: {top: 65, bottom: 55, left: 35, right: Math.min(120, width / 4)},
    maxZoom: 17, duration: 260, bearing: outputBearing(outputRotation)});
}
let pickSequence = 0;
async function pickObjectAt(point: {x: number; y: number}, artwork?: ArtworkPick): Promise<void> {
  const sequence = ++pickSequence;
  let feature = featureAt(point);
  if (feature === undefined) return;
  if (feature?.source === CITY_SOURCE) {
    const provider = sceneProvider;
    const domain = feature.sourceLayer === vectorLayer('buildings') ? 'buildings' : 'roads';
    try { await loadVectorIndex(domain); }
    catch (error) { reportError(error, undefined, false); return; }
    if (provider !== sceneProvider || sequence !== pickSequence) return;
    const record = featureById(sourceData[domain]?.features, String(feature.properties?.featureId));
    feature = {...feature, source: domain, geometry: feature.geometry, layer: feature.layer,
      sourceLayer: feature.sourceLayer, properties: {...feature.properties, ...record?.properties}};
  }
  if (!artwork && !artworkView.active && !navigation.simulation.active) {
    if (previewControls.pickResult(feature?.properties ?? undefined)) return;
    previewControls.closePlace();
  }
  if (feature) inspectFeature(feature, point, artwork); else clearInspectorSelection(true, artwork);
  if (artwork || artworkView.active || navigation.simulation.active) return;
  if (!previewControls.showingPlace) previewControls.inspectTransit(feature?.properties ?? undefined);
}
function inspectFeature(feature: any, point: {x: number; y: number}, artwork?: ArtworkPick): void {
  const descriptor = selectableObjects[feature.layer.id];
  if (!descriptor) return;
  const featureId = String(feature.properties?.featureId ?? feature.id ?? '');
  inspectorSelectionId = featureId;
  const originalSource = feature.source === 'map-pois-displaced' ? sourceData.pois
    : feature.source === 'transit-view-pois-displaced' ? sourceData.transitViewPois
    : feature.source === 'roads' ? sourceData.roads
    : feature.source === 'buildings' ? sourceData.buildings
    : descriptor.objectType === 'water' ? sourceData.water : undefined;
  const original = feature.sourceLayer ? feature : featureById(originalSource?.features, featureId) ?? feature;
  inspectorSelectedFeature = original;
  setInspectorHighlight(original);
  postEvent('objectSelected', {
    inspectorSession,
    objectType: descriptor.objectType,
    styleLayer: descriptor.styleLayer,
    featureId,
    source: String(feature.source ?? ''),
    layerId: feature.layer.id,
    geometryType: String(feature.geometry?.type ?? ''),
    properties: {...(feature.source === 'roads' ? original.properties : feature.properties)},
    ...artwork,
  });
  objectCard?.remove();
  if (artwork || artworkView.active) return;
  if (!navigation.simulation.active && previewControls.inspectBuilding(original,
      EMBEDDED ? undefined : () => postEvent('editSelectedObject', {featureId, inspectorSession}),
      () => clearInspectorSelection())) return;
  if (EMBEDDED) return;
  const pickedAt = map.unproject([point.x, point.y]);
  const properties = original.properties ?? {};
  const typeName = {
    road: 'controls_road', building: 'controls_building', poi: 'controls_poi',
    district: 'controls_district', zone: 'controls_zone', transit_station: 'navigation_station',
    transit_line: 'controls_transit', water: 'controls_water',
  }[descriptor.objectType] ?? 'controls_poi';
  const name = String(properties.name || properties.categoryName || '').trim();
  const kind = i18n.t(typeName);
  const title = name || kind;
  const anchor = original.geometry.type === 'Point' ? original.geometry.coordinates : properties.navigationAnchor;
  const destination = Array.isArray(anchor) ? new maplibregl.LngLat(anchor[0], anchor[1]) : pickedAt;
  const target = Number(properties.buildingId) > 0 ? {buildingId: String(properties.buildingId)}
    : properties.roadId != null ? {roadId: String(properties.roadId)} : undefined;
  objectCard = showObjectCard(map, pickedAt, title, name ? String(properties.categoryName || kind) : '',
    () => postEvent('editSelectedObject', {featureId, inspectorSession}),
    navigation.available ? () => navigation.setDestination(destination, {name: title, geometry: original.geometry, target}) : undefined);
}
// 内容顺时针旋转与相机 bearing 方向相反。每次适配都要传入 bearing，否则会回到正北。
let outputRotation = 0;
function outputBearing(rotation: number): number {
  const value = ((Number(rotation) || 0) % 360 + 360) % 360;
  return (360 - value) % 360;
}
function fitWorldBounds(bounds: [number, number, number, number], padding = 28, duration = 0): void {
  map.fitBounds(geoBounds(bounds), {padding, duration, pitch: 0, bearing: outputBearing(outputRotation), linear: true});
}
function fitBounds(duration = 0): void {
  navigation.simulation.stop(duration === 0);
  preview3d.reset(false);
  if (!currentManifest) return;
  map.resize();
  if (currentManifest.initialRegion?.length === 4) {
    fitWorldBounds(currentManifest.initialRegion, currentManifest.exportRegion ? 0 : 28, duration);
    return;
  }
  map.fitBounds(currentManifest.world.geoBounds, {
    padding: 28, duration, pitch: 0, bearing: outputBearing(outputRotation), linear: true});
}
function applyOutputRotation(rotation: number): void {
  const value = ((Number(rotation) || 0) % 360 + 360) % 360;
  // 宿主在刷新后会重放相同输出角度；它不应覆盖用户的自由预览朝向。
  if (value === outputRotation) return;
  navigation.simulation.stop();
  outputRotation = value;
  // 角度改回 0 也要显式设一次，不能靠「0 就不用设」—— 那是转不回去的。
  map.setBearing(outputBearing(value));
}
const easeInOutCubic = (t: number): number =>
  t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
// 过渡前半段快速推进，后半段缓慢停在选中行政区。
const easeOutCubic = (t: number): number => 1 - Math.pow(1 - t, 3);
function easeCameraTo(
  camera: ReturnType<MapLibreMap['cameraForBounds']>, duration: number,
  easing: (t: number) => number, generation: number,
): Promise<boolean> {
  if (!camera || generation !== focusAnimationGeneration) return Promise.resolve(false);
  return new Promise(resolve => {
    let settled = false;
    const finish = () => {
      if (settled) return;
      settled = true;
      window.clearTimeout(fallback);
      map.off('moveend', finish);
      resolve(generation === focusAnimationGeneration);
    };
    const fallback = window.setTimeout(finish, duration + 300);
    map.once('moveend', finish);
    map.easeTo({...camera, duration, easing});
  });
}
async function focusGeoBounds(bounds: [[number, number], [number, number]]): Promise<void> {
  if (!currentManifest) return;
  preview3d.reset();
  const generation = ++focusAnimationGeneration;
  map.stop();
  const overview = map.cameraForBounds(currentManifest.world.geoBounds,
    {padding: 28, bearing: outputBearing(outputRotation)});
  if (!await easeCameraTo(overview, 460, easeInOutCubic, generation)) return;
  await new Promise(resolve => window.setTimeout(resolve, 70));
  if (generation !== focusAnimationGeneration) return;
  const closeup = map.cameraForBounds(bounds,
    {padding: 44, bearing: outputBearing(outputRotation)});
  await easeCameraTo(closeup, 1120, easeOutCubic, generation);
}
function clearScene(): void {
  vectorIndexes.clear(); vectorIndexTasks.clear();
  trees.clear();
  releaseTraffic(); navigation.clear(); preview3d.reset(); cancelLabelLayout(); satellitePreviousLayers = null;
  for (const item of markers.values()) item.marker.remove();
  markers.clear(); transitBadgeLayoutKey = ''; poiAnchorInputs = []; labelWidths.clear();
  for (const id of [...customLayers].reverse()) if (map.getLayer(id)) map.removeLayer(id); customLayers.length = 0;
  for (const id of ['terrain-image', 'satellite-image', ...Object.values(sourceIds),
    'transit-view-stations', 'transit-view-pois-displaced', 'map-pois-displaced']) {
    if (map.getSource(id)) map.removeSource(id);
  }
  for (const id of railwayLayers) delete selectableObjects[id];
  railwayLayers.length = 0;
  transitStationDisplayFeatures = []; mapPoiDisplayFeatures = []; transitPoiDisplayFeatures = [];
  for (const layer of roadLayers) delete selectableObjects[layer.id];
  roadLayers = [];
  builtSurfaceLayer = null; forestSurfaceLayer = null;
  for (const kind of areaKinds) delete areaSurfaces[kind];
}
function stationVisibility(ids: ReadonlySet<number>): (feature: any) => boolean {
  const requestedTypes = new Set((contextOptions.types ?? []).map((value: unknown) => String(value).toLowerCase()));
  return feature => {
    if ((feature.properties?.servingLineIds ?? []).some((id: unknown) => ids.has(Number(id)))) return true;
    return !hiddenMapTransitModes[contextMode].size && contextOptions.line_ids == null && (contextOptions.types == null
      || requestedTypes.has(String(feature.properties?.kind ?? '').toLowerCase()));
  };
}
function baseFontSize(labelType: string, transitStationName = false): number {
  const label = token('label');
  if (transitStationName && contextOptions.station_name_size != null) return Number(contextOptions.station_name_size);
  if (label.metrics && labelType === 'stop') return Number(label.metrics.station?.size ?? 11);
  return Number(label.metrics?.sizes?.[labelType] ?? label.sizes?.[labelType] ?? label.size ?? 12);
}
function labelColor(labelType: string, featureColor?: string): string {
  const label = token('label');
  if (labelType === 'poi' && label.colors?.poi) return String(label.colors.poi);
  if (featureColor) return featureColor;
  if (labelType === 'stop' && label.metrics) return String(label.metrics.station?.color ?? '#344054');
  return String(label.colors?.[labelType] ?? label.color ?? '#39424C');
}
/** 按类别取主题字体，并附加中文与系统字体。 */
function labelFontFamily(labelType: string): string {
  const label = token('label');
  const fonts = (label.fonts ?? {}) as Record<string, string>;
  const family = String(labelType === 'stop' && label.metrics
    ? token('transit').labelStyle?.font || 'Microsoft YaHei'
    : fonts[labelType] || label.font || '').trim() || 'Microsoft YaHei';
  return `"${family}", "Microsoft YaHei", sans-serif`;
}
/** 该类别要不要描边（主题里按类别配 stroke / stroke_width，见 preview_scene._label_halo）。 */
function labelHalo(labelType: string): boolean {
  const label = token('label');
  if (labelType === 'stop' && label.metrics) return labelStroke(labelType).width > 0;
  const halos = (label.halos ?? {}) as Record<string, boolean>;
  return Boolean(halos[labelType] ?? label.halo ?? true);
}
/** 该类别的描边颜色与宽度（px）；宽度由主题 stroke_width 应用元素倍率后下发。 */
function labelStroke(labelType: string): {color: string; width: number} {
  const label = token('label');
  if (label.metrics) {
    if (labelType === 'poi') return {color: String(label.strokes?.poi?.color ?? '#FFFFFF'),
      width: Number(label.metrics.poiStrokeWidth ?? 0)};
    if (labelType === 'stop') return {color: String(label.metrics.station?.stroke_fill ?? '#FFFFFF'),
      width: Number(label.metrics.station?.stroke_width ?? (label.metrics.station?.halo === false ? 0 : 1))};
    return {color: String(label.strokes?.[labelType]?.color ?? '#FFFFFF'),
      width: Number(label.metrics.strokeWidths?.[labelType] ?? 0)};
  }
  const strokes = (label.strokes ?? {}) as Record<string, any>;
  const entry = (strokes[labelType] ?? {}) as Record<string, any>;
  const width = Number(entry.width ?? 1);
  return {
    color: String(entry.color ?? '#FFFFFF'),
    width: Number.isFinite(width) ? width : 1,
  };
}
/** 把主题描边应用到元素；先描边后填字面，双倍线宽对应相同的外扩宽度。 */
function applyLabelHalo(el: HTMLElement, labelType: string, scale: number): void {
  const stroke = labelStroke(labelType);
  const width = labelHalo(labelType) ? stroke.width : 0;
  const label = token('label');
  const blur = Math.max(0, label.metrics && labelType !== 'poi'
    ? Number(label.metrics.strokeBlurs?.[labelType] ?? 0)
    : Number(label.strokes?.[labelType]?.blur ?? 0));
  el.classList.toggle('map-label-no-halo', width <= 0);
  el.classList.toggle('map-label-blurred-halo', width > 0 && blur > 0);
  el.dataset.haloText = el.textContent ?? '';
  if (width <= 0) return;
  el.style.setProperty('--label-stroke-width', `${width * scale * 2}px`);
  el.style.setProperty('--label-stroke-c', stroke.color);
  el.style.setProperty('--label-stroke-blur', `${blur * scale}px`);
}
const baseTextLayers = [
  {id: 'district-labels', labelType: 'district'},
  {id: 'road-labels', labelType: 'road'},
];
function nativeTextFont(labelType: string): string[] {
  const label = token('label');
  const family = String(label.fonts?.[labelType] || label.font || 'Microsoft YaHei');
  const bold = Boolean(token('baseText')[labelType]?.bold);
  return [...(bold ? [`${family} Bold`] : []), family, 'Microsoft YaHei'];
}
let zoomingSymbols = false;
function nativeTextSize(labelType: string, stroke: 'width' | 'blur' | null = null): NumericStyle {
  const label = token('label');
  const base = Number(label.metrics?.sizes?.[labelType] ?? label.sizes?.[labelType] ?? label.size ?? 12);
  const halo = Number(label.metrics?.[stroke === 'width' ? 'strokeWidths' : 'strokeBlurs']?.[labelType]
    ?? label.strokes?.[labelType]?.[stroke ?? 'width'] ?? 0);
  const levels = labelType === 'road' ? token('baseText').road?.by_level : undefined;
  function at(zoom: number): NumericStyle {
    const metric = (size: number, outline: number) => stroke
      ? (size > 0 ? outline * previewFontSize(size, zoom) / size : 0) : previewFontSize(size, zoom);
    const fallback = metric(base, halo);
    if (!levels || !Object.keys(levels).length) return fallback;
    const expr: unknown[] = ['match', ['get', 'roadLevel']];
    for (const [level, config] of Object.entries(levels as Record<string, {size: number; stroke_width: number}>))
      expr.push(level, metric(config.size, stroke === 'width' ? config.stroke_width : halo));
    return [...expr, fallback] as ExpressionSpecification;
  }
  return usesDistanceSizing() && (zoomingSymbols || stroke) ? distanceExpression(at) : at(map.getZoom());
}
// 跨级缩放可能复用另一层级的符号瓦片。手势时插值，结束后按实际视距重新放置。
function updateZoomSymbols(moving: boolean): void {
  zoomingSymbols = moving;
  if (!usesDistanceSizing()) return;
  updateStationSizes();
  updatePoiSizes();
  for (const {id, labelType} of baseTextLayers)
    if (map.getLayer(id)) map.setLayoutProperty(id, 'text-size', nativeTextSize(labelType));
}
// 跟随相机逐帧 jumpTo，每帧都会发出一对缩放事件。连续缩放共用插值样式，
// 停稳后再精确布局一次，避免反复重载文字和图标瓦片。
let zoomEndTimer: number;
map.on('zoomstart', () => {
  clearTimeout(zoomEndTimer);
  if (!zoomingSymbols) updateZoomSymbols(true);
});
map.on('zoomend', () => {
  zoomEndTimer = window.setTimeout(() => updateZoomSymbols(false), 200);
});
function baseTextFilter(scope: string): ExpressionSpecification {
  const visibility = token('label').visibility ?? {};
  const filter: ExpressionSpecification = ['all', ['==', ['get', 'labelScope'], scope]];
  if (scope === 'road') {
    filter.push(['==', ['geometry-type'], 'LineString'],
      ['any', ['all', ['==', ['get', 'nameSource'], 'custom'], visibility.roadPlayer !== false],
        ['all', ['==', ['get', 'nameSource'], 'game'], visibility.gameNames === true]],
      ['step', ['zoom'], ['in', ['get', 'roadLevel'], ['literal', ['highway', 'main']]],
        15, ['in', ['get', 'roadLevel'], ['literal', ['highway', 'main', 'branch']]], 17, true]);
  } else filter.push(['==', ['geometry-type'], 'Point']);
  return filter;
}
function addBaseTextLayers(): void {
  // Vellum 原生线路符号共享 MapLibre 的放置、碰撞和字形缓存。
  // 参考 Vellum 7bd3b3f 的 layer-roads.ts，许可证见 VELLUM_LICENSE.txt。
  for (const {id, labelType} of baseTextLayers) {
    add({id, type: 'symbol', source: 'labels', minzoom: labelType === 'road' ? 14 : 8,
      filter: baseTextFilter(labelType), layout: {
        'symbol-placement': labelType === 'road' ? 'line' : 'point',
        'symbol-spacing': Number(token('baseText').road_repeat ?? 320),
        'symbol-sort-key': ['+', ['case', ['==', ['get', 'nameSource'], 'custom'], -100, 0],
          ['*', -1, ['coalesce', ['get', 'priority'], 0]]],
        'text-field': ['get', 'text'], 'text-font': nativeTextFont(labelType),
        'text-size': nativeTextSize(labelType), 'text-max-width': 12,
        'text-max-angle': 30, 'text-padding': 4, 'text-keep-upright': true,
        'text-allow-overlap': false, 'text-ignore-placement': false,
      }});
  }
  updateBaseTextLayers();
}
function updateBaseTextVisibility(): void {
  const visibility = token('label').visibility ?? {};
  for (const {id, labelType} of baseTextLayers) {
    if (!map.getLayer(id)) continue;
    const layer = browsing && labelType === 'district' ? 'district_text' : 'label';
    const enabled = contextMode === 'map' && currentManifest?.layers[layer] !== false
      && visibility[labelType] !== false;
    map.setLayoutProperty(id, 'visibility', enabled ? 'visible' : 'none');
    map.setFilter(id, baseTextFilter(labelType));
  }
}
function updateBaseTextLayers(): void {
  updateBaseTextVisibility();
  for (const {id, labelType} of baseTextLayers) {
    if (!map.getLayer(id)) continue;
    map.setLayoutProperty(id, 'text-font', nativeTextFont(labelType));
    map.setLayoutProperty(id, 'text-size', nativeTextSize(labelType));
    map.setLayoutProperty(id, 'symbol-spacing', Number(token('baseText').road_repeat ?? 320));
    map.setPaintProperty(id, 'text-color', labelColor(labelType));
    map.setPaintProperty(id, 'text-halo-color', labelStroke(labelType).color);
    map.setPaintProperty(id, 'text-halo-width', labelHalo(labelType) ? nativeTextSize(labelType, 'width') : 0);
    map.setPaintProperty(id, 'text-halo-blur', labelHalo(labelType) ? nativeTextSize(labelType, 'blur') : 0);
  }
}
function cancelLabelLayout(): void {
  window.clearTimeout(labelTimer); labelTimer = 0; labelDirty = false; labelLayoutTime = -Infinity;
  labelQueryRetry = false;
  queryNotice.hidden = true;
}
function scheduleLabels(): void {
  if (artworkView.active || !currentManifest || labelDirty) return;
  labelDirty = true;
  const delay = Math.max(0, 250 - (performance.now() - labelLayoutTime));
  labelTimer = window.setTimeout(() => {
    labelTimer = 0;
    map.triggerRepaint();
  }, delay);
}
function measuredLabelWidth(text: string, font: string): number {
  const cached = labelWidths.get(text);
  if (cached?.font === font) return cached.width;
  labelMeasure.font = font;
  const width = labelMeasure.measureText(text).width;
  labelWidths.set(text, {font, width}); return width;
}
function placeLabel(id: string, coordinates: [number, number], offset: [number, number],
  metadata: Omit<LabelMarker, 'marker'>): HTMLElement {
  let item = markers.get(id);
  if (!item) {
    const marker = new maplibregl.Marker({element: document.createElement('div'), anchor: 'center', offset})
      .setLngLat(coordinates).addTo(map);
    item = {...metadata, marker}; markers.set(id, item);
  } else {
    const point = item.marker.getLngLat(), previous = item.marker.getOffset();
    if (point.lng !== coordinates[0] || point.lat !== coordinates[1]) item.marker.setLngLat(coordinates);
    if (previous.x !== offset[0] || previous.y !== offset[1]) item.marker.setOffset(offset);
    Object.assign(item, metadata);
  }
  const element = item.marker.getElement(); element.style.display = '';
  return element;
}
function layoutLabels(): void {
  if (artworkView.active) return;
  if (!currentManifest || map.isMoving()) return;
  labelLayoutTime = performance.now();
  const overlay = showsTransportOverlay();
  const symbols = mapSymbolsEnabled();
  const textOnly = showsPoiTextOnly() && (!replay || replay.stage === 100 || replay.allowed.has('poi'));
  const ordinary = contextMode === 'transit'
    ? contextOptions.ordinary_pois !== 'hidden' && contextOptions.ordinary_pois != null
    : textOnly || currentManifest.layers.poi !== false;
  const renderedLayers = searchFocus || textOnly || !symbols ? [] : overlay
    ? [contextOptions.facilities_enabled === false ? '' : 'tv-poi',
       ordinary ? 'pois' : '']
    : currentManifest.layers.poi === false ? [] : ['pois', 'transit-pois'];
  let rendered: maplibregl.MapGeoJSONFeature[];
  try {
    rendered = queryRenderedFeaturesOnce(map, renderedLayers);
    labelQueryRetry = false;
  } catch (error) {
    // Keep the existing labels and key intact. Retry after another render, once.
    if (!labelQueryRetry) { labelQueryRetry = true; scheduleLabels(); }
    else { labelQueryRetry = false; reportQueryFailure(error); }
    return;
  }
  const seen = new Set<string>();
  const icons = rendered.filter(f => { const id = String(f.properties?.featureId ?? f.id); if (seen.has(id)) return false; seen.add(id); return true; });
  const labelVisibility = (token('label').visibility ?? {}) as Record<string, boolean>;
  const poiNameVisibility = (token('poiVisibility').names ?? {}) as Record<string, boolean>;
  const iconGroups = effectivePoiIcons();
  const zoom = map.getZoom();
  const key = JSON.stringify([currentRevision, zoom, map.getCenter(), map.getCanvas().clientWidth,
    map.getCanvas().clientHeight, icons.map(f => [f.id, f.geometry, f.properties?.stationAnchor, f.layer.id]).sort((a, b) => String(a[0]).localeCompare(String(b[0]))), currentManifest.layers,
    map.getBearing(), map.getPitch(), contextMode, contextOptions, token('transit').label,
    token('transit').labelStyle, labelVisibility, token('baseText'),
    poiNameVisibility, iconGroups, textOnly, searchFocus]);
  if (key === labelLayoutKey) return;
  labelLayoutKey = key;
  const kept = new Set<string>();
  const {reserve, overlaps, overlapArea, placeName} = createLabelLayout();
  for (const f of icons) { if (f.geometry.type !== 'Point') continue;
    const p = poiScreenPoint(f), r = poiDimensions(f.layer.id === 'tv-poi')[0] / 2;
    reserve([p.x-r, p.y-r, p.x+r, p.y+r]); }
  const stationRadiusPx = stationRadius();
  const stationPoints: Point[] = [];
  const showNetworkStations = overlay && !rideRoute && contextOptions.stations !== false;
  if (showNetworkStations) {
    for (const feature of transitStationDisplayFeatures) {
      const p = map.project(feature.geometry.coordinates as [number, number]);
      stationPoints.push([p.x, p.y]);
      reserve([p.x-stationRadiusPx, p.y-stationRadiusPx, p.x+stationRadiusPx, p.y+stationRadiusPx]);
    }
  }
  // 附属名称只跟随已显示图标；显式空图标保留纯文字。
  const iconById = new Set(icons.map(f => String(f.properties?.poiId ?? f.properties?.featureId ?? f.id)));
  const width = map.getCanvas().clientWidth, height = map.getCanvas().clientHeight;
  const sources = searchFocus || !symbols ? [] : overlay
    ? [...transitPoiDisplayFeatures, ...(ordinary ? mapPoiDisplayFeatures.filter((f: any) => f.properties?.owner !== 'transit') : [])]
    : ordinary ? mapPoiDisplayFeatures : [];
  const labelSeen = new Set<string>();
  const selectedRoutes = new Set(selectedTransitRouteIds());
  const bounds = map.getBounds();
  const stationIcons = symbols && contextOptions.station_name_placement === 'station'
    && showNetworkStations
    ? transitStationDisplayFeatures : [];
  const labelIcons = sources.filter((f: any) => {
    if (f.geometry.type !== 'Point' || !bounds.contains(f.geometry.coordinates as [number, number])) return false;
    const properties = f.properties ?? {};
    if (lineInspectionFocus && properties.owner !== 'transit') return false;
    if (properties.lineRelated === true
        && !(properties.servingLineIds ?? []).some((id: number) => selectedRoutes.has(Number(id)))) return false;
    if (rideRoute && !ridePoiVisible(properties, rideStopIds, rideLineIds, rideBuildingIds)) return false;
    if ((properties.visibilityGroups ?? []).some((required: string) => iconGroups[required] === false)) return false;
    const id = String(properties.poiId ?? properties.featureId ?? f.id);
    if (labelSeen.has(id)) return false;
    labelSeen.add(id);
    const group = String(properties.visibilityGroup ?? properties.poiGroup ?? 'ordinary');
    if (iconGroups[group] === false) return false;
    if (properties.iconStatus !== 'empty' && (textOnly
      ? !properties.visibleZooms?.includes(Math.floor(map.getZoom())) : !iconById.has(id))) return false;
    if (map.getZoom() < Number(properties.minZoom ?? 0)) return false;
    if (overlay && !textOnly && properties.owner === 'transit' && contextOptions.facilities_enabled === false) return false;
    const point = poiScreenPoint(f);
    if (point.x < 0 || point.y < 0 || point.x > width || point.y > height) return false;
    return Boolean(properties.drawName) && (overlay && group === 'transit'
      ? contextOptions.station_name_placement === 'icon' : poiNameVisibility[group] !== false);
  });
  const candidates = searchFocus ? [] : [...labelIcons, ...stationIcons].sort((a, b) => {
    // 符合显示条件的玩家名称优先于生成名称，同组内再按数值优先级排序。
    const aCustom = String(a.properties?.nameSource ?? '').toLowerCase() === 'custom';
    const bCustom = String(b.properties?.nameSource ?? '').toLowerCase() === 'custom';
    if (aCustom !== bCustom) return aCustom ? -1 : 1;
    return Number(b.properties?.priority ?? 0)-Number(a.properties?.priority ?? 0);
  });
  const avoid = token('poi')[overlay ? 'transitOverlapAvoidance' : 'overlapAvoidance'] !== false;
  const hideCrowdedStations = usesDistanceSizing() && zoom < distanceZooms[1];
  for (const f of candidates) {
    if (f.geometry.type !== 'Point' || !f.properties?.name) continue;
    const stationSymbol = f.properties.symbolKind === 'station';
    const p = poiScreenPoint(f);
    const labelType = stationSymbol ? 'stop' : 'poi';
    const transitStationName = overlay && (stationSymbol || f.properties.owner === 'transit');
    const baseSize = baseFontSize(labelType, transitStationName);
    if (baseSize < (transitStationName ? 1 : 6)) continue;
    const fontSize = previewFontSize(baseSize, zoom);
    const font = `${fontSize}px ${labelFontFamily(labelType)}`;
    const text = String(f.properties.name);
    const width = measuredLabelWidth(text, font)+10, height = fontSize+8;
    const gap = (stationSymbol ? stationRadiusPx : textOnly ? 0 : poiSize(transitStationName, zoom) / 2) + 5;
    const position = placeName(p, width, height, gap,
      !avoid ? 'fixed' : transitStationName && hideCrowdedStations ? 'hide' : 'avoid');
    if (!position) continue;
    const [offsetX, offsetY] = position;
    const featureColor = String(f.properties.labelColor ?? '');
    const id = `poi:${f.properties.featureId ?? f.properties.poiId ?? f.id}`, iconOffset = poiScreenOffset(f);
    kept.add(id);
    const el = placeLabel(id, f.geometry.coordinates as [number, number],
      [offsetX + iconOffset[0], offsetY + iconOffset[1]], {group: 'poi', labelType, featureColor, transitStationName});
    el.classList.add('map-label', 'map-label-poi');
    if (el.textContent !== text) el.textContent = text;
    el.style.color = labelColor(labelType, featureColor);
    el.style.fontSize = `${fontSize}px`; el.style.fontFamily = labelFontFamily(labelType);
    applyLabelHalo(el, labelType, fontSize / baseSize);
  }
  const badge = token('transit').label ?? {};
  if (symbols && overlay && !rideRoute && (contextOptions.line_label_enabled ?? badge.enabled) !== false
      && (contextOptions.layers ?? {}).lines !== false) {
    const metrics = transitBadgeMetrics();
    const {style: badgeStyle, size: badgeSize} = metrics;
    const key = JSON.stringify([currentSceneId, currentRevision, zoom, map.getBearing(),
      map.getPitch(), width, height, contextMode, contextOptions, badge, badgeStyle, badgeSize,
      stationRadiusPx, token('label'), token('baseText'), token('poi'), token('poiVisibility')]);
    if (key !== transitBadgeLayoutKey) {
      placeTransitBadges(map, metrics, {
        features: sourceData.transit?.features ?? [], badge, options: token('transit').labelStyle?.layout ?? {},
        repeatInterval: contextOptions.line_label_interval, selectedRoutes, stationPoints, viewport: [width, height],
        reserve, overlaps, overlapArea, measuredLabelWidth,
        marker(id, point) {
          kept.add(id);
          return placeLabel(id, point, [0, 0], {group: 'transit-line', labelType: 'transit-line'});
        },
      });
      transitBadgeLayoutKey = key;
    } else {
      for (const [id, item] of markers) if (item.group === 'transit-line') kept.add(id);
    }
  } else {
    transitBadgeLayoutKey = '';
  }
  for (const [id, item] of markers) if (!kept.has(id)) { item.marker.remove(); markers.delete(id); }
}
// 手势期间只更新已有标注的尺寸，停止后再做测量和避让。
map.on('zoom', () => {
  if (mobileSmooth && map.isMoving() && !artworkBrowseTheme) return;
  if (!usesDistanceSizing() || !markers.size || artworkView.active) return;
  updateMarkers(false);
});

function updateMarkers(repaint: boolean): void {
  let badge: ReturnType<typeof transitBadgeMetrics> | undefined;
  for (const item of markers.values()) {
    const el = item.marker.getElement();
    if (item.group === 'transit-line') {
      const metrics = badge ??= transitBadgeMetrics();
      const paint = repaint ? paintTransitBadge : sizeTransitBadge;
      if (el.classList.contains('map-transit-badge')) paint(el, metrics);
      else {
        el.style.gap = `${metrics.seam}px`;
        for (const child of el.children) paint(child as HTMLElement, metrics);
      }
    } else {
      if (repaint) {
        el.style.color = labelColor(item.labelType, item.featureColor);
        el.style.fontFamily = labelFontFamily(item.labelType);
      }
      const base = baseFontSize(item.labelType, item.transitStationName);
      const size = previewFontSize(base, map.getZoom());
      el.style.fontSize = `${size}px`;
      applyLabelHalo(el, item.labelType, base > 0 ? size / base : 0);
    }
  }
}
map.on('move', updateGrowthSymbols);
if (mobileSmooth) {
  // Detach only decorative HTML labels, leaving navigation and selection intact.
  let detached = false;
  map.on('movestart', () => {
    if (!map.isMoving() || detached || artworkView.active || artworkBrowseTheme || !markers.size) return;
    detached = true;
    for (const {marker} of markers.values()) marker.remove();
  });
  map.on('moveend', () => {
    if (!detached) return;
    detached = false;
    for (const {marker} of markers.values()) marker.addTo(map);
    updateMarkers(false);
  });
} else map.on('move', scheduleLabels);
map.on('moveend', scheduleLabels);
if (QUALITY_SAMPLE) map.on('moveend', event => {
  if (event.originalEvent) postEvent('sampleCamera', {
    center: map.getCenter().toArray(), zoom: map.getZoom(), bearing: map.getBearing(), pitch: map.getPitch(),
  });
});
map.on('idle', () => {
  // idle 在瓦片加载和符号放置后触发。
  if (!labelDirty || labelTimer) return;
  labelDirty = false;
  layoutLabels();
});
map.on('sourcedata', event => {
  if (event.isSourceLoaded && ['map-pois-displaced', 'transit-view-pois-displaced'].includes(event.sourceId)) scheduleLabels();
});
map.on('resize', updateGrowthSymbols);
map.on('resize', scheduleLabels);

const appliedSources = new Map<string, number>();
const sourceRequests = new Map<string, {
  sceneId: string; version: number; url: string; task: Promise<any>;
}>();
let requestedScene = '', requestedSceneRevision = -1;
let sceneRequests = new AbortController();
let requestLayerSources: ((layer: string) => void) | undefined;
let presentationListener: (() => void) | undefined;

type VectorDomain = 'roads' | 'buildings';
const vectorIndexes = new Set<VectorDomain>();
const vectorIndexTasks = new Map<VectorDomain, Promise<void>>();

async function loadVectorIndex(key: VectorDomain): Promise<void> {
  const provider = sceneProvider, path = currentManifest?.sources[key];
  if (!cityTiles || !provider || !path || vectorIndexes.has(key)) return;
  const pending = vectorIndexTasks.get(key);
  if (pending) return pending;
  const task = provider.json(new URL(path, provider.base)).then(data => {
    if (provider !== sceneProvider) return;
    sourceData[key] = data;
    if (key === 'roads') indexRoadFeatures(data);
    vectorIndexes.add(key);
    previewControls.rebuild(sourceData, true);
  }).finally(() => {
    if (vectorIndexTasks.get(key) === task) vectorIndexTasks.delete(key);
  });
  vectorIndexTasks.set(key, task);
  return task;
}

function requestVectorSearch(keys: VectorDomain[] = ['roads', 'buildings']): void {
  if (!cityTiles) return;
  void Promise.all(keys.map(loadVectorIndex)).catch(error => reportError(error, undefined, false));
}

function indexRoadFeatures(data: {features: SearchFeature[]}): void {
  roadFeatures.clear();
  for (const feature of data.features) {
    const properties = feature.properties, id = String(properties.roadId);
    if (properties.geometryRole === 'road-surface' || !roadFeatures.has(id))
      roadFeatures.set(id, feature);
  }
}

function refreshBuildingDetail() {
  const distanceDetail = currentManifest?.distanceDetail && sourceData.buildings;
  if (distanceDetail) applySceneSource(currentManifest!, 'buildings', sourceData.buildings);
  for (const id of ['buildings', 'buildings-outline']) {
    const layer = map.getLayer(id);
    if (!layer) continue;
    const [min] = id === 'buildings-outline' ? BUILDING_OUTLINE_ZOOM : BUILDING_FILL_ZOOM;
    map.setLayerZoomRange(id, artworkBrowseTheme ? 0 : min, layer.maxzoom);
    if (distanceDetail) map.setFilter(id, byDistance() ?? null);
  }
  setBuildingOutlineVisibility(map.getLayoutProperty('buildings', 'visibility') !== 'none');
}
let stopDetail: (() => void) | undefined;
// Keep full records in sourceData for search, selection and routing. Only the
// tile renderer needs this projection. Replay has its own temporal properties.
function roadRenderFeature(feature: GeoJSON.Feature<GeoJSON.Geometry, Record<string, any>>) {
  const {featureId, roadId, styleKey, sourceStyleKey, mode, geometryRole, rank, sortKey,
    flatGroup, minDisplayZoom} = feature.properties;
  const properties: Record<string, unknown> = {featureId, roadId, styleKey, mode, geometryRole, rank, sortKey};
  if (sourceStyleKey != null) properties.sourceStyleKey = sourceStyleKey;
  if (flatGroup != null) properties.flatGroup = flatGroup;
  if (minDisplayZoom != null) properties.minDisplayZoom = minDisplayZoom;
  return {...feature, properties};
}

function applySceneSource(manifest: SceneManifest, key: string, data: any): void {
  const id = sourceIds[key];
  sourceData[key] = data;
  if (key === 'buildings') {
    stopDetail?.();
    stopDetail = undefined;
    if (manifest.distanceDetail && data.features.length && !replay && !artworkBrowseTheme) {
      const detail = splitBuildings(map, data.features, reportError, mobileSmooth);
      stopDetail = detail.stop;
      data = {...data, features: detail.base};
    }
  }
  if (!id || key === 'pois' || key === 'transitViewPois') return;
  if (usesAreaSurfaces(manifest) && (key === 'districts' || key === 'zones')) {
    areaSurfaces[key === 'districts' ? 'district' : 'zone']?.setFeatures(data.features);
    return;
  }
  if (key === 'roads') {
    indexRoadFeatures(data);
    if (!replay) data = {...data, features: data.features.map(roadRenderFeature)};
  }
  const source = map.getSource(id) as maplibregl.GeoJSONSource | undefined;
  if (source) source.setData(data);
  else map.addSource(id, {type: 'geojson', data, maxzoom: key === 'labels' ? 14 : 18,
    buffer: key === 'buildings' || key === 'roads' ? 128 : 256,
    tolerance: previewTolerance(key, previewQuality), promoteId: 'featureId'});
}

async function applySceneIcons(provider: ResourceProvider, manifest: SceneManifest, current: () => boolean, signal: AbortSignal): Promise<void> {
  const atlasInfo = manifest.poiAtlas;
  if (!atlasInfo) {
    for (const id of registeredIcons.keys()) if (map.hasImage(id)) map.removeImage(id);
    registeredIcons.clear();
    sharedAtlasUrl = undefined;
    previewControls.setSearchIcons(registeredIcons);
    return;
  }
  const url = new URL(atlasInfo.index, provider.base);
  if (atlasInfo.appearance && sharedAtlasUrl === url.href) return;
  const atlasIndex = await provider.json(url, undefined, signal);
  if (!current()) return;
  const atlas = await provider.image(atlasInfo.image, undefined, signal);
  try {
    if (!current()) return;
    const canvas = document.createElement('canvas');
    canvas.width = atlas.width; canvas.height = atlas.height;
    const ctx = canvas.getContext('2d', {willReadFrequently: true})!;
    ctx.drawImage(atlas, 0, 0);
    const icons = new Map<string, ImageData>();
    for (const [id, entry] of Object.entries(atlasIndex as Record<string, any>)) {
      const pixels = ctx.getImageData(entry.x, entry.y, entry.width, entry.height);
      icons.set(id, pixels);
      if (map.hasImage(id)) map.updateImage(id, pixels); else map.addImage(id, pixels, {pixelRatio: entry.pixelRatio});
    }
    for (const id of registeredIcons.keys()) if (!icons.has(id) && map.hasImage(id)) map.removeImage(id);
    registeredIcons = icons;
    sharedAtlasUrl = atlasInfo.appearance ? url.href : undefined;
    previewControls.setSearchIcons(icons);
  } finally { atlas.close(); }
}
async function applyInterchangeIcon(manifest: SceneManifest, current: () => boolean): Promise<void> {
  const interchangeIcon = manifest.theme.transit?.interchangeIcon;
  if (interchangeIcon && !map.hasImage('cmm-station-interchange')) {
    const image = new Image();
    image.src = interchangeIcon;
    await image.decode();
    if (!current() || map.hasImage('cmm-station-interchange')) return;
    const canvas = document.createElement('canvas'); canvas.width = canvas.height = 64;
    const ctx = canvas.getContext('2d')!;
    ctx.imageSmoothingQuality = 'high'; ctx.drawImage(image, 0, 0, 64, 64);
    map.addImage('cmm-station-interchange', ctx.getImageData(0, 0, 64, 64), {pixelRatio: 4});
  }
}

function builtAreaFill(): void {
  if (map.getLayer('built-area-surface')) map.removeLayer('built-area-surface');
  builtSurfaceLayer = null;
  if (!map.getLayer('built-area') && map.getSource('built-area'))
    map.addLayer({id: 'built-area', type: 'fill', source: 'built-area', paint: {
      'fill-color': token('built_area').fill ?? '#F1F0EB', 'fill-opacity': token('built_area').opacity ?? 1}},
      map.getLayer('poi-area') ? 'poi-area' : undefined);
  if (!customLayers.includes('built-area')) customLayers.push('built-area');
}

async function loadScene(provider: ResourceProvider, requestedRevision: number,
  trace = new PreviewPerformance(), preserveArtwork = false, scene = '', embeddedThemeSwitch = false): Promise<void> {
  if (requestedRevision < requestedSceneRevision) return;
  // Base and complete may arrive out of order for the same revision.
  if (requestedScene !== scene || requestedSceneRevision !== requestedRevision) {
    ++loadGeneration;
    sceneRequests.abort();
    sceneRequests = new AbortController();
    sourceRequests.clear();
  }
  const {signal} = sceneRequests;
  requestedScene = scene; requestedSceneRevision = requestedRevision;
  const generation = loadGeneration;
  const manifestUrl = provider.base;
  let manifest: SceneManifest;
  try { manifest = await provider.json(new URL(manifestUrl), undefined, signal) as SceneManifest; }
  catch (error) { if (generation !== loadGeneration) return; throw error; }
  const manifestReady = performance.now();
  const completion = manifest.completion ?? 'complete';
  const bundleId = new URL(manifestUrl).pathname.split('/').at(-2);
  const identity = {sceneId: manifest.sceneId, revision: requestedRevision, bundleId, completion};
  if (generation !== loadGeneration || manifest.revision !== requestedRevision || manifest.revision < currentRevision ||
      completion === 'base' && currentManifest?.sceneId === manifest.sceneId &&
      currentRevision === requestedRevision && currentManifest.completion === 'complete') return;
  if (manifest.schemaVersion !== 1) throw new Error(i18n.t("main_loadScene_2197b880cc", { p0: manifest.schemaVersion }));
  if (EMBEDDED && !('metro' in manifest.layers) && 'transit' in manifest.layers) manifest.layers.metro = manifest.layers.transit;
  trace.enabled = !!manifest.performanceDiagnostics;
  trace.record('manifest', trace.origin);
  const sourceVersion = (key: string) => manifest.sourceRevisions[key === 'builtSurface' ? 'builtArea' : key === 'forestSurface' ? 'forest' : key] ?? requestedRevision;
  const needs = (key: string) => currentSceneId !== manifest.sceneId ||
    appliedSources.get(key) !== sourceVersion(key);
  const changed = currentSceneId !== manifest.sceneId;
  const previous = currentManifest;
  ++replayGeneration;
  if (replay) detachGrowth();
  if (changed) replayLines = undefined;
  if (changed) presentedRevision = -1;
  const hasMap = presentedRevision >= 0;
  const current = () => currentManifest === manifest && generation === loadGeneration;
  const warn = (error: unknown) => {
    if (current()) reportError(error, {...identity, stage: 'resource'}, false);
  };
  if (presentationListener) map.off('idle', presentationListener);
  presentationListener = undefined;
  requestLayerSources = undefined;
  if (preserveArtwork) artworkView.prepareSceneChange();
  else artworkView.leave();
  trafficRequest?.abort();
  if (!embeddedThemeSwitch && (changed || currentRevision !== requestedRevision)) {
    previewControls.resetSearch(changed); setFeatureHighlight('search-selection', []);
  }
  if (changed) {
    hiddenMapTransitModes.map.clear(); hiddenMapTransitModes.transit.clear();
    ++focusAnimationGeneration; map.stop(); navigation.simulation.stop();
    clearWorldSelection(false); clearInspectorSelection(false); clearScene(); sourceData = {};
    quickLayerState = undefined; pendingQuickLayers.clear(); lockedQuickLayers = [];
    appliedSources.clear();
  }
  const changedVectorAppearance = cityTiles && Boolean(sceneProvider?.usePaired) !== Boolean(provider.usePaired);
  const reloadSearch = vectorIndexTasks.size > 0 || vectorIndexes.size > 0;
  vectorIndexTasks.clear();
  currentSceneId = manifest.sceneId; currentRevision = manifest.revision;
  if (browsing) {
    const label = manifest.theme.label ?? {};
    const poi = manifest.theme.poiVisibility ?? {};
    manifest.theme = {...manifest.theme,
      label: {...label, visibility: {...label.visibility, road: true, roadPlayer: true, gameNames: true, district: true}},
      poiVisibility: {...poi, textOnly: false, names: {...poi.names, transit: true, facility: true, ordinary: true, area: true},
        icons: {...poi.icons, transit: true, facility: true, ordinary: true, area: true}},
    };
  }
  currentManifest = manifest; currentTheme = manifest.theme; sceneProvider = provider;
  if (offlineStarting && manifest.view) setContextMode(manifest.view.mode, manifest.view.options);
  preview3d.terrainAvailable = !!manifest.preview3d && !QUALITY_SAMPLE;
  preview3d.setAvailable(!preserveArtwork && (EMBEDDED || !manifest.exportRegion));
  labelLayoutKey = '';
  if (!coverMap) map.setMaxBounds(manifest.exportRegion ? manifest.world.geoBounds : null);
  const mark = (key: string) => appliedSources.set(key, sourceVersion(key));
  for (const key of Object.keys(sourceIds)) {
    if (key === 'traffic') continue;
    if (cityTiles && (key === 'roads' || key === 'buildings')) {
      if (changedVectorAppearance && cityTiles.pairedLayers[key]) {
        delete sourceData[key];
        vectorIndexes.delete(key);
        if (key === 'roads') roadFeatures.clear();
      }
      continue;
    }
    if (changed || previous?.sources[key] && !manifest.sources[key]) {
      applySceneSource(manifest, key, {type:'FeatureCollection', features:[]});
      appliedSources.delete(key);
    }
  }
  if (changed) {
    if (citySpec && !map.getSource(CITY_SOURCE)) map.addSource(CITY_SOURCE, citySpec);
    addDomains();
  } else if (changedVectorAppearance) {
    if (cityTiles!.pairedLayers.roads) rebuildRoadLayers();
    if (cityTiles!.pairedLayers.buildings) {
      if (map.getLayer(BUILDINGS_3D)) map.removeLayer(BUILDINGS_3D);
      removeCustomLayer('buildings'); removeCustomLayer('buildings-outline');
      addBuildings();
      selectableObjects.buildings = {objectType: 'building', styleLayer: 'building', priority: 60};
      preview3d.refresh();
    }
  }
  syncTerrain(); syncTrees(); refreshViews();
  if (cityTiles) {
    const height = provider.usePaired && cityTiles.pairedBuildingHeight || cityTiles.buildingHeight;
    preview3d.setBuildingHeight(height?.present ?? false, height?.measured ?? false, manifest.sceneId);
    if (reloadSearch) requestVectorSearch();
  } else if (changed) preview3d.setBuildings([], manifest.sceneId);
  if (preserveArtwork) artworkView.restorePaint();
  applyRenderStack();
  // 逐层显隐会覆盖交通子层，全部写完后再按当前视图统一设置。
  const batch = {deferContext: true};
  applyTheme(manifest.theme, batch);
  for (const [layer, visible] of Object.entries(manifest.layers))
    if (layer !== 'traffic') void setLayerVisibility(layer, visible, batch).catch(warn);
  applyContextStyling();
  setNavigationScene(manifest, 100);
  if (changed && !artworkView.active) fitBounds();
  let refresh = 0;
  const refreshDetails = () => {
    if (refresh || presentedRevision !== currentRevision) return;
    refresh = window.setTimeout(() => {
      refresh = 0;
      if (!current()) return;
      try {
        applyContextStyling(); applyRenderStack();
        if (!replay || replay.stage === 100) previewControls.rebuild(sourceData, true);
        updateQuickLayers();
        updateRoadWarning(); scheduleLabels();
        if (preserveArtwork && artworkView.active) artworkView.refreshBase();
      } catch (error) { warn(error); }
    }, 0);
  };
  const visible = Object.entries(sourceGroups)
    .filter(([layer]) => layer === 'district_text' ? browsing && manifest.layers.district_text === true
      : layer === 'poi' && showsPoiTextOnly() || (manifest.layers[layer] ?? !['poi_area', 'transit'].includes(layer)))
    .flatMap(([, keys]) => keys);
  const geometry = hasMap ? ['roads', 'buildings'] :
    visible.filter(key => !['labels', 'pois', 'transitViewPois', 'traffic'].includes(key));
  let showGeometry!: () => void;
  const firstGeometry = new Promise<void>(resolve => { showGeometry = resolve; });
  const pending = new Map<string, Promise<void>>();
  const waiting = new Set<Promise<void>>();
  const schedule = (key: string, action: () => Promise<void>) => {
    if (pending.has(key)) return;
    const task = action();
    pending.set(key, task);
    void task.catch(error => {
      pending.delete(key);
      if (!waiting.has(task)) warn(error);
    });
  };
  async function fetchSource(key: string) {
    const url = new URL(manifest.sources[key], manifestUrl);
    const version = manifest.sourceRevisions[key];
    if (version === undefined) return provider.json(url, trace, signal);
    const inFlight = sourceRequests.get(key);
    if (inFlight?.sceneId === manifest.sceneId && inFlight.version === version) {
      try { return await inFlight.task; }
      catch (error) {
        // The earlier bundle may have been retired. Retry from the current bundle.
        if (!current() || inFlight.url === url.href) throw error;
      }
    }
    const task = provider.json(url, trace, signal);
    const request = {sceneId: manifest.sceneId, version, url: url.href, task};
    sourceRequests.set(key, request);
    try { return await task; }
    finally {
      if (sourceRequests.get(key) === request) sourceRequests.delete(key);
    }
  }
  const loadSource = (key: string) => schedule(key, async () => {
    const data = await fetchSource(key);
    if (!current() || replay?.manifest === manifest && growthSources.includes(key as GrowthSource)) return;
    applySceneSource(manifest, key, data); mark(key);
    if (key === 'roads') {
      rebuildRoadLayers();
      await setLayerVisibility('road', manifest.layers.road !== false);
    }
    if (key === 'buildings') preview3d.setBuildings(data.features, manifest.sceneId);
    if (geometry.includes(key) && data.features.length) showGeometry();
    refreshDetails();
  });
  function loadSurface(group: 'forest' | 'built_area') {
    const forest = group === 'forest';
    const key = forest ? 'forestSurface' : 'builtSurface';
    const id = forest ? 'forest-surface' : 'built-area-surface';
    const spec = forest ? manifest.surfaceFields?.forest : manifest.surfaceFields?.builtArea;
    if (!spec || !needs(key)) return;
    schedule(id, async () => {
      const bitmap = await provider.image(spec.url, trace, signal);
      try {
        if (!current()) return;
        const built = token('built_area');
        const layer = new SurfaceDistanceLayer(id, bitmap, spec, 'coverage' in spec ? {
          ...forestPaint(), bufferMeters: 0, edgeMeters: spec.edgeMeters,
        } : {
          color: spec.color ?? built.fill ?? '#F1F0EB', opacity: Number(built.opacity ?? 1),
          bufferMeters: Number(spec.bufferMeters ?? (built.includeParks ? 0 : built.bufferMeters ?? 60)),
          edgeMeters: Number(spec.edgeMeters ?? built.edgeMeters ?? 0),
        });
        if (map.getLayer(id)) map.removeLayer(id);
        const before = !forest && map.getLayer('forest-surface') ? 'forest-surface' : 'poi-area';
        map.addLayer(layer, map.getLayer(before) ? before : undefined);
        if (forest) forestSurfaceLayer = layer;
        else {
          builtSurfaceLayer = layer;
          if (map.getLayer('built-area')) map.removeLayer('built-area');
        }
        if (!customLayers.includes(id)) customLayers.push(id);
        mark(key); await setLayerVisibility(group, manifest.layers[group] !== false);
        refreshDetails();
      } finally { bitmap.close(); }
    });
  }
  if (needs('forestSurface') || !manifest.surfaceFields?.forest) {
    if (map.getLayer('forest-surface')) map.removeLayer('forest-surface');
    forestSurfaceLayer = null;
    appliedSources.delete('forestSurface');
  }
  if (needs('builtSurface') || !manifest.surfaceFields?.builtArea) {
    builtAreaFill();
    void setLayerVisibility('built_area', manifest.layers.built_area !== false).catch(warn);
  }
  function loadRaster(key: 'satellite' | 'terrain') {
    const url = manifest.sources[key];
    const corners = key === 'satellite' ? manifest.satelliteCorners : manifest.terrainCorners;
    if (!url || corners?.length !== 4) {
      if (map.getLayer(key)) map.removeLayer(key);
      if (map.getSource(key + '-image')) map.removeSource(key + '-image');
      appliedSources.delete(key);
      return;
    }
    if (!needs(key)) return;
    schedule(key, async () => {
      const id = key + '-image';
      const resolvedUrl = await provider.imageUrlFor(url);
      if (!current()) return;
      const image = {url: resolvedUrl, coordinates: corners as [[number,number],[number,number],[number,number],[number,number]]};
      const source = map.getSource(id) as maplibregl.ImageSource | undefined;
      if (source) source.updateImage(image); else map.addSource(id, {type:'image', ...image});
      if (!map.getLayer(key)) {
        map.addLayer({id:key, type:'raster', source:id, paint:{'raster-fade-duration':0}}, customLayers.find(id => !!map.getLayer(id)));
        customLayers.unshift(key);
      }
      mark(key); refreshDetails();
    });
  }
  function loadLayer(layer?: string) {
    for (const key of Object.keys(manifest.sources)) {
      if (!sourceIds[key] || key === 'traffic' || !needs(key)) continue;
      if (cityTiles && (key === 'roads' || key === 'buildings')) continue;
      if (!(layer ? sourceGroups[layer] : visible)?.includes(key)) continue;
      loadSource(key);
    }
    if (layer === 'built_area' || !layer && manifest.layers.built_area !== false) loadSurface('built_area');
    if (layer === 'forest' || !layer && manifest.layers.forest !== false) loadSurface('forest');
    for (const key of ['satellite', 'terrain'] as const)
      if (key === layer || !layer && manifest.layers[key] !== false) loadRaster(key);
  }
  requestLayerSources = layer => { if (current()) loadLayer(layer); };
  loadLayer();
  if (cityTiles && manifest.sources.buildings && !sourceData.buildings) {
    void provider.json(new URL('building-categories.json', manifestUrl), undefined, signal).then(data => {
      if (current() && !vectorIndexes.has('buildings')) {
        sourceData.buildings = data;
        refreshDetails();
      }
    }).catch(warn);
  }
  if (manifest.poiAtlas && (manifest.sources.pois || manifest.sources.transitViewPois)
    || embeddedThemeSwitch && previous?.poiAtlas && !manifest.poiAtlas)
    schedule('poi-atlas', () => applySceneIcons(provider, manifest, current, signal).then(refreshDetails));
  schedule('interchange-icon', () => applyInterchangeIcon(manifest, current));
  schedule('traffic', syncTraffic);
  const presentationTasks = [...pending.values()];
  // 多个图层可共用一份几何。首屏结果决定该任务的失败是局部警告还是加载失败。
  for (const key of geometry) {
    const task = pending.get(key);
    if (task && key !== 'districts' && key !== 'zones') waiting.add(task);
  }
  const results = await Promise.race([firstGeometry, Promise.allSettled(waiting)]);
  if (!current()) return;
  if (!results) {
    for (const task of waiting) void task.catch(warn);
  } else {
    const [failed, ...others] = results.filter(result => result.status === 'rejected');
    for (const other of others) warn(other.reason);
    if (failed) {
      if (!hasMap) throw failed.reason;
      postEvent('sceneDetailError', {...identity, ...errorDetails(failed.reason)});
      return;
    }
  }
  presentedRevision = requestedRevision;
  const applied = performance.now();
  postEvent('sceneLoaded', {...identity, performance: {steps: trace.steps, completion: 'applied',
    workerCount: maplibregl.getWorkerCount(), manifestMs: manifestReady - trace.origin,
    resourcesMs: applied - manifestReady, totalMs: applied - trace.origin}});

  refreshDetails();
  void Promise.allSettled(presentationTasks).then(results => {
    if (!current() || offlineFailed) return;
    const failed = results.find(result => result.status === 'rejected');
    if (offlineStarting && failed) {
      reportError(failed.reason, {...identity, stage: 'resource'});
      return;
    }
    if (offlineStarting && status.hasAttribute('data-loading'))
      status.textContent = status.dataset.loadFinishing ?? 'Almost done…';
    const onPresented = () => {
      if (!current() || offlineFailed) return;
      if (coverMap && !browseView) {
        // The opening camera move may request a different set of visible tiles.
        browseView = browseCamera(map, manifest.world.geoBounds, outputBearing(outputRotation));
        if (searchFocus) browseView.search(true);
        else browseView.open(!interacted && !navigation.isOpen && !preview3d.enabled);
        map.once('idle', onPresented);
        map.triggerRepaint();
        return;
      }
      if (offlineStarting) {
        if (labelDirty && labelTimer) {
          window.clearTimeout(labelTimer); labelTimer = 0; labelDirty = false;
          layoutLabels();
        }
        offlineStarting = false;
        if (status.hasAttribute('data-loading')) setError('');
      }
      postEvent('scenePresentationReady', {...identity, performance: {
        completion:'idle', presentationMs: performance.now() - applied, totalMs: performance.now() - trace.origin}});
    };
    presentationListener = onPresented;
    map.once('idle', onPresented); map.triggerRepaint();
  });
}
function growthPainted(job: string, stage: number, event: string) {
  cancelGrowthPaint?.();
  const identity = {sceneId: currentSceneId, revision: currentRevision, job};
  const layerGroups = {roads: ['road'], buildings: ['building'], railway: ['railway']};
  // A disabled layer can have no tiles to draw even though its source is still preparing.
  const pending = () => growthGeometry.filter(key => {
    const source = sourceIds[key];
    const zoom = map.getZoom();
    return layerGroups[key].some(group => groups[group].some(id => {
      const layer = map.getLayer(id);
      return layer?.source === source && !layer.isHidden(zoom);
    })) && !map.isSourceLoaded(source);
  });
  const cleanup = () => {
    window.clearTimeout(timeout);
    map.off('render', check);
    cancelGrowthPaint = undefined;
  };
  const check = () => {
    if (pending().length) return;
    cleanup();
    postEvent(event, {...identity, stage});
  };
  const timeout = window.setTimeout(() => {
    const unresolved = pending();
    if (!unresolved.length) { check(); return; }
    cleanup();
    postEvent('growthError', {...identity, message: `Timed out waiting for city growth geometry: ${unresolved.join(', ')}`});
  }, 30_000);
  cancelGrowthPaint = cleanup;
  map.on('render', check);
  map.triggerRepaint();
}

function setNavigationScene(manifest: SceneManifest, stage: number): void {
  const provider = sceneProvider, source = manifest.navigation;
  navigation.setScene(stage === 100 && source?.schemaVersion === 1 && provider
    ? signal => provider.json(new URL(source.url, provider.base), undefined, signal) : null,
    manifest.navigationIncomplete);
}
function detachGrowth() {
  window.clearTimeout(scheduledSeek);
  cancelGrowthPaint?.();
  const previous = replay;
  if (!previous) return;
  replay = null;
  for (const key of growthSources) {
    if (growthGeometry.some(id => id === key)) map.removeFeatureState({source: sourceIds[key]});
    applySceneSource(previous.manifest, key, previous.present[key]);
  }
  rebuildRoadLayers();
  applyRenderStack();
  for (const [key, visible] of Object.entries(previous.userLayers)) void setLayerVisibility(key, visible);
  preview3d.setAvailable(true);
  setNavigationScene(previous.manifest, 100);
  applyContextStyling();
  previewControls.rebuild(sourceData);
}

async function installGrowth(job: string, assets: Record<string, string>, allowed: string[], stage: number) {
  const manifest = currentManifest, provider = sceneProvider;
  if (!manifest || !provider) throw new Error('City preview is unavailable');
  const generation = ++replayGeneration;
  const current = () => generation === replayGeneration && currentManifest === manifest;
  window.clearTimeout(scheduledSeek);
  if (replay?.job === job && replay.manifest === manifest) {
    seekGrowth(stage, 'growthReady'); return;
  }
  if (replay) detachGrowth();
  const present: Record<string, any> = {};
  const tracks = new Map<GrowthSource, GrowthTrack>();
  const url = assets.lines;
  const lines = replayLines?.url === url ? replayLines.data : await provider.json(new URL(url));
  if (!current()) return;
  replayLines = {url, data: lines};
  await Promise.all(growthSources.map(async key => {
    const full = sourceData[key] && appliedSources.get(key) === manifest.sourceRevisions[key]
      ? sourceData[key] : await provider.json(new URL(manifest.sources[key], provider.base));
    if (!current()) return;
    tracks.set(key, new GrowthTrack(full.features, lines[key], growthGeometry.some(id => id === key)));
    present[key] = full;
  }));
  if (!current()) return;
  replay = {manifest, job, tracks, present, allowed: new Set(allowed), userLayers: {...manifest.layers}, stage: -1};
  for (const key of growthGeometry) {
    applySceneSource(manifest, key, {type: 'FeatureCollection', features: tracks.get(key)!.geometry});
  }
  rebuildRoadLayers();
  applyRenderStack();
  seekGrowth(stage, 'growthReady');
}

function seekGrowth(stage: number, event: string | null = 'growthPresented') {
  const active = replay;
  if (!active || !Number.isInteger(stage) || stage < 0 || stage > 100) return;
  const {manifest, present, tracks, job} = active;
  const previous = active.stage;
  if (previous === stage) {
    if (event) growthPainted(job, stage, event);
    return;
  }
  active.stage = stage;
  if (stage === 100) {
    active.bounds = undefined;
    active.roadLabels = active.poiSymbols = undefined;
    poiAnchorInputs = [];
  }
  for (const key of growthSources) {
    const track = tracks.get(key)!;
    const data = stage === 100 ? present[key] : track.collectionAt(stage);
    if (growthGeometry.some(id => id === key)) {
      for (const [id, [first, end]] of track.groups) {
        const visible = first <= stage && stage < end;
        if (previous < 0 || visible !== (first <= previous && previous < end)) {
          map.setFeatureState({source: sourceIds[key], id}, {growthHidden: !visible});
        }
      }
      sourceData[key] = data;
    } else if (stage === 100) {
      applySceneSource(manifest, key, data);
    } else sourceData[key] = data;
  }
  if (previous < 0 || (previous === 100) !== (stage === 100)) {
    for (const [key, visible] of Object.entries(active.userLayers)) void setLayerVisibility(key, visible, {userChange: false});
    preview3d.setAvailable(stage === 100);
    setNavigationScene(manifest, stage);
    applyContextStyling();
  } else updateGrowthSymbols();
  if (inspectorSelectionId) clearInspectorSelection();
  setFeatureHighlight('search-selection', []);
  if (stage === 100) previewControls.rebuild(sourceData, true);
  else previewControls.deferSearch(() => ({roads: sourceData.roads, buildings: sourceData.buildings,
    pois: sourceData.pois}));
  labelLayoutKey = ''; scheduleLabels();
  if (event) growthPainted(job, stage, event);
}

async function dispatch(command: PreviewCommand): Promise<void> {
  const loadTrace = command.type === 'loadScene' ? new PreviewPerformance() : undefined;
  try {
  if (command.type === 'leaveArtwork') {
    if (artworkView.matches(command.documentEpoch, command.artworkRevision)
        || artworkView.matchesPresented(command.documentEpoch, command.artworkRevision)) artworkView.leave();
    return;
  }
  if (['beginArtwork', 'loadArtwork', 'setArtworkView', 'setArtworkTool', 'artworkObserve', 'locateArtwork', 'cancelArtworkLocate'].includes(command.type)) {
    if (presentedRevision < 0 || presentedRevision !== currentRevision || currentSceneId &&
        (command.sceneId !== currentSceneId || command.revision !== currentRevision)) return;
    if (command.type === 'beginArtwork') {
      if (replay) detachGrowth();
      if (artworkView.request(command.documentEpoch!, command.artworkRevision!)) {
        previewControls.closeInspection();
        navigation.simulation.stop();
        preview3d.setAvailable(false);
        cancelLabelLayout();
      }
    } else if (command.type === 'loadArtwork') {
      if (!command.artwork) throw new Error('Missing artwork payload');
      const artwork = command.artwork;
      const base = artwork.previewBase;
      const prepareBase = base ? async () => {
        if (base.sceneId !== currentSceneId || base.revision !== currentRevision ||
            base.layoutRevision !== artwork.revision)
          throw new Error('Artwork base belongs to another scene or revision');
        const missing = base.requiredSources.filter(source => !currentManifest?.sources[source] &&
          !(source === 'builtArea' && currentManifest?.surfaceFields?.builtArea));
        if (missing.length) throw new Error(`Artwork base sources are not ready: ${missing.join(', ')}`);
        const entering = artworkBrowseTheme === null;
        if (entering && currentTheme) artworkBrowseTheme = structuredClone(currentTheme);
        if (!artworkBrowseLayers && currentManifest) artworkBrowseLayers = {...currentManifest.layers};
        if (entering) refreshBuildingDetail();
        const changed = applyArtworkTheme(base.theme as FullTheme, entering);
        for (const layer of Object.keys(groups)) {
          if (!artworkView.matches(artwork.documentEpoch, artwork.revision)) return false;
          if (!['transit', 'metro', 'poi', 'label', 'watermark'].includes(layer) &&
              currentManifest?.layers[layer] !== base.layers.includes(layer))
            await setLayerVisibility(layer, base.layers.includes(layer));
        }
        return changed;
      } : undefined;
      await artworkView.load(command.artwork, prepareBase);
    } else if (command.type === 'setArtworkView' && artworkView.matches(command.documentEpoch, command.artworkRevision)) {
      artworkView.setView(command.observation ?? {});
    } else if (command.type === 'setArtworkTool' && artworkView.matches(command.documentEpoch, command.artworkRevision)) {
      if (selectionMode || selectionStart) clearWorldSelection();
      artworkView.setTool(command.tool!);
    } else if (command.type === 'artworkObserve' && artworkView.matches(command.documentEpoch, command.artworkRevision)) {
      artworkView.observe(command.action!);
    } else if (command.type === 'locateArtwork' && artworkView.matches(command.documentEpoch, command.artworkRevision)) {
      const bounds = command.worldBounds;
      if (!bounds || bounds.length !== 4 || !bounds.every(Number.isFinite) || bounds[0] >= bounds[2] || bounds[1] >= bounds[3])
        throw new Error('Invalid artwork closeup bounds');
      artworkView.locate(geoCorners(bounds));
    } else if (command.type === 'cancelArtworkLocate' && artworkView.matches(command.documentEpoch, command.artworkRevision)) {
      artworkView.cancelPendingLocation();
    }
    return;
  }
  if (typeof command.revision === 'number' && command.revision < currentRevision) {
    if (command.type === 'loadScene') postEvent(
      'sceneDiscarded', { sceneId: command.sceneId, revision: command.revision, outcome: 'stale' });
    return;
  }
  if (command.type !== 'loadScene' && currentSceneId && command.sceneId &&
      (command.sceneId !== currentSceneId || command.revision !== currentRevision)) return;
  if (command.type !== 'loadScene' && artworkView.active &&
      !['setUiAppearance', 'setLanguage', 'setPreviewQuality', 'setPreviewUiState',
        'applyTheme', 'setLayerVisibility', 'setLabelVisibility', 'setOutputRotation', 'setContextMode',
        'beginSelection', 'clearSelection', 'setSelection', 'setInspectorSession', 'clearObjectSelection', 'restoreObjectSelection',
        'locateObject', 'selectCatalogBuilding', 'setBuildingHighlight', 'showMapInteractionGuide'].includes(command.type)) artworkView.leave();
  if (['beginSelection', 'locateObject', 'selectCatalogBuilding'].includes(command.type)) navigation.simulation.stop();
  switch (command.type) {
    case 'setSampleCamera':
      if (QUALITY_SAMPLE && command.options) map.jumpTo(command.options);
      break;
    case 'prepareGrowth':
      try { await installGrowth(command.job!, command.assets!, command.growthLayers!, command.stage!); }
      catch (error) { postEvent('growthError', {job: command.job, sceneId: currentSceneId, revision: currentRevision, message: String(error)}); }
      break;
    case 'seekGrowth':
      if (replay?.job === command.job) {
        window.clearTimeout(scheduledSeek);
        cancelGrowthPaint?.();
        const identity = {job: command.job, sceneId: currentSceneId, revision: currentRevision};
        // AppKit can request a stage while the WKWebView is occluded by another window.
        // Coalesce seeks without waiting for a display animation frame to begin the update.
        scheduledSeek = window.setTimeout(() => {
          try { seekGrowth(command.stage!); }
          catch (error) { postEvent('growthError', {...identity, message: String(error)}); }
        }, 0);
      } else postEvent('growthError', {job: command.job, sceneId: currentSceneId,
        revision: currentRevision, message: 'City growth is no longer prepared'});
      break;
    case 'closeGrowth':
      window.clearTimeout(scheduledSeek);
      cancelGrowthPaint?.();
      ++replayGeneration;
      if (replay && replay.stage !== 100) seekGrowth(100, null);
      break;
    case 'setPreviewQuality': {
      try {
        let recoveredFields: string[] = [];
        const next = readPreviewQuality(command.quality, previewQuality, fields => { recoveredFields = fields; });
        const sizesChanged = next.textPercent !== previewQuality.textPercent || next.linePercent !== previewQuality.linePercent ||
          next.iconPercent !== previewQuality.iconPercent;
        applyPreviewQuality(map, previewQuality, next);
        previewQuality = next;
        if (sizesChanged && usesDistanceSizing() && currentTheme) applyTheme(currentTheme);
        postEvent('previewQualityApplied', {requestId: command.requestId, outcome: 'applied', quality: next, recoveredFields});
        if (recoveredFields.length) reportQualityRecovery(recoveredFields);
      } catch (error) {
        postEvent('previewQualityApplied', {requestId: command.requestId, outcome: 'error',
          message: error instanceof Error ? error.message : String(error)});
      }
      break;
    }
    case 'loadScene':
      if (!command.manifestUrl || typeof command.revision !== 'number') throw new Error('Invalid loadScene command');
      await loadScene(httpProvider(command.manifestUrl), command.revision, loadTrace, command.preserveArtwork, command.sceneId); break;
    case 'applyTheme': if (command.theme) {
      if (artworkView.active) {
        if (applyArtworkTheme(command.theme)) artworkView.refreshBase();
      } else applyTheme(command.theme);
    } break;
    case 'setUiAppearance': setUiAppearance(command.appearance); break;
    case 'setLanguage': if (command.language) await setLanguage(command.language); break;
    case 'setLayerVisibility': if (command.layer) {
      if (quickLayerState) quickLayerState[command.layer] = Boolean(command.visible);
      await setLayerVisibility(command.layer, Boolean(command.visible)); artworkView.keepOverlayLayersHidden();
    } break;
    case 'setLabelVisibility': updateLabelVisibility(command); break;
    case 'setContextMode':
      setContextMode(command.mode ?? 'map', command.options ?? {});
      artworkView.keepOverlayLayersHidden();
      break;
    case 'setOutputRotation': applyOutputRotation(command.rotation ?? 0); break;
    case 'beginSelection': artworkView.flushViewport(); preview3d.suspendSelection(); selectionMode = true; map.getCanvas().style.cursor = 'crosshair'; document.body.classList.add('selecting'); break;
    case 'clearSelection': clearWorldSelection(); break;
    case 'setSelection':
      selectedWorldBounds = command.worldBounds ?? null;
      drawWorldSelection();
      if (command.locate && selectedWorldBounds) {
        navigation.simulation.stop();
        await focusGeoBounds(geoBounds(selectedWorldBounds));
      }
      break;
    case 'setInspectorSession':
      if (inspectorSession !== command.inspectorSession) {
        objectCard?.remove(); previewControls.dismissInspectorPlace();
      }
      inspectorSession = command.inspectorSession!;
      break;
    case 'clearObjectSelection': previewControls.dismissInspectorPlace(); clearInspectorSelection(false); break;
    case 'restoreObjectSelection': restoreInspectorSelection(command.selection); break;
    case 'selectCatalogBuilding':
      restoreInspectorSelection(command.selection);
      if (command.locate) {
        objectCard?.remove();
        locateInspectorObject();
      }
      break;
    case 'setBuildingHighlight':
      (map.getSource('building-highlight') as maplibregl.GeoJSONSource | undefined)?.setData(
        command.data ?? {type: 'FeatureCollection', features: []});
      break;
    case 'locateObject': locateInspectorObject(); break;
    case 'setPreviewUiState':
      if (!EMBEDDED && typeof command.immersive === 'boolean') {
        immersive = command.immersive;
        previewControls.setImmersive(immersive);
      }
      if (command.layers) quickLayerState = {...quickLayerState, ...command.layers};
      if (command.pendingLayers) pendingQuickLayers = new Set(command.pendingLayers);
      if (command.lockedLayers) lockedQuickLayers = command.lockedLayers;
      quickSymbolLayers = command.symbolLayers;
      if (typeof command.enabled === 'boolean') quickLayersEnabled = command.enabled;
      const rotationEnabled = command.rotationEnabled ?? command.enabled;
      if (typeof rotationEnabled === 'boolean') previewControls.setRotationAvailability(rotationEnabled);
      updateQuickLayers();
      previewControls.setGuideAvailable(command.guideAvailable !== false); break;
    case 'showMapInteractionGuide': previewControls.showGuide(true); break;
    case 'dispose': stopDetail?.(); ++loadGeneration; sceneRequests.abort(); artworkView.dispose(); releaseTraffic(); previewControls.dispose(); navigation.dispose(); terrain.clear(); trees.clear(); cancelLabelLayout(); map.remove(); break;
  }
} catch (error) {
  const identity = {sceneId: command.sceneId, revision: command.revision, stage: command.type};
  if (command.type === 'loadArtwork' && command.artwork) {
    postEvent('artworkFailed', {...identity, documentEpoch: command.artwork.documentEpoch,
      artworkRevision: command.artwork.revision, ...errorDetails(error)});
  } else reportError(error, identity, command.type === 'loadScene');
} }
window.cslPreview = { dispatch };
if (import.meta.env.VITE_CSLMM_NATIVE_CHECKS === '1') {
  window.__CSL_NATIVE_CAMERA__ = () => ({...preview3d.snapshot(), moving: map.isMoving(), extrusion: !!map.getLayer(BUILDINGS_3D),
    zoom:map.getZoom(), center:map.getCenter().toArray(), visible:map.getBounds().toArray(),
    limit:map.getMaxBounds()?.toArray(), quality:previewQuality});
}
window.chrome?.webview?.addEventListener('message', event => { const command = typeof event.data === 'string' ? JSON.parse(event.data) : event.data;
  void dispatch(command as PreviewCommand); });
function clearWorldSelection(report = true): void {
  selectedWorldBounds = null; selectionStart = null; selectionMode = false;
  selection.style.display = 'none'; map.dragPan.enable();
  map.getCanvas().style.cursor = ''; document.body.classList.remove('selecting');
  preview3d.restoreSelection();
  if (report) postEvent('selectionCleared');
}
function drawWorldSelection(): void {
  if (!selectedWorldBounds || selectionStart) return;
  const points = geoCorners(selectedWorldBounds).map(point => artworkView.project(point));
  const left = Math.min(...points.map(p => p.x)), top = Math.min(...points.map(p => p.y));
  Object.assign(selection.style, {display: 'block', left: `${left}px`, top: `${top}px`,
    width: `${Math.max(...points.map(p => p.x))-left}px`, height: `${Math.max(...points.map(p => p.y))-top}px`});
}
map.on('move', drawWorldSelection);
map.on('resize', drawWorldSelection);
map.getCanvas().addEventListener('mousedown', event => {
  if (!selectionMode || event.button !== 0) return;
  event.preventDefault(); map.dragPan.disable(); selectedWorldBounds = null;
  selectionStart = {x:event.clientX, y:event.clientY};
  Object.assign(selection.style, {display:'block',left:`${event.clientX}px`,top:`${event.clientY}px`,width:'0',height:'0'});
});
window.addEventListener('mousemove', event => {
  if (!selectionStart) return;
  Object.assign(selection.style, {left:`${Math.min(selectionStart.x,event.clientX)}px`,top:`${Math.min(selectionStart.y,event.clientY)}px`,
    width:`${Math.abs(event.clientX-selectionStart.x)}px`,height:`${Math.abs(event.clientY-selectionStart.y)}px`});
});
window.addEventListener('mouseup', event => {
  if (!selectionStart || event.button !== 0) return;
  const rect = map.getCanvas().getBoundingClientRect();
  if (Math.abs(event.clientX-selectionStart.x)<3 || Math.abs(event.clientY-selectionStart.y)<3) { clearWorldSelection(); return; }
  const points = [[selectionStart.x,selectionStart.y],[selectionStart.x,event.clientY],
    [event.clientX,event.clientY],[event.clientX,selectionStart.y]].map(([x,y]) => map.unproject([
      Math.max(0,Math.min(rect.width,x-rect.left)),Math.max(0,Math.min(rect.height,y-rect.top))])).map(p => fromGeo(p.toArray()));
  const world = currentManifest?.world.bounds ?? [-8640,-8640,8640,8640];
  const bounds: [number,number,number,number] = [
    Math.max(world[0],Math.min(...points.map(p=>p[0]))),
    Math.max(world[1],Math.min(...points.map(p=>p[2]))),
    Math.min(world[2],Math.max(...points.map(p=>p[0]))),
    Math.min(world[3],Math.max(...points.map(p=>p[2])))];
  selectionStart = null; selectionMode = false; suppressNextClick = true;
  map.dragPan.enable(); map.getCanvas().style.cursor = ''; document.body.classList.remove('selecting');
  if (!bounds.every(Number.isFinite) || bounds[2]-bounds[0]<=1e-6 || bounds[3]-bounds[1]<=1e-6) { clearWorldSelection(); return; }
  selectedWorldBounds = bounds; preview3d.restoreSelection(); drawWorldSelection(); postEvent('selectionChanged',{bounds});
});
window.addEventListener('keydown', event => {
  if (event.key === 'Escape' && !event.defaultPrevented && (selectionMode || selectionStart)) {
    clearWorldSelection(); event.preventDefault();
  }
});
window.addEventListener('blur', () => { if (selectionStart) clearWorldSelection(); });
map.on('click', event => {
  if (QUALITY_SAMPLE) return;
  if (suppressNextClick) { suppressNextClick = false; return; }
  if (selectionMode || selectionStart) return;
  if (navigation.handleClick(event)) return;
  pickObjectAt(event.point);
});
map.on('mousemove', event => {
  if (selectionMode || preview3d.dragging || navigation.selectingPoint) return;
  hoverPoint = {x: event.point.x, y: event.point.y};
  if (hoverFrame) return;
  hoverFrame = requestAnimationFrame(() => {
    hoverFrame = 0;
    if (!selectionMode && !preview3d.dragging && !navigation.selectingPoint && hoverPoint) {
      const feature = featureAt(hoverPoint);
      if (feature !== undefined) map.getCanvas().style.cursor = feature ? 'pointer' : '';
    }
  });
});
map.getCanvas().addEventListener('pointerup', () => {
  if (navigation.selectingPoint && !preview3d.dragging) map.getCanvas().style.cursor = 'crosshair';
});
map.getCanvas().addEventListener('mouseleave', () => {
  if (hoverFrame) cancelAnimationFrame(hoverFrame);
  hoverFrame = 0;
  hoverPoint = null;
  if (!selectionMode && !preview3d.dragging && !navigation.selectingPoint) map.getCanvas().style.cursor = '';
});
window.addEventListener('keydown', event => {
  if (event.key !== 'Escape' || event.defaultPrevented || selectionStart) return;
  if (artworkView.active) {
    event.preventDefault();
    if (!event.repeat) artworkView.requestLeave();
    return;
  }
  if (inspectorSelectionId) { clearInspectorSelection(); event.preventDefault(); }
  else if (immersive) {
    if (!event.repeat) { event.preventDefault(); postEvent('exitImmersive'); }
  } else clearInspectorSelection();
});
async function loadOfflineBoot(boot: ResolvedOfflineBoot): Promise<void> {
  const baseManifest = boot.manifest;
  const revision = baseManifest.revision;
  currentRevision = Math.max(currentRevision, revision);
  outputRotation = ((Number(baseManifest.rotation) || 0) % 360 + 360) % 360;
  const pairedDark = boot.kind === 'chunked' ? boot.meta.pairedTheme?.dark : boot.payload.pairedTheme?.dark;
  const hasPaired = pairedDark !== undefined;
  let alternate = hasPaired && pairedDark === prefersDark();
  const provider = (useAlternate: boolean, rev: number, layers: Record<string, boolean>) => {
    if (boot.kind === 'chunked') {
      const target = useAlternate && boot.meta.pairedTheme ? boot.meta.pairedTheme : boot.meta;
      const manifest = {...target.manifest, revision: rev, layers: {...layers}};
      return chunkedProvider(boot.meta, boot.transport, useAlternate, manifest);
    }
    const variant = useAlternate ? boot.payload.pairedTheme : undefined;
    const manifest = {...(variant ?? boot.payload).manifest, revision: rev, layers: {...layers}};
    return embeddedProvider({...boot.payload, manifest}, variant);
  };
  const initialLayers = browsing ? {...baseManifest.layers, ...presetLayers('standard', baseManifest)} : baseManifest.layers;
  if (browsing && baseManifest.view?.mode === 'transit') initialLayers.transit = true;
  map.setBearing(outputBearing(outputRotation));
  await loadScene(provider(alternate, revision, initialLayers), revision);
  if (!hasPaired) return;
  let switching = false;
  observeMapAppearance(async () => {
    if (switching) return;
    switching = true;
    try {
      while (alternate !== (pairedDark === prefersDark())) {
        const next = currentRevision + 1;
        await loadScene(provider(!alternate, next, currentManifest!.layers), next, undefined, false, '', true);
        alternate = !alternate;
      }
    } catch (error) {
      reportError(error, undefined, false);
    } finally {
      switching = false;
    }
  });
}

function reportQualityRecovery(fields: string[]): void {
  postEvent('renderError', {stage: 'previewQuality', fatal: false, severity: 'info',
    message: i18n.t('preview_quality_restored'), details: JSON.stringify({fields, quality: previewQuality})});
}
map.once('load', () => {
  mapStarted = true;
  if (EMBEDDED && offlineBoot) {
    if (status.hasAttribute('data-loading'))
      status.textContent = status.dataset.loadPreparing ?? 'Preparing the map…';
    void loadOfflineBoot(offlineBoot).catch(error => reportError(error));
  } else {
    setError('');
    postEvent('ready');
    if (initialQualityRecovery.length) reportQualityRecovery(initialQualityRecovery);
    initialQualityRecovery = [];
  }
});
// Hand the same map to the local iOS host before the embedded scene starts.
if (EMBEDDED) window.__cmmObserve?.(map);
