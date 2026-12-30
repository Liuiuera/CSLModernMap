import * as maplibregl from 'maplibre-gl';
import type {GeoJSONSource, Map as MapLibreMap, MapMouseEvent} from 'maplibre-gl';
import {isAndroid, isIos} from '../ui-appearance';
import {i18n} from '../i18n';
import {distanceLabel, durationLabel, navElement, renderTransitItinerary, text, transitChoice} from './route-details';
import {transitModeOptions} from '../transit-mode-options';
import {inspectLineDirections, type LineDirection} from './line-inspection';
import {controlIcon, setButtonContent, type ControlIcon} from '../control-icons';
import {RoutingClient} from './client';
import {cumulative, fromGeo, geo, pointAt} from './geometry';
import {RoutingError} from './types';
import {NavigationSimulation} from './simulation';
import {routePadding} from './viewport';
import {revealRoutes} from './route-reveal';
import {maneuverIcons} from './maneuver-icons';
import type {Preview3D} from '../preview-3d';
import {canSimplify, renderRouteFeatures, routeStrokeFeatures} from './route-stroke';
import {addRouteLayers, markProgress, routeLayerIds, selectableLayers, addDrivingLayers, removeDrivingLayers,
  drivingSource, showDrivingRoute, refreshRoadWidths, type NavigationRoadStyle} from './route-layers';
import {transitGeometry, type DrivingGeometry} from './route-geometry';
import type {DrivingCandidate, DrivingPreferences, DrivingProfile, Edge, Endpoint, NavigationPackage, RouteResult, RoutingProfile, XYZ} from './types';
import {navigationPlace, searchGroups, type Candidate, type SearchFeature} from '../preview-search';
import {compareCandidates} from './candidates';
import {queryRenderedFeatures} from '../rendered-features';
import type {TransitCandidate, TransitPreference} from './types';
import './ui.css';

const drivingPreferenceKeys = ['avoidHighways', 'preferHighways', 'preferMainRoads', 'avoidCongestion'] as const;
const actionIcons: Record<string, ControlIcon> = {
  title: 'route', close: 'x', drivingMode: 'car', transit: 'bus', start: 'map-pin', end: 'flag',
  transitOptions: 'adjustments', cancel: 'x', retry: 'refresh', fit: 'zoom-scan',
  backRoutes: 'arrow-back-up', preferences: 'adjustments',
  avoidHighways: 'check', preferHighways: 'check', preferMainRoads: 'check', avoidCongestion: 'check',
  swap: 'swap', clearRoute: 'trash',
};
export {ROUTE_STOP_LAYER} from './route-layers';
const profileKeys = {'car-balanced': 'balanced', 'car-shortest': 'shortest', 'car-fastest': 'fastest', transit: 'transit'} as const;

export class NavigationControl {
  readonly simulation: NavigationSimulation;
  private routeStrokes: GeoJSON.Feature[] = [];
  private routeFeatures: GeoJSON.Feature[] = [];
  private renderZoom = -1;
  private progressMeters: number | null = null;
  private completedStrokes = 0;
  private routeArrows: GeoJSON.Feature[] = [];
  private completedArrows = 0;
  private readonly root = navElement('section', 'control');
  private readonly toggle: HTMLButtonElement;
  private readonly panel = navElement('div', 'panel');
  private readonly tray = isIos || isAndroid ? navElement('div', 'tray') : null;
  private panelOpened: () => void = () => {};
  onNavigationOpened: () => void = () => {};
  onRideSegmentsOnlyChanged: (route: RouteResult | null, stations: NavigationPackage['stationObjects']) => void = () => {};
  private readonly message = navElement('div', 'status');
  private readonly incompleteNotice = navElement('div', 'export-notice');
  private readonly summary = navElement('div', 'routes');
  private readonly steps = document.createElement('ol');
  private readonly modes = navElement('div', 'modes');
  private drivingPreferences: DrivingPreferences = {};
  private readonly drivingPreferenceButtons: ReadonlyMap<keyof DrivingPreferences, HTMLButtonElement>;
  private readonly preferences = navElement('div', 'driving-preferences');
  private readonly preferencesButton = this.button('preferences', () => this.setPreferencesOpen(this.preferences.hidden));
  private readonly modeOptions = navElement('div', 'transit-options');
  private readonly modeOptionsButton = this.button('transitOptions', () => this.setTransitOptionsOpen(this.modeOptions.hidden), 'transit-filter');
  private readonly excludedModes = new Set<string>();
  private readonly rideSegmentsOnly = document.createElement('input');
  private readonly rideSegmentsLabel = navElement('label', 'ride-segments');
  private profile: RoutingProfile = 'car-balanced';
  private drivingRoutes: DrivingCandidate[] = [];
  private baseFeatures: GeoJSON.Feature[] = [];
  private prepared: DrivingGeometry[] = [];
  private styleRevision = 0;
  private stopReveal?: () => void;
  private get drivingGeometry(): DrivingGeometry | undefined {
    return this.prepared.find(route => route.profile === this.profile);
  }
  private transitRoutes: TransitCandidate[] = [];
  private selectedCandidateId: string | null = null;
  private readonly sortSelect = navElement('select', 'route-sorting');
  private readonly sortControl = navElement('label', 'sort-control');
  private transitSort: TransitPreference = 'balanced';
  private drivingSort: DrivingProfile = 'car-balanced';
  private noPath = false;
  private readonly search = navElement('div', 'search');
  private pending: 'preparing' | 'computing' | 'drawing' | null = null;
  private get busy(): boolean { return this.pending !== null; }
  private setPending(stage: NavigationControl['pending']): void {
    this.placeInputs.origin.disabled = this.placeInputs.destination.disabled = stage === 'preparing';
    this.search.inert = this.modes.inert = stage === 'preparing';
    this.pending = stage;
    this.summary.setAttribute('aria-busy', String(this.busy));
    this.message.classList.toggle('is-busy', this.busy);
    this.message.textContent = stage ? text(stage) : '';
  }
  private readonly routeDetails = navElement('details', 'steps');
  private readonly resultActions = navElement('div', 'actions');
  private readonly cancelButton = this.button('cancel', () => this.cancel(), 'cancel');
  private readonly clearButton = this.button('clearRoute', () => this.clearRoute(), 'clear');
  private readonly retryButton = this.button('retry', () => void this.query());
  private readonly placeInputs = {origin: document.createElement('input'), destination: document.createElement('input')};
  private readonly startButton = this.endpointInput('origin');
  private readonly endButton = this.endpointInput('destination');
  private readonly placeResults = navElement('div', 'place-results');
  private readonly morePlaces: HTMLButtonElement;
  private placeLimit = 0;
  private searchCandidates: Candidate[] = [];
  private placeMatches: Candidate[] = [];
  private focusedPlace = -1;
  private composing = false;
  private locatePlace: (feature: SearchFeature) => void = () => {};
  private readonly transitDetails = navElement('section', 'transit-details');
  private readonly transitSteps = navElement('ol', 'itinerary');
  private readonly transitSummary = navElement('h2', 'transit-summary');
  private readonly fitButton = this.button('fit', () => this.fitRoute(), 'fit');
  private readonly backButton = this.button('backRoutes', () => this.showTransitDetails(false), 'back');
  private detailsOpen = false;
  private listScroll = 0;
  private selectedLeg: number | null = null;
  private origin: Endpoint | null = null;
  private destination: Endpoint | null = null;
  private get result(): RouteResult | null {
    return this.profile === 'transit'
      ? this.transitRoutes.find(route => route.candidateId === this.selectedCandidateId) ?? null
      : this.drivingRoutes.find(({route}) => route.costProfile === this.profile)?.route ?? null;
  }
  private client: RoutingClient | null = null;
  private loading: Promise<RoutingClient> | null = null;
  private loader: ((signal: AbortSignal) => Promise<NavigationPackage>) | null = null;
  private loadAbort = new AbortController();
  private epoch = 0;
  private operation = 0;
  private rematching?: number;
  private picking: 'origin' | 'destination' | null = null;
  private marks: maplibregl.Marker[] = [];
  private popup: maplibregl.Popup | null = null;
  private routePopup: maplibregl.Popup | null = null;
  private routeCard: HTMLElement | null = null;
  private longPress = 0;
  private previewTimer = 0;
  private readonly languageChanged = () => this.translate();
  private readonly keydown = (event: KeyboardEvent) => {
    if (event.key === 'Escape' && !event.defaultPrevented && this.handleBack(true)) event.preventDefault();
  };

  constructor(private readonly map: MapLibreMap,
    private readonly selectionActive: () => boolean,
    private readonly placeAt: (point: {x: number; y: number}) => Endpoint['place'],
    private readonly roadStyle: NavigationRoadStyle, private readonly preview3d: Preview3D) {
    this.toggle = this.button('title', () => {
      if (this.simulation.active) { this.simulation.stop(); return; }
      if (!this.panel.hidden) { this.hidePanel(); return; }
      this.showPanel(); this.popup?.remove();
      this.onNavigationOpened(); this.activateMissingEndpoint();
      if (!this.client?.initialized) {
        this.setPending('preparing');
        this.cancelButton.hidden = false;
        void this.withClient(async (client, current) => {
          await client.initialize();
          if (!current()) return;
          this.setPending(null);
          this.cancelButton.hidden = !this.origin && !this.destination;
        });
      }
      this.syncRouteOptions();
    });
    this.root.hidden = this.toggle.hidden = true;
    this.panel.id = 'navigation-panel';
    this.toggle.setAttribute('aria-controls', this.panel.id);
    this.setPanelOpen(false);
    const heading = navElement('div', 'heading');
    const close = this.button('close', () => { this.hidePanel(); this.toggle.focus(); }, 'close');
    const headingActions = navElement('div', 'heading-actions');
    this.sortSelect.dataset.navigationLabel = 'transitSort';
    this.sortControl.append(controlIcon('sort'), this.sortSelect);
    this.sortSelect.addEventListener('change', () => {
      if (this.profile === 'transit') this.transitSort = this.sortSelect.value as TransitPreference;
      else this.drivingSort = this.sortSelect.value as DrivingProfile;
      this.renderCards();
    });
    headingActions.append(this.fitButton, this.backButton, this.clearButton, close);
    heading.append(this.transitSummary, headingActions);
    for (const mode of ['drivingMode', 'transit'] as const) {
      const button = this.button(mode, () => void this.setMode(mode === 'transit'));
      button.dataset.mode = mode; this.modes.append(button);
    }
    this.modeOptions.id = 'navigation-transit-options';
    this.modeOptions.hidden = true;
    this.modeOptionsButton.setAttribute('aria-controls', this.modeOptions.id);
    this.modeOptionsButton.setAttribute('aria-expanded', 'false');
    this.preferences.id = 'navigation-driving-preferences';
    this.preferencesButton.classList.add('navigation-preferences-toggle');
    this.preferencesButton.setAttribute('aria-controls', this.preferences.id);
    this.preferencesButton.append(controlIcon('chevron-down'));
    this.setPreferencesOpen(false);
    this.drivingPreferenceButtons = new Map(drivingPreferenceKeys.map(key => {
      const button = this.button(key, () => this.toggleDrivingPreference(key));
      button.classList.add('navigation-preference-chip');
      this.preferences.append(button);
      return [key, button];
    }));
    const tools = navElement('div', 'tools');
    tools.append(this.preferencesButton, this.modeOptionsButton, this.sortControl);
    const endpointButtons = navElement('div', 'endpoints');
    const swap = this.button('swap', () => void this.rematchEndpoints(this.profile, [this.destination, this.origin]), 'swap');
    endpointButtons.append(this.startButton, this.endButton, swap);
    this.cancelButton.hidden = true;
    this.retryButton.hidden = true;
    this.message.setAttribute('role', 'status'); this.message.setAttribute('aria-live', 'polite');
    this.incompleteNotice.setAttribute('role', 'status');
    this.incompleteNotice.dataset.navigationKey = 'incompleteExport';
    this.incompleteNotice.hidden = true;
    this.placeResults.id = 'navigation-place-results';
    this.placeResults.setAttribute('role', 'listbox'); this.placeResults.hidden = true;
    this.morePlaces = this.button('morePlaces', () => {
      if (!this.picking) return;
      const key = this.picking, previous = this.placeLimit;
      this.appendPlacePage(); this.focusedPlace = previous; this.markPlaceFocus(key);
      this.placeInputs[key].focus();
    });
    this.morePlaces.className = 'navigation-more-places'; this.morePlaces.hidden = true;
    this.summary.setAttribute('role', 'group');
    this.message.setAttribute('role', 'status');
    const stepsTitle = document.createElement('summary'); stepsTitle.dataset.navigationKey = 'routeDetails';
    this.routeDetails.append(stepsTitle, this.steps); this.routeDetails.hidden = true;
    this.panelSize.observe(this.panel);
    this.panelSize.observe(endpointButtons);
    this.panelSize.observe(map.getContainer());
    this.transitDetails.hidden = true;
    this.transitDetails.tabIndex = -1;
    this.transitDetails.append(this.transitSteps);
    this.resultActions.hidden = true;
    this.simulation = new NavigationSimulation(map, this.root, meters => this.drawProgress(meters), preview3d);
    if (!this.tray) {
      this.resultActions.append(this.button('fit', () => this.fitRoute()), this.simulation.startButton);
    }
    const setupActions = navElement('div', 'setup-actions');
    setupActions.append(this.message, this.cancelButton, this.retryButton);
    this.rideSegmentsOnly.type = 'checkbox';
    this.rideSegmentsOnly.addEventListener('change', () => this.updateDetailView());
    const caption = document.createElement('span'); caption.dataset.navigationKey = 'hideOtherTransitLines';
    this.rideSegmentsLabel.append(this.rideSegmentsOnly, caption);
    const search = this.search;
    search.append(endpointButtons, this.placeResults, this.morePlaces);
    this.root.append(search);
    this.panel.append(heading, this.modes, tools, this.preferences, this.modeOptions, setupActions,
      this.rideSegmentsLabel, this.summary, this.transitDetails, this.resultActions, this.routeDetails);
    for (const name of ['click', 'dblclick', 'pointerdown', 'touchstart'] as const)
      this.panel.addEventListener(name, event => event.stopPropagation());
    this.root.prepend(this.toggle);
    heading.after(this.incompleteNotice);
    const tray = this.tray;
    if (tray) {
      const grip = document.createElement('button');
      grip.type = 'button';
      grip.className = 'route-grip';
      grip.dataset.navigationLabel = 'title';
      grip.setAttribute('aria-controls', this.panel.id);
      grip.setAttribute('aria-expanded', 'true');
      grip.addEventListener('click', () => {
        tray.scrollTo({top: tray.scrollTop > 1 ? 0 : this.panel.offsetTop});
      });
      tray.addEventListener('scroll', () => {
        const expanded = String(tray.scrollTop > 1);
        if (grip.getAttribute('aria-expanded') !== expanded) grip.setAttribute('aria-expanded', expanded);
      }, {passive: true});
      this.panel.prepend(grip);
      tray.append(this.panel);
      this.root.append(tray);
    } else this.root.append(this.panel);
    document.body.append(this.root);
    this.translate(); i18n.on('languageChanged', this.languageChanged);
    window.addEventListener('keydown', this.keydown);
    map.on('contextmenu', event => { if (!this.selectionActive() && this.loader) { event.preventDefault(); this.menu(event.lngLat); } });
    map.on('touchstart', event => {
      if (event.points.length !== 1 || this.selectionActive() || !this.loader) return;
      this.longPress = window.setTimeout(() => this.menu(event.lngLat), 650);
    });
    for (const name of ['touchmove', 'touchend', 'touchcancel', 'dragstart'] as const)
      map.on(name, () => window.clearTimeout(this.longPress));
    map.on('zoomend', () => {
      const source = map.getSource('navigation') as GeoJSONSource | undefined;
      if (source && this.routeFeatures.length && this.renderZoom !== Math.floor(map.getZoom()))
        source.setData(this.renderCollection());
    });
  }

  private button(key: string, action: () => void, name?: string): HTMLButtonElement {
    const button = document.createElement('button'); button.type = 'button';
    button.dataset.navigationKey = key;
    if (name) {
      button.className = 'navigation-' + name;
      button.dataset.navigationLabel = key;
    }
    if (actionIcons[key]) setButtonContent(button, text(key), actionIcons[key]); else button.textContent = text(key);
    button.addEventListener('click', action); return button;
  }

  private endpointInput(key: 'origin' | 'destination'): HTMLElement {
    const row = navElement('div', 'endpoint');
    const label = navElement('label', 'endpoint-label');
    label.dataset.navigationLabel = key; label.htmlFor = `navigation-${key}`;
    label.append(controlIcon(key === 'origin' ? 'map-pin' : 'flag'));
    const input = this.placeInputs[key]; input.id = label.htmlFor; input.type = 'text'; input.autocomplete = 'off'; input.className = 'navigation-endpoint-name';
    input.dataset.navigationLabel = key;
    input.setAttribute('role', 'combobox'); input.setAttribute('aria-autocomplete', 'list');
    input.setAttribute('aria-controls', 'navigation-place-results'); input.setAttribute('aria-expanded', 'false');
    input.addEventListener('focus', () => { if (this.picking !== key) this.begin(key); input.select(); });
    input.addEventListener('pointerdown', () => { if (this.picking !== key) this.begin(key); });
    row.addEventListener('click', event => {
      if (event.target !== input) input.focus();
    });
    input.addEventListener('compositionstart', () => { this.composing = true; });
    input.addEventListener('compositionend', () => { this.composing = false; this.searchPlaces(key); });
    input.addEventListener('input', () => {
      this.invalidate(); this.startPicking(key);
      this.cancelButton.hidden = false;
      this.renderCards();
      this.searchPlaces(key);
    });
    input.addEventListener('keydown', event => {
      if (event.isComposing || this.composing || event.keyCode === 229) return;
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); this.cancel(); return; }
      if (event.key === 'Enter') {
        event.preventDefault();
        if (this.focusedPlace >= 0) this.submitPlace(this.placeMatches[this.focusedPlace]);
      }
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault();
        if (this.placeResults.hidden) this.searchPlaces(key);
        if (!this.placeLimit) return;
        this.focusedPlace = this.focusedPlace < 0 ? event.key === 'ArrowDown' ? 0 : this.placeLimit-1
          : (this.focusedPlace+(event.key === 'ArrowDown' ? 1 : -1)+this.placeLimit)%this.placeLimit;
        this.markPlaceFocus(key);
      }
    });
    row.append(label, input); return row;
  }

  setSearchCandidates(candidates: Candidate[], locate: (feature: SearchFeature) => void): void {
    this.searchCandidates = candidates; this.locatePlace = locate;
    if (this.picking && (!this.placeResults.hidden || document.activeElement === this.placeInputs[this.picking])) this.searchPlaces(this.picking);
  }

  private closePlaces(): void {
    this.placeMatches = []; this.placeLimit = 0; this.focusedPlace = -1; this.placeResults.replaceChildren(); this.placeResults.hidden = true;
    this.morePlaces.hidden = true;
    for (const input of Object.values(this.placeInputs)) {
      input.setAttribute('aria-expanded', 'false'); input.removeAttribute('aria-activedescendant');
    }
  }

  private searchPlaces(key: 'origin' | 'destination'): void {
    const query = this.placeInputs[key].value;
    this.closePlaces();
    if (!query.trim()) { this.message.textContent = text(key === 'origin' ? 'pickOrigin' : 'pickDestination'); return; }
    this.placeMatches = searchGroups(this.searchCandidates, query).flatMap(group => group.items);
    this.appendPlacePage();
    this.placeResults.hidden = !this.placeMatches.length;
    this.placeInputs[key].setAttribute('aria-expanded', String(!this.placeResults.hidden));
    this.message.textContent = text(this.placeMatches.length ? key === 'origin' ? 'pickOrigin' : 'pickDestination' : 'noPlaces');
  }

  private appendPlacePage(): void {
    const start = this.placeLimit;
    this.placeLimit = Math.min(this.placeMatches.length, start + 8);
    this.morePlaces.hidden = this.placeLimit === this.placeMatches.length;
    for (let index = start; index < this.placeLimit; index++) {
      const candidate = this.placeMatches[index];
      const option = document.createElement('div'); option.setAttribute('role', 'option'); option.setAttribute('aria-selected', 'false');
      option.id = `navigation-place-${index}`;
      option.setAttribute('aria-posinset', String(index+1)); option.setAttribute('aria-setsize', String(this.placeMatches.length));
      const props = candidate.feature.properties;
      const kind = props.geometryRole === 'station' || props.sourceKind === 'stop' || props.stationId
        ? text('station') : i18n.t(`search_group_${candidate.kind}`);
      option.textContent = `${candidate.name} · ${candidate.categoryName || kind}${candidate.context ? ` · ${candidate.context}` : ''}`;
      option.addEventListener('pointerdown', event => event.preventDefault());
      option.addEventListener('click', () => this.submitPlace(candidate)); this.placeResults.append(option);
    }
  }

  private markPlaceFocus(key: 'origin' | 'destination'): void {
    [...this.placeResults.children].forEach((option, index) => {
      option.setAttribute('aria-selected', String(index === this.focusedPlace));
      if (index === this.focusedPlace) {
        this.placeInputs[key].setAttribute('aria-activedescendant', option.id);
        option.scrollIntoView({block: 'nearest'});
      }
    });
  }

  private submitPlace(candidate: Candidate): void {
    if (this.picking) this.placeInputs[this.picking].blur();
    const feature = candidate.feature, geometry = feature.geometry;
    let anchor = feature.properties.navigationAnchor as number[] | undefined;
    let context = candidate.kind === 'road' ? 'roadReference' : candidate.kind === 'building' ? 'buildingReference' : 'areaReference';
    if (geometry.type === 'Point') { anchor = geometry.coordinates; context = ''; }
    else if (!anchor && geometry.type === 'LineString') {
      const points = geometry.coordinates.map(fromGeo);
      anchor = geo(pointAt(points, cumulative(points), .5)); context = 'roadReference';
    }
    this.closePlaces();
    if (!anchor) { this.invalidate(); this.locatePlace(feature); this.message.textContent = text('mapPointRequired'); return; }
    void this.choose(fromGeo(anchor), {...navigationPlace(candidate), context: context || undefined});
  }

  private activateMissingEndpoint(): void {
    if (!this.origin) this.begin('origin'); else if (!this.destination) this.begin('destination');
  }

  mount(container: HTMLElement, opened: () => void): void {
    container.append(this.root); this.panelOpened = opened;
  }

  private expandTray(): void {
    this.tray?.scrollTo({top: this.panel.offsetTop, behavior: 'instant'});
  }

  private setPanelOpen(open: boolean): void {
    this.panel.hidden = !open;
    if (open) this.expandTray();
    this.toggle.setAttribute('aria-expanded', String(open));
  }

  private showPanel(): void {
    if (!this.panel.hidden) return;
    this.setPanelOpen(true);
    this.preview3d.setRouting(true);
    this.panelOpened();
  }

  hidePanel(): void {
    this.setPreferencesOpen(false); this.setTransitOptionsOpen(false);
    if (this.panel.hidden) { this.cancel(); return; }
    this.setPanelOpen(false); this.clearRoute();
    this.preview3d.setRouting(false);
  }

  private setTransitOptions(edges: readonly Edge[]): void {
    const modes = new Set<string>();
    for (const edge of edges) if (edge.mode === 'RIDE' && edge.transitKind) modes.add(edge.transitKind);
    this.modeOptions.replaceChildren(...transitModeOptions(modes, this.excludedModes, (mode, checked) => {
      if (checked) this.excludedModes.delete(mode);
      else this.excludedModes.add(mode);
      this.syncRouteOptions();
      this.replan();
    }));
  }

  private setTransitOptionsOpen(open: boolean): void {
    this.modeOptions.hidden = !open;
    this.modeOptionsButton.setAttribute('aria-expanded', String(open));
  }

  private setPreferencesOpen(open: boolean): void {
    this.preferences.hidden = !open;
    this.preferencesButton.setAttribute('aria-expanded', String(open));
  }

  private toggleDrivingPreference(key: keyof DrivingPreferences): void {
    const enabled = !this.drivingPreferences[key];
    const preferences = {...this.drivingPreferences, [key]: enabled};
    if (enabled && key === 'preferHighways') {
      preferences.avoidHighways = preferences.preferMainRoads = false;
    } else if (enabled && (key === 'avoidHighways' || key === 'preferMainRoads')) {
      preferences.preferHighways = false;
    }
    const {avoidHighways} = this.drivingPreferences;
    this.setDrivingPreferences(preferences);
    // 只有禁用高速会改变可选道路。正在匹配时，结束后的查询会使用最新偏好。
    if (avoidHighways !== this.drivingPreferences.avoidHighways) void this.rematchEndpoints();
    else this.replan();
  }

  private replan(): void {
    if (!this.picking && this.rematching !== this.operation) void this.query();
  }

  private setDrivingPreferences(preferences: DrivingPreferences): void {
    const data = this.client?.data;
    const softModel = data?.costModel?.id === 'car-balanced-v1' && !!data.costModel.drivingPreferences;
    const roadLevels = softModel && data.capabilities.roadLevels === 'available';
    const supported = {
      avoidHighways: data?.capabilities.avoidHighways === 'available' && data.capabilities.roadLevels !== 'missing'
        && !!data.costModel?.nonHighwayLevels?.length,
      preferHighways: roadLevels,
      preferMainRoads: roadLevels,
      avoidCongestion: softModel && data.capabilities.directionalTraffic === 'available',
    };
    const active: DrivingPreferences = {};
    for (const [key, button] of this.drivingPreferenceButtons) {
      const pressed = supported[key] && preferences[key] === true;
      if (pressed) active[key] = true;
      button.disabled = !supported[key];
      button.setAttribute('aria-pressed', String(pressed));
      button.title = button.disabled ? text(key === 'avoidCongestion' ? 'congestionUnavailable' : 'roadPreferencesUnavailable') : '';
    }
    this.drivingPreferences = active;
    this.preferencesButton.classList.toggle('is-active', Object.keys(active).length > 0);
  }

  private syncRouteOptions(): void {
    const driving = !this.panel.hidden && this.profile !== 'transit' && !this.detailsOpen;
    this.preferencesButton.hidden = !driving;
    if (!driving) this.setPreferencesOpen(false);
    const visible = !this.panel.hidden && this.profile === 'transit' && !this.detailsOpen && this.modeOptions.childElementCount > 0;
    this.modeOptionsButton.hidden = !visible;
    this.modeOptionsButton.classList.toggle('is-filtered', this.excludedModes.size > 0);
    if (!visible) this.setTransitOptionsOpen(false);
  }

  get selectingPoint(): boolean { return this.picking !== null; }
  get isOpen(): boolean { return !this.panel.hidden; }
  handleBack(keyboard = false): boolean {
    if (this.popup?.isOpen()) this.popup.remove();
    else if (this.simulation.active) {
      if (!this.simulation.closeSettings()) this.simulation.stop();
    } else if (!this.isOpen) return false;
    else if (!this.placeResults.hidden) {
      this.placeInputs.origin.blur(); this.placeInputs.destination.blur();
      this.cancel();
    } else if (!this.modeOptions.hidden) {
      this.setTransitOptionsOpen(false);
      if (keyboard) this.modeOptionsButton.focus();
    } else if (!this.preferences.hidden) {
      this.setPreferencesOpen(false);
      if (keyboard) this.preferencesButton.focus();
    } else if (this.detailsOpen) this.showTransitDetails(false);
    else if (this.routeDetails.open) this.routeDetails.open = false;
    else if (this.busy || (keyboard && this.picking)) this.cancel();
    else {
      this.hidePanel();
      if (keyboard) this.toggle.focus();
    }
    return true;
  }

  get available(): boolean { return this.loader !== null; }

  async lineDirections(lineId: string): Promise<LineDirection[]> {
    if (!this.loader) return [];
    const {data} = await this.ensureClient();
    return data.transit ? inspectLineDirections(data.transit, lineId) : [];
  }

  choosePlace(side: 'origin' | 'destination', position: XYZ, place: Endpoint['place']): void {
    this.begin(side); void this.choose(position, place, true);
  }
  setDestination(location: maplibregl.LngLat, place: Endpoint['place']): void {
    this.begin('destination');
    this.onNavigationOpened();
    void this.choose(fromGeo(location.toArray()), place);
  }


  private translate(): void {
    // The tray can host the same trigger outside the navigation section.
    setButtonContent(this.toggle, text('title'), actionIcons.title);
    for (const element of this.root.querySelectorAll<HTMLElement>('[data-navigation-key]:not([data-navigation-key="title"])')) {
      const key = element.dataset.navigationKey!;
      if (element instanceof HTMLButtonElement && actionIcons[key]) setButtonContent(element, text(key), actionIcons[key]);
      else element.textContent = text(key);
    }
    this.preferencesButton.setAttribute('aria-label', text('preferences'));
    this.modeOptionsButton.setAttribute('aria-label', text('transitOptions'));
    this.root.setAttribute('aria-label', text('title'));
    for (const element of this.root.querySelectorAll<HTMLElement>('[data-navigation-label]')) element.setAttribute('aria-label', text(element.dataset.navigationLabel!));
    for (const button of this.panel.querySelectorAll<HTMLButtonElement>('button[data-navigation-label]')) button.title = button.getAttribute('aria-label')!;
    this.setDrivingPreferences(this.drivingPreferences);
    this.renderEndpoints(); this.renderCards(); this.displayResult();
    if (this.pending) this.message.textContent = text(this.pending);
    if (this.picking && (!this.placeResults.hidden || document.activeElement === this.placeInputs[this.picking]) && !this.composing) this.searchPlaces(this.picking);
  }

  setScene(loader: ((signal: AbortSignal) => Promise<NavigationPackage>) | null, incomplete = false): void {
    this.loader = loader; this.root.hidden = this.toggle.hidden = loader === null;
    this.incompleteNotice.hidden = !incomplete;
  }

  // 路网可跨操作共用，异步返回的选点和路线只能更新发起它们的操作。
  private async withClient(task: (client: RoutingClient, current: () => boolean) => Promise<void>): Promise<void> {
    const operation = this.operation;
    const current = () => operation === this.operation;
    try {
      const client = await this.ensureClient();
      if (current()) await task(client, current);
    } catch (error) { this.fail(error, operation); }
  }

  clear(): void {
    this.setPanelOpen(false); this.clearRoute();
    this.preview3d.setRouting(false);
    this.client?.stop();
    this.client = null; this.loading = null; this.loader = null; this.epoch++;
    this.loadAbort.abort(); this.loadAbort = new AbortController();
    this.excludedModes.clear();
    this.setDrivingPreferences({});
    this.modeOptions.replaceChildren();
    this.root.hidden = this.toggle.hidden = true;
    this.profile = 'car-balanced';
    this.syncRouteOptions();
    if (this.map.getSource(drivingSource)) removeDrivingLayers(this.map);
    for (const id of routeLayerIds) if (this.map.getLayer(id)) this.map.removeLayer(id);
    if (this.map.getSource('navigation')) this.map.removeSource('navigation');
  }

  dispose(): void {
    this.panelSize.disconnect();
    this.clear(); this.simulation.dispose(); this.toggle.remove(); this.root.remove(); i18n.off('languageChanged', this.languageChanged);
    window.removeEventListener('keydown', this.keydown); window.clearTimeout(this.longPress);
  }

  private clearRoute(): void {
    this.rideSegmentsOnly.checked = false;
    this.rematching = undefined;
    this.origin = this.destination = null;
    this.finishPicking(); this.resetResults(); this.draw();
    if (!this.panel.hidden) this.activateMissingEndpoint();
  }

  private invalidate(): void {
    this.finishReveal();
    this.operation++;
    window.clearTimeout(this.previewTimer);
    this.client?.cancel();
    this.setPending(null);
  }

  private finishPicking(): void {
    this.invalidate();
    this.picking = null;
    this.cancelButton.hidden = true;
    this.closePlaces(); this.popup?.remove();
    this.map.getCanvas().style.cursor = '';
    this.message.replaceChildren();
  }

  private cancel(): void {
    this.finishPicking();
    this.retryButton.hidden = !this.origin || !this.destination || this.result !== null;
    for (const marker of this.marks) {
      const value = marker.getElement().classList.contains('origin') ? this.origin : this.destination;
      if (value) marker.setLngLat(geo(value.position));
    }
    this.renderEndpoints(); this.renderCards(); this.displayResult();
  }

  private begin(endpoint: 'origin' | 'destination'): void {
    this.simulation.stop();
    this.cancel(); this.showPanel();
    this.routePopup?.remove();
    this.startPicking(endpoint);
    this.updateDetailView();
    this.cancelButton.hidden = !this.origin && !this.destination;
  }

  private startPicking(endpoint: 'origin' | 'destination'): void {
    this.picking = endpoint;
    this.selectedLeg = null; this.detailsOpen = false;
    this.startButton.setAttribute('aria-pressed', String(endpoint === 'origin'));
    this.endButton.setAttribute('aria-pressed', String(endpoint === 'destination'));
    this.map.getCanvas().style.cursor = 'crosshair';
    this.retryButton.hidden = true;
  }

  handleClick(event: MapMouseEvent): boolean {
    if (this.pending === 'preparing') return true;
    if (this.selectionActive()) return false;
    if (this.picking) {
      void this.choose(fromGeo(event.lngLat.toArray()), this.placeAt(event.point)); return true;
    }
    if (this.profile === 'transit' || this.simulation.active || !this.result) return false;
    const hits = queryRenderedFeatures(this.map, selectableLayers(this.profile), [
      [event.point.x-5, event.point.y-5], [event.point.x+5, event.point.y+5],
    ]);
    if (hits === null) return true;
    const hit = hits.find(feature => feature.properties.routeProfile);
    if (!hit) return false;
    this.selectDrivingProfile(hit.properties.routeProfile as RoutingProfile);
    return true;
  }

  private selectDrivingProfile(profile: RoutingProfile): void {
    if (this.profile === profile) return;
    this.finishReveal();
    this.simulation.stop(); this.popup?.remove();
    this.profile = profile; this.selectedLeg = null;
    this.revealDrivingRoute(this.drivingGeometry!);
    this.renderCards(); this.displayResult();
  }

  private menu(location: maplibregl.LngLat): void {
    this.popup?.remove();
    const content = navElement('div', 'actions');
    for (const endpoint of ['origin', 'destination'] as const) content.append(this.button(endpoint === 'origin' ? 'start' : 'end', () => {
      this.begin(endpoint); void this.choose(fromGeo(location.toArray()), this.placeAt(this.map.project(location)));
    }));
    content.append(this.button('close', () => this.popup?.remove()));
    this.popup = new maplibregl.Popup({closeButton: false}).setLngLat(location).setDOMContent(content).addTo(this.map);
  }

  private async ensureClient(): Promise<RoutingClient> {
    if (this.client) return this.client;
    if (!this.loader) throw new RoutingError('DATA_INCOMPLETE');
    const epoch = this.epoch;
    return this.loading ??= this.loader(this.loadAbort.signal).then(data => {
      if (epoch !== this.epoch) throw new RoutingError('CANCELLED');
      if (this.profile === 'car-balanced' && data.costModel?.id !== 'car-balanced-v1') this.profile = 'car-shortest';
      this.client = new RoutingClient(data, epoch);
      this.setDrivingPreferences(this.drivingPreferences);
      this.setTransitOptions(data.transit?.edges ?? []);
      this.syncRouteOptions();
      return this.client;
    }).finally(() => { if (epoch === this.epoch) this.loading = null; });
  }

  private setMode(transit: boolean): void {
    if (transit !== (this.profile === 'transit')) void this.rematchEndpoints(transit ? 'transit' : 'car-balanced');
  }

  private get snapPreferences(): DrivingPreferences {
    return this.profile === 'transit' ? {} : this.drivingPreferences;
  }

  private async rematchEndpoints(profile = this.profile,
    endpoints: (Omit<Endpoint, 'snap'> | null)[] = [this.origin, this.destination]): Promise<void> {
    this.finishPicking();
    const operation = this.operation;
    if (this.origin || this.destination) this.rematching = operation;
    this.profile = profile;
    this.resetResults(); this.draw();
    const snapped: [Endpoint | null, Endpoint | null] = [null, null];
    let failure: unknown;
    try {
      const client = await this.ensureClient();
      if (operation !== this.operation) return;
      if (profile === 'car-balanced' && client.data.costModel?.id !== 'car-balanced-v1') this.profile = 'car-shortest';
      for (const [index, endpoint] of endpoints.entries()) {
        if (!endpoint) continue;
        try {
          const [snap] = await client.snap(endpoint.position, this.profile, endpoint.place?.target, this.snapPreferences);
          snapped[index] = {...endpoint, snap};
        } catch (error) {
          if (!(error instanceof RoutingError) || !['SNAP_NOT_FOUND', 'EXCLUDED_ROAD_ENDPOINT'].includes(error.code)) throw error;
        }
        if (operation !== this.operation) return;
      }
    } catch (error) {
      if (operation !== this.operation) return;
      failure = error;
    }
    this.rematching = undefined;
    [this.origin, this.destination] = snapped;
    if (!failure && this.origin && this.destination) return this.query();
    this.renderEndpoints(); this.draw();
    if (failure) this.fail(failure, operation);
    else this.activateMissingEndpoint();
  }

  private fail(error: unknown, operation: number): void {
    if (operation !== this.operation || (error instanceof RoutingError && error.code === 'CANCELLED')) return;
    if (this.busy) this.noPath = error instanceof RoutingError && error.code === 'NO_PATH';
    this.setPending(null); this.cancelButton.hidden = !this.picking;
    this.retryButton.hidden = !this.origin || !this.destination || this.result !== null;
    this.renderCards();
    this.message.textContent = text(error instanceof RoutingError ? error.code : 'WORKER_FAILED');
  }

  private choose(position: XYZ, place?: Endpoint['place'], fromStation = false): Promise<void> {
    const endpoint = this.picking ?? (this.origin ? 'destination' : 'origin');
    // 切换路网期间改点，保留另一个点的坐标，丢弃旧路网的匹配结果。
    if (this.rematching !== undefined) {
      this.placeInputs[endpoint].blur();
      const point = {position, place};
      return this.rematchEndpoints(this.profile, endpoint === 'origin' ? [point, this.destination] : [this.origin, point]);
    }
    this.invalidate();
    this.closePlaces(); this.message.textContent = text('preparing'); this.cancelButton.hidden = false;
    return this.withClient(async (client, current) => {
      if (fromStation && !this.origin && !this.destination && client.data.transit) this.profile = 'transit';
      const [snap] = await client.snap(position, this.profile, place?.target, this.snapPreferences);
      if (!current()) return;
      this[endpoint] = {position, snap, place};
      this.placeInputs[endpoint].blur();
      if (this.origin && this.destination) return this.query();
      this.finishPicking();
      this.resetResults(); this.draw(); this.activateMissingEndpoint();
    });
  }

  private async query(): Promise<void> {
    if (!this.origin || !this.destination) return;
    if (this.rematching !== undefined) return this.rematchEndpoints();
    const origin = this.origin.snap, destination = this.destination.snap;
    this.finishPicking();
    this.resetResults(true); this.cancelButton.hidden = false;
    this.draw();
    return this.withClient(async (client, current) => {
      const profile = this.profile;
      if (profile === 'transit') {
        const candidates = await client.candidates(origin, destination, [...this.excludedModes]);
        if (!current()) return;
        this.transitRoutes = candidates;
        this.selectedCandidateId = candidates[0]?.candidateId ?? null;
      } else {
        const candidates = await client.drivingCandidates(origin, destination, this.drivingPreferences);
        if (!current()) return;
        this.setPending('drawing');
        this.fitGeometry(candidates.flatMap(({route}) => route.geometry));
        const prepared = await this.prepareRoutes(client, candidates, current);
        if (!prepared) return;
        this.prepared = prepared;
        this.drivingRoutes = candidates;
        this.profile = (candidates.find(({profiles}) => profiles.includes(profile)) ?? candidates[0]).route.costProfile;
      }
      this.setPending(null); this.cancelButton.hidden = true;
      this.retryButton.hidden = this.result !== null;
      const geometry = this.drivingGeometry;
      if (geometry) this.revealDrivingRoute(geometry);
      this.renderCards(); this.displayResult();
      this.expandTray();
      if (!geometry) {
        this.draw();
        if (this.result) this.fitRoute();
        else this.message.textContent = text('NO_PATH');
      }
    });
  }

  private revealDrivingRoute(geometry: DrivingGeometry): void {
    if (this.result!.distanceM <= 0 || matchMedia('(prefers-reduced-motion: reduce)').matches) {
      showDrivingRoute(this.map, geometry.profile);
      return;
    }
    showDrivingRoute(this.map, null);
    this.stopReveal = revealRoutes(this.map, this.prepared, geometry, () => this.showPrepared());
  }

  private showPrepared(): void {
    this.stopReveal = undefined;
    showDrivingRoute(this.map, this.drivingGeometry!.profile);
    this.updateRoutePopup();
  }

  private finishReveal(): void {
    if (!this.stopReveal) return;
    this.stopReveal();
    this.showPrepared();
  }

  private async prepareRoutes(client: RoutingClient, candidates: DrivingCandidate[], current: () => boolean) {
    while (current()) {
      const revision = this.styleRevision;
      const prepared = await client.prepareDrivingRoutes(candidates, this.roadStyle);
      if (!current()) return;
      if (revision !== this.styleRevision) continue;
      const source = this.map.getSource(drivingSource) as GeoJSONSource | undefined;
      const data: GeoJSON.FeatureCollection = {
        type: 'FeatureCollection', features: prepared.flatMap(({strokes, overview, arrows}) => strokes.concat(overview, arrows)),
      };
      if (!source) addDrivingLayers(this.map, this.roadStyle, data);
      const live = source ?? this.map.getSource<GeoJSONSource>(drivingSource)!;
      // MapLibre 的 setData 在加载失败时也会完成，实际错误由数据源事件报告。
      let failed = false;
      const failure = live.on('error', () => { failed = true; this.map.triggerRepaint(); });
      try {
        if (source) await source.setData(data);
        if (!current()) return;
        // 数据源更新后还需等当前视口的路线瓦片就绪。
        this.map.triggerRepaint();
        do {
          await this.map.once('render');
          if (!current()) return;
          if (failed) throw new RoutingError('WORKER_FAILED');
        } while (!this.map.isSourceLoaded(drivingSource));
      } finally { failure.unsubscribe(); }
      if (revision === this.styleRevision) return prepared;
    }
  }

  private resetResults(busy = false): void {
    this.finishReveal();
    if (this.prepared.length) {
      showDrivingRoute(this.map, null);
      if (!busy) (this.map.getSource(drivingSource) as GeoJSONSource).setData({type: 'FeatureCollection', features: []});
      this.prepared = [];
    }
    this.routeDetails.open = false;
    this.detailsOpen = false; this.selectedLeg = null;
    this.transitRoutes = []; this.selectedCandidateId = null; this.transitSort = 'balanced';
    this.drivingRoutes = []; this.drivingSort = 'car-balanced'; this.noPath = false; this.setPending(busy ? 'computing' : null);
    this.retryButton.hidden = true; this.routeDetails.open = false;
    this.renderEndpoints(); this.renderCards(); this.displayResult();
  }

  private renderEndpoints(): void {
    for (const [key, button] of [['origin', this.startButton], ['destination', this.endButton]] as const) {
      const endpoint = this[key];
      const name = endpoint ? endpoint.place?.name || endpoint.snap.name || text('unnamed') : '';
      const input = this.placeInputs[key]; input.placeholder = text(key); input.title = text('placePlaceholder');
      if (this.picking !== key || document.activeElement !== input) input.value = name;
      button.setAttribute('aria-pressed', String(this.picking === key));
    }
  }

  private renderCards(): void {
    const isTransit = this.profile === 'transit';
    const hasRecommended = this.client?.data.costModel?.id === 'car-balanced-v1';
    const drivingSort = this.drivingSort === 'car-balanced' && !hasRecommended ? 'car-shortest' : this.drivingSort;
    const sortOptions = isTransit
      ? [['balanced', 'fastest'],
        ['less-walking', 'lessWalking'], ['fewer-transfers', 'fewerTransfers']]
      : [...(hasRecommended ? [['car-balanced', 'balanced']] : []), ['car-fastest', 'fastest'], ['car-shortest', 'shortest']];
    this.sortSelect.replaceChildren(...sortOptions.map(([value, key]) => new Option(text(key), value)));
    this.sortSelect.value = isTransit ? this.transitSort : drivingSort;
    this.sortSelect.title = text('transitSort') + ' · ' + this.sortSelect.selectedOptions[0].textContent;
    this.clearButton.hidden = !this.origin && !this.destination;
    this.routeCard = null; this.routePopup?.remove();
    this.summary.setAttribute('aria-label', text(isTransit ? 'transit' : 'driving'));
    for (const button of this.modes.querySelectorAll<HTMLButtonElement>('button[data-mode]'))
      button.setAttribute('aria-pressed', String((button.dataset.mode === 'transit') === isTransit));
    this.summary.replaceChildren();
    this.updateDetailView();
    if (this.busy || (isTransit ? !this.transitRoutes.length : !this.drivingRoutes.length && !this.noPath)) return;
    const orderedDriving = [...this.drivingRoutes];
    if (drivingSort === 'car-fastest') orderedDriving.sort(({route: a}, {route: b}) =>
      a.durationSeconds-b.durationSeconds || a.distanceM-b.distanceM);
    if (drivingSort === 'car-shortest') orderedDriving.sort(({route: a}, {route: b}) =>
      a.distanceM-b.distanceM || a.durationSeconds-b.durationSeconds);
    const entries: Array<{profile: RoutingProfile; driving?: DrivingCandidate; candidate?: TransitCandidate}> = isTransit
      ? this.transitRoutes.length
        ? [...this.transitRoutes].sort((a, b) => compareCandidates(a, b, this.transitSort)).map(candidate => ({profile: 'transit', candidate}))
        : [{profile: 'transit'}]
      : orderedDriving.length
        ? orderedDriving.map(driving => ({profile: driving.route.costProfile, driving}))
        : [{profile: 'car-balanced'}, {profile: 'car-shortest'}];
    for (const {profile, driving, candidate} of entries) {
      if (profile === 'car-balanced' && this.client && !hasRecommended) continue;
      const card = navElement('button', isTransit ? 'route-card' : 'route-option');
      card.type = 'button';
      card.classList.toggle('transit', isTransit);
      card.dataset.profile = profile;
      card.setAttribute('aria-pressed', String(candidate ? candidate.candidateId === this.selectedCandidateId : profile === this.profile));
      card.disabled = !candidate && !driving;
      const label = navElement('span', 'route-label', (driving?.profiles ?? [profile]).map(key => text(profileKeys[key])).join(' · '));
      label.prepend(controlIcon(isTransit ? 'bus' : 'car'));
      card.append(label);
      if (candidate) {
        label.hidden = true;
        const {row, details} = transitChoice(card, candidate, this.transitRoutes, this.client!.data.transit!);
        card.addEventListener('click', () => {
          this.selectTransitCandidate(candidate.candidateId);
          this.summary.querySelector<HTMLButtonElement>(`.navigation-route-card[data-candidate-id="${candidate.candidateId}"]`)?.focus({preventScroll: true});
        });
        details.addEventListener('click', () => {
          this.selectTransitCandidate(candidate.candidateId); this.showTransitDetails(true);
        });
        this.summary.append(row);
        continue;
      }
      const result = driving?.route;
      const duration = navElement('span', 'duration', result ? durationLabel(result.durationSeconds) : text('NO_PATH'));
      duration.classList.toggle('has-estimate', !!result);
      card.append(duration);
      if (result) {
        const roads = result.roadNames;
        const via = roads.length ? text('via') + ' ' + roads.slice(0, 2).join(' · ') + (roads.length > 2 ? '…' : '') : text('unnamed');
        card.append(navElement('span', 'distance', distanceLabel(result.distanceM)), navElement('span', 'via', via));
        card.classList.add('navigation-route-card');
        if (profile === this.profile) {
          this.routeCard = navElement('div', 'map-card');
          this.routeCard.dataset.routeProfile = profile;
          this.routeCard.setAttribute('aria-label', text('routeDetails'));
          this.routeCard.append(label.cloneNode(true), duration.cloneNode(true));
        }
      }
      card.addEventListener('click', () => {
        this.selectDrivingProfile(profile);
        this.summary.querySelector<HTMLButtonElement>(`[data-profile="${profile}"]`)?.focus();
      });
      if (this.tray && result && profile === this.profile) {
        const row = navElement('div', 'chosen-drive');
        row.append(card, this.simulation.startButton);
        this.summary.append(row);
      } else this.summary.append(card);
    }
    this.updateRoutePopup();
  }

  private updateRoutePopup(progress: number | null = this.progressMeters): void {
    if (this.stopReveal || !this.routeCard || !this.result || this.picking || progress !== null) {
      this.routePopup?.remove(); return;
    }
    this.routePopup ??= new maplibregl.Popup({closeButton: false, closeOnClick: false,
      focusAfterOpen: false, anchor: 'bottom', offset: 14, maxWidth: '240px', className: 'navigation-route-popup'});
    const points = this.result.geometry;
    this.routePopup.setLngLat(geo(pointAt(points, cumulative(points), .5)))
      .setDOMContent(this.routeCard).addTo(this.map);
  }

  private selectTransitCandidate(id: string): void {
    if (this.picking) this.cancel();
    if (this.selectedCandidateId === id) return;
    this.simulation.stop(); this.selectedCandidateId = id; this.selectedLeg = null;
    this.renderCards(); this.draw(); this.displayResult();
  }

  private updateDetailView(): void {
    const result = this.result;
    this.transitDetails.hidden = !this.detailsOpen || this.profile !== 'transit' || !result;
    this.syncRouteOptions();
    this.summary.hidden = !this.transitDetails.hidden;
    this.sortControl.hidden = !this.transitDetails.hidden || (this.profile === 'transit' ? this.transitRoutes : this.drivingRoutes).length < 2;
    this.transitSummary.hidden = this.backButton.hidden = this.transitDetails.hidden;
    this.rideSegmentsLabel.hidden = result?.costProfile !== 'transit';
    this.fitButton.hidden = this.tray ? !result : this.rideSegmentsLabel.hidden;
    this.onRideSegmentsOnlyChanged(!this.rideSegmentsLabel.hidden && this.rideSegmentsOnly.checked ? result : null,
      this.client?.data.transit?.stationObjects);
    this.panel.classList.toggle('navigation-details-open', !this.transitDetails.hidden);
  }

  private showTransitDetails(open: boolean): void {
    if (open) this.listScroll = this.panel.scrollTop;
    this.detailsOpen = open;
    this.updateDetailView();
    this.displayResult();
    this.expandTray();
    if (open) { this.panel.scrollTop = 0; this.backButton.focus({preventScroll: true}); }
    else {
      this.panel.scrollTop = this.listScroll;
      this.summary.querySelector<HTMLButtonElement>(`.navigation-open-details[data-candidate-id="${this.selectedCandidateId}"]`)?.focus({preventScroll: true});
    }
  }

  // 从模拟导航返回时会重新显示相同的面板，保留已经恢复的地图视角。
  private routeInsets?: ReturnType<typeof routePadding>;

  private readonly panelSize = new ResizeObserver(entries => {
    if (!this.result || !this.panel.getClientRects().length || this.simulation.active || this.selectedLeg !== null) return;
    if (entries.some(entry => entry.target === this.map.getContainer())) { this.fitRoute(); return; }
    const padding = routePadding(this.map, this.startButton.parentElement!, this.panel);
    if (padding && this.routeInsets && padding.left === this.routeInsets.left &&
        padding.right === this.routeInsets.right && padding.top === this.routeInsets.top &&
        padding.bottom === this.routeInsets.bottom) return;
    if (this.stopReveal) this.fitGeometry(this.drivingRoutes.flatMap(({route}) => route.geometry));
    else this.fitRoute();
  });

  private fitRoute(): void {
    if (!this.result || this.picking || this.panel.hidden || this.simulation.active) return;
    this.fitGeometry(this.result.geometry);
  }

  private fitGeometry(points: XYZ[]): void {
    const padding = routePadding(this.map, this.startButton.parentElement!, this.panel);
    if (!padding) return;
    this.routeInsets = padding;
    this.preview3d.setMode('flat');
    const bounds = new maplibregl.LngLatBounds(); points.forEach(p => bounds.extend(geo(p)));
    this.map.fitBounds(bounds, {padding,
      maxZoom: 18, bearing: this.map.getBearing(), duration: 300});
  }

  private displayResult(): void {
    this.steps.replaceChildren();
    this.transitSteps.replaceChildren();
    const result = this.result;
    this.resultActions.hidden = this.routeDetails.hidden = !result || result.costProfile === 'transit';
    this.simulation.setRoute(result);
    if (result) this.message.replaceChildren();
    if (result?.legs) {
      if (this.detailsOpen) renderTransitItinerary(result, this.client!.data.transit!, {
        origin: this.origin, destination: this.destination, summary: this.transitSummary, steps: this.transitSteps,
        selectedLeg: this.selectedLeg, selectLeg: (index, points) => {
          this.selectedLeg = index;
          if (points.length) this.fitGeometry(points);
        },
      });
      return;
    }
    for (const step of result?.maneuvers ?? []) {
      const item = document.createElement('li');
      const caption = document.createElement('span');
      caption.textContent = step.kind === 'arrive' ? text('arrive')
        : `${text(step.kind)}${step.kind === 'uTurn' ? ' · ' : ' '}${step.roadName || text('unnamed')} · ${distanceLabel(step.distanceM)}`;
      item.append(controlIcon(maneuverIcons[step.kind]), caption);
      this.steps.append(item);
    }
  }

  private renderCollection(features = this.routeFeatures): GeoJSON.FeatureCollection {
    // 两点线段没有可简化的中间点，缩放时无需重新写入整个图层。
    this.routeFeatures = features.some(canSimplify) ? features : [];
    this.renderZoom = Math.floor(this.map.getZoom());
    return {type: 'FeatureCollection', features: this.routeFeatures.length ? renderRouteFeatures(features, this.renderZoom) : features};
  }

  private draw(): void {
    for (const marker of this.marks) marker.remove(); this.marks = [];
    const features = this.result?.costProfile === 'transit'
      ? transitGeometry(this.client!.data, this.result, this.roadStyle.properties) : [];
    for (const endpoint of ['origin', 'destination'] as const) {
      const value = this[endpoint]; if (!value) continue;
      if (value.place) features.push({type: 'Feature', properties: {mode: 'BUILDING', color: endpoint === 'origin' ? '#0067c0' : '#c52a3a'}, geometry: value.place.geometry});
      const element = document.createElement('button'); element.type = 'button'; element.className = `navigation-pin ${endpoint}`;
      setButtonContent(element, text(endpoint), endpoint === 'origin' ? 'map-pin' : 'flag');
      element.setAttribute('aria-label', text(endpoint === 'origin' ? 'start' : 'end'));
      const marker = new maplibregl.Marker({element, draggable: true}).setLngLat(geo(value.position)).addTo(this.map);
      marker.on('dragstart', () => { this.finishPicking(); this.resetResults();
        const source = this.map.getSource('navigation') as GeoJSONSource | undefined; source?.setData(this.renderCollection([])); });
      marker.on('drag', () => {
        window.clearTimeout(this.previewTimer);
        this.previewTimer = window.setTimeout(() => {
          const position = fromGeo(marker.getLngLat().toArray());
          void this.withClient(async (client, current) => {
            const [snap] = await client.snap(position, this.profile, undefined, this.snapPreferences);
            if (!current()) return;
            const source = this.map.getSource('navigation') as GeoJSONSource | undefined;
            source?.setData(this.renderCollection([{type: 'Feature', properties: {mode: 'ACCESS'},
              geometry: {type: 'LineString', coordinates: [geo(position), geo(snap.position)]}}]));
          });
        }, 150);
      });
      marker.on('dragend', () => {
        const point = marker.getLngLat(); this.picking = endpoint;
        void this.choose(fromGeo(point.toArray()), this.placeAt(this.map.project(point)));
      });
      this.marks.push(marker);
      features.push({type: 'Feature', properties: {mode: 'ACCESS'}, geometry: {type: 'LineString', coordinates: [geo(value.position), geo(value.snap.position)]}});
    }
    this.baseFeatures = features;
    this.writeRoute(features);
    this.simulation.refreshBuildings();
  }

  private writeRoute(features: GeoJSON.Feature[]): void {
    const collection = this.renderCollection(features);
    const source = this.map.getSource('navigation') as GeoJSONSource | undefined;
    if (source) { this.map.removeFeatureState({source: 'navigation'}); source.setData(collection); }
    else {
      if (!this.loader) return;
      // 短线段参与进度着色，不能由瓦片简化按长度过滤。
      this.map.addSource('navigation', {type: 'geojson', data: collection, tolerance: 0});
      addRouteLayers(this.map, this.roadStyle);
    }
  }

  // 模拟分段在 worker 中异步切片。切换前保留规划路线，避免首帧断线。
  private readonly simulationReady = () => {
    if (!this.map.isSourceLoaded('navigation')) return;
    this.map.off('render', this.simulationReady);
    showDrivingRoute(this.map, null);
  };

  private drawProgress(meters: number | null): void {
    if (this.progressMeters === meters) return;
    this.finishReveal();
    const starting = this.progressMeters === null;
    this.progressMeters = meters;
    if (meters === null) {
      this.map.off('render', this.simulationReady);
      this.routeStrokes = this.routeArrows = [];
      this.writeRoute(this.baseFeatures);
      if (this.drivingGeometry) showDrivingRoute(this.map, this.drivingGeometry.profile);
      this.updateRoutePopup();
      return;
    }
    if (starting) {
      this.map.on('render', this.simulationReady);
      this.updateRoutePopup();
      this.prepareSimulation(this.drivingGeometry!);
    }
    this.markSimulationProgress(meters);
  }

  private markSimulationProgress(meters: number): void {
    this.completedArrows = markProgress(this.map, this.routeArrows, 'passedAt', this.completedArrows, meters);
    this.completedStrokes = markProgress(this.map, this.routeStrokes, 'routeEnd', this.completedStrokes, meters);
  }

  private prepareSimulation(route: DrivingGeometry): void {
    this.completedStrokes = this.completedArrows = 0;
    this.routeStrokes = routeStrokeFeatures(route.parts, 2);
    this.routeStrokes.forEach((stroke, id) => stroke.id = id);
    this.routeArrows = route.arrows;
    this.writeRoute(this.baseFeatures.concat(this.routeStrokes, this.routeArrows));
    this.simulation.setRouteStrokes(this.routeStrokes);
  }

  refreshStyle(): void {
    this.styleRevision++;
    refreshRoadWidths(this.map, this.roadStyle);
    if (this.profile === 'transit' && this.result) this.draw();
    else this.simulation.refreshBuildings();
    if (!this.drivingRoutes.length) return;
    const candidates = this.drivingRoutes, revision = this.styleRevision;
    void this.withClient(async (client, current) => {
      const prepared = await this.prepareRoutes(client, candidates,
        () => current() && this.drivingRoutes === candidates && this.styleRevision === revision);
      if (!prepared) return;
      this.prepared = prepared;
      if (this.progressMeters !== null) {
        this.prepareSimulation(this.drivingGeometry!);
        this.markSimulationProgress(this.progressMeters);
      }
    });
  }
}
