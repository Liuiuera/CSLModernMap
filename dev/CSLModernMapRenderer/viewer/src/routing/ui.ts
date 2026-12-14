import * as maplibregl from 'maplibre-gl';
import type {ExpressionSpecification, GeoJSONSource, Map as MapLibreMap, MapMouseEvent} from 'maplibre-gl';
import {i18n} from '../i18n';
import {spaceMixedText} from '../text-spacing';
import {timelineRow, walkingIcon} from '../transit-timeline';
import {transitModeOptions} from '../transit-mode-options';
import {WALK_SECONDS_PER_METER} from './journey-timing';
import {waitSeconds} from './line-timing';
import {lineCapsule} from '../transit-line-label';
import {inspectLineDirections, type LineDirection} from './line-inspection';
import {stationStopIds} from '../poi-anchors';
import {controlIcon, setButtonContent, type ControlIcon} from '../control-icons';
import {RoutingClient} from './client';
import {cumulative, geo, slice} from './geometry';
import {RoutingError} from './types';
import {completedRouteColor, missingRouteTrafficColor, trafficColor} from '../traffic-paint';
import {NavigationSimulation} from './simulation';
import {maneuverIcons} from './maneuver-icons';
import type {Preview3D} from '../preview-3d';
import {renderRouteFeatures, routeStrokeFeatures, type RouteStroke} from './route-stroke';
import {arrowOutlineWidth, turnArrowFeatures} from './turn-arrows';
import type {DrivingCandidate, DrivingPreferences, DrivingProfile, Edge, Endpoint, NavigationPackage, RouteResult, RoutingProfile, TransitLeg, XYZ} from './types';
import {searchGroups, type Candidate, type SearchFeature} from '../preview-search';
import {pointAt} from './geometry';
import {compareCandidates} from './candidates';
import {queryRenderedFeatures} from '../rendered-features';
import type {TransitCandidate, TransitPreference} from './types';
import './ui.css';

const currentRouteColor: ExpressionSpecification = ['case',
  ['boolean', ['feature-state', 'completed'], false], completedRouteColor,
  ['interpolate', ['linear'], ['get', 'trafficBlend'],
    0, trafficColor(['get', 'congestion'], missingRouteTrafficColor),
    1, trafficColor(['get', 'trafficNeighbor'], missingRouteTrafficColor)]];
// 混入浅底色而不是降低透明度，重叠的分段不会因此加深。
const alternativeRouteColor: ExpressionSpecification = ['interpolate', ['linear'], .55,
  0, '#E5E9EE', 1, currentRouteColor];

const text = (key: string, values: Record<string, string | number> = {}): string => i18n.t(`navigation_${key}`, values);
const drivingPreferenceKeys = ['avoidHighways', 'preferHighways', 'preferMainRoads', 'avoidCongestion'] as const;
const actionIcons: Record<string, ControlIcon> = {
  title: 'route', close: 'x', drivingMode: 'car', transit: 'bus', start: 'map-pin', end: 'flag',
  transitOptions: 'adjustments', cancel: 'x', retry: 'refresh', fit: 'zoom-scan',
  backRoutes: 'arrow-back-up', preferences: 'adjustments',
  avoidHighways: 'check', preferHighways: 'check', preferMainRoads: 'check', avoidCongestion: 'check',
  swap: 'swap', clearRoute: 'trash',
};
export const ROUTE_STOP_LAYER = 'navigation-stops';
const lineIds = ['navigation-casing', 'navigation-road', 'navigation-access', 'navigation-building', 'navigation-building-outline', 'navigation-transit', 'navigation-walk', 'navigation-schematic', ROUTE_STOP_LAYER, 'navigation-turn-fill', 'navigation-turn-outline', 'navigation-alternative-casing', 'navigation-alternative-road'];
const LONG_TRANSFER_METERS = 800;
const profileKeys = {'car-balanced': 'balanced', 'car-shortest': 'shortest', 'car-fastest': 'fastest', transit: 'transit'} as const;
const distanceLabel = (meters: number) => meters >= 1000 ? `${(meters/1000).toFixed(2)} km` : `${Math.round(meters)} m`;
const durationLabel = (seconds: number): string => {
  if (seconds === 0) return text('durationZero');
  if (seconds < 60) return text('durationUnderMinute');
  const minutes = Math.ceil(seconds/60);
  return minutes < 60 ? text('durationMinutes', {minutes})
    : text('durationHours', {hours: Math.floor(minutes/60), minutes: minutes%60});
};

const transitSubtitle = (result: RouteResult) => [
  distanceLabel(result.distanceM), Math.max(0, result.boardings! - 1) + ' ' + text('transfers'),
  text('walk') + ' ' + Math.round(result.walkingDistanceM!) + ' m',
].join(' · ');
const minuteLabel = (seconds: number) => seconds > 0 && seconds < 30 ? text('durationUnderMinute') : spaceMixedText(
  new Intl.NumberFormat(i18n.language, {style:'unit',unit:'minute',unitDisplay:'long'}).format(Math.round(seconds/60)));
const timelineMinutes = (seconds: number | null | undefined) => seconds == null ? i18n.t('controls_noLineEstimate') : minuteLabel(seconds);
function walkCapsule(meters: number, secondsPerMeter: number, transfer?: TransitLeg['transfer']): HTMLElement {
  const chip = document.createElement('span'); chip.className = 'navigation-walk-capsule';
  const time = minuteLabel(transfer?.walkingSeconds ?? meters * secondsPerMeter);
  chip.setAttribute('aria-label', text('walk')+' '+distanceLabel(meters)+' · '+time);
  chip.title = chip.getAttribute('aria-label')!;
  chip.append(walkingIcon(), time);
  return chip;
}

export type NavigationRoadStyle = {
  properties: (edge: Edge) => Record<string, unknown>;
  width: (casing: boolean) => ExpressionSpecification;
  widthMeters: (edge: Edge) => number;
};

export class NavigationControl {
  readonly simulation: NavigationSimulation;
  private routeStrokes: GeoJSON.Feature[] = [];
  private routeFeatures: GeoJSON.Feature[] = [];
  private renderZoom = -1;
  private progressMeters: number | null = null;
  private completedStrokes = 0;
  private routeArrows: GeoJSON.Feature[] = [];
  private completedArrows = 0;
  private readonly root = document.createElement('section');
  private readonly panel = document.createElement('div');
  private panelOpened: () => void = () => {};
  onNavigationOpened: () => void = () => {};
  onRideSegmentsOnlyChanged: (route: RouteResult | null, stations: NavigationPackage['stationObjects']) => void = () => {};
  private immersive = false;
  private readonly message = document.createElement('div');
  private readonly incompleteNotice = document.createElement('div');
  private readonly summary = document.createElement('div');
  private readonly steps = document.createElement('ol');
  private readonly modes = document.createElement('div');
  private drivingPreferences: DrivingPreferences = {};
  private readonly drivingPreferenceButtons: ReadonlyMap<keyof DrivingPreferences, HTMLButtonElement>;
  private readonly preferences = document.createElement('div');
  private readonly preferencesButton: HTMLButtonElement;
  private readonly modeOptions = document.createElement('div');
  private readonly modeOptionsButton: HTMLButtonElement;
  private readonly excludedModes = new Set<string>();
  private readonly rideSegmentsOnly = document.createElement('input');
  private readonly rideSegmentsLabel = document.createElement('label');
  private profile: RoutingProfile = 'car-balanced';
  private drivingRoutes: DrivingCandidate[] = [];
  private transitRoutes: TransitCandidate[] = [];
  private selectedCandidateId: string | null = null;
  private readonly sortSelect = document.createElement('select');
  private readonly sortControl = document.createElement('label');
  private transitSort: TransitPreference = 'balanced';
  private drivingSort: DrivingProfile = 'car-balanced';
  private noPath = false;
  private busy = false;
  private readonly routeDetails = document.createElement('details');
  private readonly resultActions = document.createElement('div');
  private readonly cancelButton: HTMLButtonElement;
  private readonly clearButton: HTMLButtonElement;
  private readonly retryButton: HTMLButtonElement;
  private readonly startButton: HTMLElement;
  private readonly endButton: HTMLElement;
  private readonly placeInputs = {origin: document.createElement('input'), destination: document.createElement('input')};
  private readonly placeResults = document.createElement('div');
  private readonly morePlaces: HTMLButtonElement;
  private placeLimit = 8;
  private searchCandidates: Candidate[] = [];
  private placeMatches: Candidate[] = [];
  private focusedPlace = -1;
  private composing = false;
  private locatePlace: (feature: SearchFeature) => void = () => {};
  private readonly transitDetails = document.createElement('section');
  private readonly transitSteps = document.createElement('ol');
  private readonly transitSummary = document.createElement('h2');
  private readonly fitButton: HTMLButtonElement;
  private readonly backButton: HTMLButtonElement;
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
  private picking: 'origin' | 'destination' | null = null;
  private marks: maplibregl.Marker[] = [];
  private popup: maplibregl.Popup | null = null;
  private routePopup: maplibregl.Popup | null = null;
  private routeCard: HTMLElement | null = null;
  private longPress = 0;
  private previewTimer = 0;
  private readonly languageChanged = () => this.translate();
  private readonly keydown = (event: KeyboardEvent) => {
    if (event.key !== 'Escape' || event.defaultPrevented) return;
    if (!this.modeOptions.hidden) {
      this.setTransitOptionsOpen(false); this.modeOptionsButton.focus();
      event.preventDefault(); return;
    }
    if (!this.preferences.hidden) {
      this.setPreferencesOpen(false); this.preferencesButton.focus();
      event.preventDefault(); return;
    }
    if (this.simulation.active) this.simulation.stop();
    else if (this.detailsOpen) this.showTransitDetails(false);
    else if (!this.immersive || this.picking || this.busy || this.popup?.isOpen()) this.cancel();
    else if (!this.panel.hidden) {
      this.hidePanel(); this.root.querySelector('button')?.focus();
    } else return;
    if (this.immersive) event.preventDefault();
  };

  constructor(private readonly map: MapLibreMap,
    private readonly selectionActive: () => boolean,
    private readonly planningStarted: () => void,
    private readonly placeAt: (point: {x: number; y: number}) => Endpoint['place'],
    private readonly roadStyle: NavigationRoadStyle, private readonly preview3d: Preview3D) {
    this.root.className = 'navigation-control'; this.root.hidden = true;
    const toggle = this.button('title', () => {
      if (this.simulation.active) { this.simulation.stop(); return; }
      if (!this.panel.hidden) { this.hidePanel(); return; }
      this.panel.hidden = false; this.popup?.remove();
      this.panelOpened(); this.onNavigationOpened(); this.planningStarted(); this.activateMissingEndpoint();
      const operation = this.operation;
      void this.prepareClient().catch(error => this.fail(error, operation));
      this.syncRouteOptions();
    });
    toggle.setAttribute('aria-expanded', 'false');
    toggle.addEventListener('click', () => toggle.setAttribute('aria-expanded', String(!this.panel.hidden)));
    this.panel.className = 'navigation-panel'; this.panel.hidden = true;
    const heading = document.createElement('div'); heading.className = 'navigation-heading';
    const close = this.button('close', () => { this.hidePanel(); toggle.focus(); });
    close.className = 'navigation-close';
    close.dataset.navigationLabel = 'close';
    const headingActions = document.createElement('div');
    this.fitButton = this.button('fit', () => this.fitRoute());
    this.fitButton.classList.add('navigation-fit'); this.fitButton.dataset.navigationLabel = 'fit';
    this.backButton = this.button('backRoutes', () => this.showTransitDetails(false));
    this.backButton.classList.add('navigation-back'); this.backButton.dataset.navigationLabel = 'backRoutes';
    this.transitSummary.className = 'navigation-transit-summary';
    this.sortSelect.className = 'navigation-route-sorting'; this.sortSelect.dataset.navigationLabel = 'transitSort';
    this.sortControl.className = 'navigation-sort-control';
    this.sortControl.append(controlIcon('sort'), this.sortSelect);
    this.sortSelect.addEventListener('change', () => {
      if (this.profile === 'transit') this.transitSort = this.sortSelect.value as TransitPreference;
      else this.drivingSort = this.sortSelect.value as DrivingProfile;
      this.renderCards();
    });
    headingActions.className = 'navigation-heading-actions';
    this.clearButton = this.button('clearRoute', () => this.clearRoute());
    this.clearButton.className = 'navigation-clear';
    this.clearButton.dataset.navigationLabel = 'clearRoute';
    headingActions.append(this.fitButton, this.backButton, this.clearButton, close);
    heading.append(this.transitSummary, headingActions);
    this.modes.className = 'navigation-modes';
    for (const mode of ['drivingMode', 'transit'] as const) {
      const button = this.button(mode, () => void this.setMode(mode === 'transit'));
      button.dataset.mode = mode; this.modes.append(button);
    }
    this.modeOptions.className = 'navigation-transit-options';
    this.modeOptions.id = 'navigation-transit-options';
    this.modeOptions.hidden = true;
    this.modeOptionsButton = this.button('transitOptions', () => this.setTransitOptionsOpen(this.modeOptions.hidden));
    this.modeOptionsButton.classList.add('navigation-transit-filter');
    this.modeOptionsButton.dataset.navigationLabel = 'transitOptions';
    this.modeOptionsButton.setAttribute('aria-controls', this.modeOptions.id);
    this.modeOptionsButton.setAttribute('aria-expanded', 'false');
    this.preferences.className = 'navigation-driving-preferences';
    this.preferences.id = 'navigation-driving-preferences';
    this.preferencesButton = this.button('preferences', () => this.setPreferencesOpen(this.preferences.hidden));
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
    const tools = document.createElement('div'); tools.className = 'navigation-tools';
    tools.append(this.preferencesButton, this.modeOptionsButton, this.sortControl);
    const endpointButtons = document.createElement('div'); endpointButtons.className = 'navigation-endpoints';
    this.startButton = this.endpointInput('origin');
    this.endButton = this.endpointInput('destination');
    const swap = this.button('swap', () => void this.rematchEndpoints(this.profile, [this.destination, this.origin]));
    swap.dataset.navigationLabel = 'swap'; swap.classList.add('navigation-swap');
    endpointButtons.append(this.startButton, this.endButton, swap);
    this.cancelButton = this.button('cancel', () => this.cancel()); this.cancelButton.hidden = true;
    this.cancelButton.classList.add('navigation-cancel'); this.cancelButton.dataset.navigationLabel = 'cancel';
    this.retryButton = this.button('retry', () => { this.cancel(); void this.query(); }); this.retryButton.hidden = true;
    this.message.setAttribute('role', 'status'); this.message.setAttribute('aria-live', 'polite');
    this.message.className = 'navigation-status';
    this.incompleteNotice.className = 'navigation-export-notice';
    this.incompleteNotice.setAttribute('role', 'status');
    this.incompleteNotice.dataset.navigationKey = 'incompleteExport';
    this.incompleteNotice.hidden = true;
    this.placeResults.id = 'navigation-place-results'; this.placeResults.className = 'navigation-place-results';
    this.placeResults.setAttribute('role', 'listbox'); this.placeResults.hidden = true;
    this.morePlaces = this.button('morePlaces', () => {
      if (!this.picking) return;
      const key = this.picking, previous = this.placeLimit;
      this.searchPlaces(key, previous+8); this.focusedPlace = previous; this.markPlaceFocus(key);
      this.placeInputs[key].focus();
    });
    this.morePlaces.className = 'navigation-more-places'; this.morePlaces.hidden = true;
    this.summary.className = 'navigation-routes'; this.summary.setAttribute('role', 'group');
    const stepsTitle = document.createElement('summary'); stepsTitle.dataset.navigationKey = 'routeDetails';
    this.routeDetails.className = 'navigation-steps'; this.routeDetails.append(stepsTitle, this.steps); this.routeDetails.hidden = true;
    this.transitDetails.className = 'navigation-transit-details'; this.transitDetails.hidden = true;
    this.transitDetails.tabIndex = -1;
    this.transitSteps.className = 'navigation-itinerary';
    this.transitDetails.append(this.transitSteps);
    this.resultActions.className = 'navigation-actions'; this.resultActions.hidden = true;
    this.simulation = new NavigationSimulation(map, this.root, meters => this.drawProgress(meters), preview3d);
    this.resultActions.append(this.button('fit', () => this.fitRoute()), this.simulation.startButton);
    const setupActions = document.createElement('div'); setupActions.className = 'navigation-setup-actions';
    setupActions.append(this.message, this.cancelButton, this.retryButton);
    this.rideSegmentsOnly.type = 'checkbox';
    this.rideSegmentsOnly.addEventListener('change', () => this.updateDetailView());
    const caption = document.createElement('span'); caption.dataset.navigationKey = 'hideOtherTransitLines';
    this.rideSegmentsLabel.className = 'navigation-ride-segments';
    this.rideSegmentsLabel.append(this.rideSegmentsOnly, caption);
    this.panel.append(heading, endpointButtons, this.modes, tools, this.preferences, this.modeOptions, this.placeResults, this.morePlaces, setupActions,
      this.rideSegmentsLabel, this.summary, this.transitDetails, this.resultActions, this.routeDetails);
    for (const name of ['click', 'dblclick', 'pointerdown', 'touchstart'] as const)
      this.panel.addEventListener(name, event => event.stopPropagation());
    this.root.prepend(toggle);
    heading.after(this.incompleteNotice);
    this.root.append(this.panel); document.body.append(this.root);
    this.translate(); i18n.on('languageChanged', this.languageChanged);
    window.addEventListener('keydown', this.keydown);
    map.on('contextmenu', event => { if (!this.selectionActive() && this.loader) { event.preventDefault(); this.menu(event.lngLat); } });
    map.on('touchstart', event => {
      if (event.points.length !== 1 || this.selectionActive() || !this.loader) return;
      this.longPress = window.setTimeout(() => this.menu(event.lngLat), 650);
    });
    for (const name of ['touchmove', 'touchend', 'dragstart'] as const)
      map.on(name, () => window.clearTimeout(this.longPress));
    map.on('zoomend', () => {
      const source = map.getSource('navigation') as GeoJSONSource | undefined;
      if (source && this.routeFeatures.length && this.renderZoom !== Math.floor(map.getZoom()))
        source.setData(this.renderCollection());
    });
  }

  private button(key: string, action: () => void): HTMLButtonElement {
    const button = document.createElement('button'); button.type = 'button';
    button.dataset.navigationKey = key;
    if (actionIcons[key]) setButtonContent(button, text(key), actionIcons[key]); else button.textContent = text(key);
    button.addEventListener('click', action); return button;
  }

  private endpointInput(key: 'origin' | 'destination'): HTMLElement {
    const row = document.createElement('div'); row.className = 'navigation-endpoint';
    const label = document.createElement('label'); label.className = 'navigation-endpoint-label';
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
      this.operation++; this.client?.cancel(); this.busy = false; this.picking = key;
      this.selectedLeg = null; this.detailsOpen = false; this.updateDetailView();
      this.cancelButton.hidden = false; this.retryButton.hidden = true;
      this.startButton.setAttribute('aria-pressed', String(key === 'origin')); this.endButton.setAttribute('aria-pressed', String(key === 'destination'));
      this.map.getCanvas().style.cursor = 'crosshair';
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
        if (!this.placeMatches.length) return;
        this.focusedPlace = this.focusedPlace < 0 ? event.key === 'ArrowDown' ? 0 : this.placeMatches.length-1
          : (this.focusedPlace+(event.key === 'ArrowDown' ? 1 : -1)+this.placeMatches.length)%this.placeMatches.length;
        this.markPlaceFocus(key);
      }
    });
    row.append(label, input); return row;
  }

  setSearchCandidates(candidates: Candidate[], locate: (feature: SearchFeature) => void): void {
    this.searchCandidates = candidates; this.locatePlace = locate;
    if (this.picking && document.activeElement === this.placeInputs[this.picking]) this.searchPlaces(this.picking);
  }

  private closePlaces(): void {
    this.placeMatches = []; this.focusedPlace = -1; this.placeResults.replaceChildren(); this.placeResults.hidden = true;
    this.morePlaces.hidden = true;
    for (const input of Object.values(this.placeInputs)) {
      input.setAttribute('aria-expanded', 'false'); input.removeAttribute('aria-activedescendant');
    }
  }

  private searchPlaces(key: 'origin' | 'destination', limit = 8): void {
    const query = this.placeInputs[key].value;
    this.closePlaces();
    if (!query.trim()) { this.message.textContent = text(key === 'origin' ? 'pickOrigin' : 'pickDestination'); return; }
    const matches = searchGroups(this.searchCandidates, query).flatMap(group => group.items);
    this.placeLimit = limit; this.placeMatches = matches.slice(0, limit); this.morePlaces.hidden = matches.length <= limit;
    this.placeResults.hidden = !this.placeMatches.length;
    this.placeInputs[key].setAttribute('aria-expanded', String(!this.placeResults.hidden));
    this.message.textContent = text(this.placeMatches.length ? key === 'origin' ? 'pickOrigin' : 'pickDestination' : 'noPlaces');
    this.placeMatches.forEach((candidate, index) => {
      const option = document.createElement('div'); option.setAttribute('role', 'option'); option.setAttribute('aria-selected', 'false');
      option.id = `navigation-place-${index}`;
      option.setAttribute('aria-posinset', String(index+1)); option.setAttribute('aria-setsize', String(matches.length));
      const props = candidate.feature.properties;
      const kind = props.geometryRole === 'station' || props.sourceKind === 'stop' || props.stationId
        ? text('station') : i18n.t(`search_group_${candidate.kind}`);
      option.textContent = `${candidate.name} · ${candidate.categoryName || kind}${candidate.context ? ` · ${candidate.context}` : ''}`;
      option.addEventListener('pointerdown', event => event.preventDefault());
      option.addEventListener('click', () => this.submitPlace(candidate)); this.placeResults.append(option);
    });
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
    const feature = candidate.feature, geometry = feature.geometry;
    let anchor = feature.properties.navigationAnchor as number[] | undefined;
    let context = candidate.kind === 'road' ? 'roadReference' : candidate.kind === 'building' ? 'buildingReference' : 'areaReference';
    if (geometry.type === 'Point') { anchor = geometry.coordinates; context = ''; }
    else if (!anchor && geometry.type === 'LineString') {
      const points = geometry.coordinates.map(p => [p[1]*111195, 0, -p[0]*111195] as XYZ);
      anchor = geo(pointAt(points, cumulative(points), .5)); context = 'roadReference';
    }
    this.operation++; this.client?.cancel(); this.closePlaces();
    if (!anchor) { this.locatePlace(feature); this.message.textContent = text('mapPointRequired'); return; }
    void this.choose([anchor[1]*111195, 0, -anchor[0]*111195], {name: candidate.name, geometry,
      key: candidate.key, kind: candidate.kind, context: context || undefined,
      target: {roadId: feature.properties.roadId?.toString(), roadIds: feature.properties.roadIds?.map(String),
        stopIds: stationStopIds(feature.properties),
        buildingId: feature.properties.buildingId?.toString() ?? (feature.properties.sourceKind === 'building' ? String(feature.properties.sourceId) : undefined)}});
  }

  private activateMissingEndpoint(): void {
    if (!this.origin) this.begin('origin'); else if (!this.destination) this.begin('destination');
  }

  mount(container: HTMLElement, opened: () => void): void {
    container.append(this.root); this.panelOpened = opened;
  }

  hidePanel(): void {
    if (this.panel.hidden) { this.cancel(); return; }
    this.panel.hidden = true; this.clearRoute();
    this.root.querySelector('button')?.setAttribute('aria-expanded', 'false');
  }

  private setTransitOptions(edges: readonly Edge[]): void {
    const modes = new Set<string>();
    for (const edge of edges) if (edge.mode === 'RIDE' && edge.transitKind) modes.add(edge.transitKind);
    this.modeOptions.replaceChildren(...transitModeOptions(modes, this.excludedModes, (mode, checked) => {
      if (checked) this.excludedModes.delete(mode);
      else this.excludedModes.add(mode);
      this.syncRouteOptions();
      if (this.origin && this.destination) {
        this.client?.cancel();
        void this.query();
      }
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
    this.setDrivingPreferences(preferences);
    void this.rematchEndpoints(this.profile, [this.origin, this.destination]);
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

  get hasRoute(): boolean { return this.result !== null; }
  get selectingPoint(): boolean { return this.picking !== null; }
  get isOpen(): boolean { return !this.panel.hidden; }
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
    void this.choose([location.lat * 111195, 0, -location.lng * 111195], place);
  }

  setImmersive(immersive: boolean): void { this.immersive = immersive; }

  private translate(): void {
    for (const element of this.root.querySelectorAll<HTMLElement>('[data-navigation-key]')) {
      const key = element.dataset.navigationKey!;
      if (element instanceof HTMLButtonElement && actionIcons[key]) setButtonContent(element, text(key), actionIcons[key]);
      else element.textContent = text(key);
    }
    this.root.setAttribute('aria-label', text('title'));
    for (const element of this.root.querySelectorAll<HTMLElement>('[data-navigation-label]')) element.setAttribute('aria-label', text(element.dataset.navigationLabel!));
    for (const button of this.panel.querySelectorAll<HTMLButtonElement>('button[data-navigation-label]')) button.title = button.getAttribute('aria-label')!;
    this.setDrivingPreferences(this.drivingPreferences);
    this.renderEndpoints(); this.renderCards(); this.displayResult();
    if (!this.result && this.busy) this.message.textContent = text('computing');
    if (this.picking && document.activeElement === this.placeInputs[this.picking] && !this.composing) this.searchPlaces(this.picking);
  }

  setScene(loader: ((signal: AbortSignal) => Promise<NavigationPackage>) | null, routeOmitted = false, incomplete = false): void {
    this.loader = loader; this.root.hidden = loader === null;
    this.incompleteNotice.hidden = !incomplete;
    if (routeOmitted) {
      this.panel.hidden = false;
      this.root.querySelector('button')?.setAttribute('aria-expanded', 'true');
      if (!incomplete) this.message.textContent = text('outsideRoute');
      this.planningStarted();
    }
  }

  prewarm(): void {
    if (this.loader) void this.prepareClient().catch(() => { /* 导航实际使用时才显示加载错误。 */ });
  }

  private async prepareClient(): Promise<void> {
    const client = await this.ensureClient();
    if (client === this.client) await client.initialize();
  }

  async restoreRoute(value: Record<string, unknown>): Promise<void> {
    const operation = ++this.operation;
    try {
      const client = await this.ensureClient();
      if (operation !== this.operation || value.snapshotId !== client.data.snapshotId
          || value.graphRevision !== client.data.graphRevision || value.costRevision !== client.data.costRevision) return;
      const origin = value.origin as Endpoint, destination = value.destination as Endpoint;
      if (!origin?.snap || !destination?.snap || !Array.isArray(origin.position) || !Array.isArray(destination.position)) return;
      this.profile = value.costProfile === 'transit' && client.data.transit ? 'transit'
        : value.costProfile === 'car-fastest' ? 'car-fastest'
          : value.costProfile === 'car-balanced' && client.data.costModel?.id === 'car-balanced-v1' ? 'car-balanced' : 'car-shortest';
      const avoidHighways = value.avoidHighways === true;
      const preferHighways = !avoidHighways && value.preferHighways === true;
      this.setDrivingPreferences(this.profile === 'transit' ? {} : {
        avoidHighways, preferHighways, preferMainRoads: !preferHighways && value.preferMainRoads === true,
        avoidCongestion: value.avoidCongestion === true,
      });
      this.origin = origin; this.destination = destination;
      this.panel.hidden = false; this.root.querySelector('button')?.setAttribute('aria-expanded', 'true');
      await this.query(typeof value.candidateId === 'string' ? value.candidateId : undefined);
    } catch (error) { this.fail(error, operation); }
  }

  clear(): void {
    this.panel.hidden = true; this.clearRoute(); this.client?.stop(); this.client = null; this.loading = null; this.loader = null; this.epoch++;
    this.loadAbort.abort(); this.loadAbort = new AbortController();
    this.searchCandidates = [];
    this.excludedModes.clear();
    this.setDrivingPreferences({});
    this.modeOptions.replaceChildren();
    this.root.hidden = true; this.panel.hidden = true;
    this.root.querySelector('button')?.setAttribute('aria-expanded', 'false');
    this.profile = 'car-balanced';
    this.displayResult();
    for (const id of lineIds) if (this.map.getLayer(id)) this.map.removeLayer(id);
    if (this.map.getSource('navigation')) this.map.removeSource('navigation');
  }

  dispose(): void {
    this.clear(); this.simulation.dispose(); this.root.remove(); i18n.off('languageChanged', this.languageChanged);
    window.removeEventListener('keydown', this.keydown); window.clearTimeout(this.longPress);
    window.clearTimeout(this.previewTimer);
  }

  private clearRoute(): void {
    this.rideSegmentsOnly.checked = false;
    this.cancel(); this.origin = this.destination = null; this.resetResults(); this.draw();
    if (!this.panel.hidden) this.activateMissingEndpoint();
  }

  private cancel(): void {
    this.operation++; this.client?.cancel(); this.picking = null; this.busy = false;
    this.cancelButton.hidden = true; this.retryButton.hidden = !this.origin || !this.destination || this.result !== null;
    this.startButton.setAttribute('aria-pressed', 'false'); this.endButton.setAttribute('aria-pressed', 'false');
    this.closePlaces(); this.popup?.remove();
    window.clearTimeout(this.previewTimer);
    for (const marker of this.marks) {
      const value = marker.getElement().classList.contains('origin') ? this.origin : this.destination;
      if (value) marker.setLngLat(geo(value.position));
    }
    this.map.getCanvas().style.cursor = ''; this.renderEndpoints(); this.renderCards(); this.displayResult();
    if (!this.result) this.message.replaceChildren();
  }

  private begin(endpoint: 'origin' | 'destination'): void {
    this.simulation.stop();
    this.panelOpened();
    this.cancel(); this.panel.hidden = false; this.picking = endpoint;
    this.routePopup?.remove();
    this.selectedLeg = null; this.detailsOpen = false; this.updateDetailView();
    this.planningStarted();
    this.root.querySelector('button')?.setAttribute('aria-expanded', 'true');
    this.startButton.setAttribute('aria-pressed', String(endpoint === 'origin'));
    this.endButton.setAttribute('aria-pressed', String(endpoint === 'destination'));
    this.message.replaceChildren(); this.map.getCanvas().style.cursor = 'crosshair';
    this.cancelButton.hidden = !this.origin && !this.destination; this.retryButton.hidden = true;
  }

  handleClick(event: MapMouseEvent): boolean {
    if (this.selectionActive()) return false;
    if (this.picking) {
      void this.choose([event.lngLat.lat*111195, 0, -event.lngLat.lng*111195], this.placeAt(event.point)); return true;
    }
    if (this.profile === 'transit' || this.simulation.active || !this.result) return false;
    const layers = [lineIds[0], lineIds[1], lineIds[11], lineIds[12]];
    const hits = queryRenderedFeatures(this.map, layers, [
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
    this.simulation.stop(); this.popup?.remove();
    this.profile = profile; this.selectedLeg = null;
    this.renderCards(); this.draw(); this.displayResult();
  }

  private menu(location: maplibregl.LngLat): void {
    this.popup?.remove();
    const content = document.createElement('div'); content.className = 'navigation-actions';
    for (const endpoint of ['origin', 'destination'] as const) content.append(this.button(endpoint === 'origin' ? 'start' : 'end', () => {
      this.begin(endpoint); void this.choose([location.lat*111195, 0, -location.lng*111195], this.placeAt(this.map.project(location)));
    }));
    content.append(this.button('close', () => this.popup?.remove()));
    this.popup = new maplibregl.Popup({closeButton: false}).setLngLat(location).setDOMContent(content).addTo(this.map);
  }

  private async ensureClient(): Promise<RoutingClient> {
    if (this.client) return this.client;
    if (!this.loader) throw new RoutingError('DATA_INCOMPLETE');
    const epoch = this.epoch, loader = this.loader;
    if (!this.loading) this.loading = loader(this.loadAbort.signal).then(data => {
      if (epoch !== this.epoch) throw new RoutingError('CANCELLED');
      if (this.profile === 'car-balanced' && data.costModel?.id !== 'car-balanced-v1') this.profile = 'car-shortest';
      this.client = new RoutingClient(data, epoch);
      this.setDrivingPreferences(this.drivingPreferences);
      this.setTransitOptions(data.transit?.edges ?? []);
      this.syncRouteOptions();
      return this.client;
    }).finally(() => { if (epoch === this.epoch) this.loading = null; });
    return this.loading;
  }

  private async setMode(transit: boolean): Promise<void> {
    if (transit === (this.profile === 'transit')) return;
    await this.rematchEndpoints(transit ? 'transit' : 'car-balanced', [this.origin, this.destination]);
  }

  private async rematchEndpoints(profile: RoutingProfile, endpoints: (Endpoint | null)[]): Promise<void> {
    this.cancel(); const operation = ++this.operation;
    if (!this.origin && !this.destination) this.profile = profile;
    this.resetResults(); this.draw();
    const snapped: [Endpoint | null, Endpoint | null] = [null, null];
    try {
      const client = await this.ensureClient();
      if (operation !== this.operation) return;
      if (profile === 'car-balanced' && client.data.costModel?.id !== 'car-balanced-v1') profile = 'car-shortest';
      const preferences = profile === 'transit' ? {} : this.drivingPreferences;
      for (const [index, endpoint] of endpoints.entries()) {
        if (!endpoint) continue;
        try {
          const [snap] = await client.snap(endpoint.position, profile, endpoint.place?.target, preferences);
          snapped[index] = {...endpoint, snap};
        } catch (error) {
          if (!(error instanceof RoutingError) || !['SNAP_NOT_FOUND', 'EXCLUDED_ROAD_ENDPOINT'].includes(error.code)) throw error;
        }
        if (operation !== this.operation) return;
      }
      this.profile = profile;
      [this.origin, this.destination] = snapped;
      this.renderEndpoints(); this.draw();
      if (this.origin && this.destination) await this.query(); else this.activateMissingEndpoint();
    } catch (error) {
      if (operation !== this.operation) return;
      this.profile = profile;
      [this.origin, this.destination] = snapped;
      this.renderEndpoints(); this.draw(); this.fail(error, operation);
    }
  }

  private fail(error: unknown, operation: number): void {
    if (operation !== this.operation || (error instanceof RoutingError && error.code === 'CANCELLED')) return;
    this.busy = false; this.cancelButton.hidden = !this.picking;
    this.retryButton.hidden = !this.origin || !this.destination || this.result !== null;
    this.renderCards();
    this.message.textContent = text(error instanceof RoutingError ? error.code : 'WORKER_FAILED');
  }

  private async choose(position: XYZ, place?: Endpoint['place'], fromStation = false): Promise<void> {
    const endpoint = this.picking ?? (this.origin ? 'destination' : 'origin');
    this.client?.cancel(); const operation = ++this.operation;
    this.closePlaces(); this.message.textContent = text('preparing'); this.cancelButton.hidden = false;
    try {
      const client = await this.ensureClient();
      if (operation !== this.operation) return;
      if (fromStation && !this.origin && !this.destination && client.data.transit) this.profile = 'transit';
      const preferences = this.profile === 'transit' ? {} : this.drivingPreferences;
      const snaps = await client.snap(position, this.profile, place?.target, preferences);
      if (operation !== this.operation) return;
      this[endpoint] = {position, snap: snaps[0], place};
      this.placeInputs[endpoint].blur();
      this.cancel(); this.resetResults(); this.draw();
      if (!this.origin || !this.destination) this.activateMissingEndpoint(); else void this.query();
    } catch (error) { this.fail(error, operation); }
  }

  private async query(selectedCandidateId?: string): Promise<void> {
    if (!this.origin || !this.destination) return;
    this.planningStarted();
    const origin = this.origin.snap, destination = this.destination.snap;
    const operation = ++this.operation;
    this.resetResults(); this.busy = true; this.cancelButton.hidden = false;
    this.draw(); this.renderCards(); this.message.textContent = text('computing');
    try {
      const client = await this.ensureClient();
      if (operation !== this.operation) return;
      const profile = this.profile;
      if (profile === 'transit') {
        const candidates = await client.candidates(origin, destination, [...this.excludedModes]);
        if (operation !== this.operation) return;
        this.transitRoutes = candidates.map(candidate => client.timedCandidate(candidate, origin, destination));
        this.selectedCandidateId = candidates.find(candidate => candidate.candidateId === selectedCandidateId)?.candidateId
          ?? candidates[0]?.candidateId ?? null;
      } else {
        const candidates = await client.drivingCandidates(origin, destination, this.drivingPreferences);
        if (operation !== this.operation) return;
        this.drivingRoutes = candidates;
        this.profile = (candidates.find(({profiles}) => profiles.includes(profile)) ?? candidates[0]).route.costProfile;
      }
      this.busy = false; this.cancelButton.hidden = true;
      this.retryButton.hidden = this.result !== null;
      this.renderCards(); this.draw(); this.displayResult();
      if (!this.result) this.message.textContent = text('NO_PATH');
      if (this.drivingRoutes.length) this.fitGeometry(this.drivingRoutes.flatMap(({route}) => route.geometry));
    } catch (error) {
      if (operation !== this.operation) return;
      this.noPath = error instanceof RoutingError && error.code === 'NO_PATH';
      this.fail(error, operation);
    }
  }

  private resetResults(): void {
    this.detailsOpen = false; this.selectedLeg = null;
    this.transitRoutes = []; this.selectedCandidateId = null; this.transitSort = 'balanced';
    this.drivingRoutes = []; this.drivingSort = 'car-balanced'; this.noPath = false; this.busy = false;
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
    this.syncRouteOptions();
    const isTransit = this.profile === 'transit';
    const hasRecommended = this.client?.data.costModel?.id === 'car-balanced-v1';
    const drivingSort = this.drivingSort === 'car-balanced' && !hasRecommended ? 'car-shortest' : this.drivingSort;
    const sortOptions = isTransit
      ? [['balanced', this.client?.data.transit?.costModel?.id === 'transit-roads-v3' ? 'fastest' : 'transitBalanced'],
        ['less-walking', 'lessWalking'], ['fewer-transfers', 'fewerTransfers']]
      : [...(hasRecommended ? [['car-balanced', 'balanced']] : []), ['car-fastest', 'fastest'], ['car-shortest', 'shortest']];
    this.sortSelect.replaceChildren(...sortOptions.map(([value, key]) => new Option(text(key), value)));
    this.sortSelect.value = isTransit ? this.transitSort : drivingSort;
    this.sortSelect.title = text('transitSort') + ' · ' + this.sortSelect.selectedOptions[0].textContent;
    this.clearButton.hidden = !this.origin && !this.destination;
    this.routeCard = null; this.routePopup?.remove();
    this.summary.setAttribute('aria-label', text(this.profile === 'transit' ? 'transit' : 'driving'));
    for (const button of this.modes.querySelectorAll<HTMLButtonElement>('button[data-mode]'))
      button.setAttribute('aria-pressed', String((button.dataset.mode === 'transit') === (this.profile === 'transit')));
    this.summary.replaceChildren();
    if (!this.busy && (isTransit ? !this.transitRoutes.length : !this.drivingRoutes.length && !this.noPath)) {
      this.updateDetailView(); return;
    }
    const orderedDriving = [...this.drivingRoutes];
    if (drivingSort === 'car-fastest') orderedDriving.sort(({route: a}, {route: b}) =>
      a.durationSeconds-b.durationSeconds || a.distanceM-b.distanceM);
    if (drivingSort === 'car-shortest') orderedDriving.sort(({route: a}, {route: b}) =>
      a.distanceM-b.distanceM || a.durationSeconds-b.durationSeconds);
    const entries: Array<{profile: RoutingProfile; result?: RouteResult; candidate?: TransitCandidate; strategies?: DrivingProfile[]}> = isTransit
      ? this.transitRoutes.length
        ? [...this.transitRoutes].sort((a, b) => compareCandidates(a, b, this.transitSort)).map(candidate => ({profile: 'transit', result: candidate, candidate}))
        : [{profile: 'transit'}]
      : orderedDriving.length
        ? orderedDriving.map(({route, profiles}) => ({profile: route.costProfile, result: route, strategies: profiles}))
        : [{profile: 'car-balanced'}, {profile: 'car-shortest'}];
    for (const {profile, result, candidate, strategies} of entries) {
      if (profile === 'car-balanced' && this.client && !hasRecommended) continue;
      const card = document.createElement('button'); card.type = 'button';
      card.className = profile === 'transit' ? 'navigation-route-card' : 'navigation-route-option';
      card.classList.toggle('transit', profile === 'transit');
      card.dataset.profile = profile;
      if (candidate) card.dataset.candidateId = candidate.candidateId;
      card.setAttribute('aria-pressed', String(candidate ? candidate.candidateId === this.selectedCandidateId : profile === this.profile));
      card.disabled = !result || this.busy;
      const label = document.createElement('span'); label.className = 'navigation-route-label';
      label.textContent = (strategies ?? [profile]).map(strategy => text(profileKeys[strategy])).join(' · ');
      label.prepend(controlIcon(profile === 'transit' ? 'bus' : 'car'));
      const duration = document.createElement('span'); duration.className = 'navigation-duration';
      duration.textContent = this.busy ? text('computing') : result && profile !== 'transit'
        ? durationLabel(result.durationSeconds!) : text('NO_PATH');
      if (result && profile === 'transit') duration.textContent = timelineMinutes(result.durationSeconds);
      duration.classList.toggle('has-estimate', result?.durationSeconds != null);
      card.append(label, duration);
      if (result) {
        const distance = document.createElement('span'); distance.className = 'navigation-distance';
        distance.textContent = profile === 'transit' ? transitSubtitle(result) : distanceLabel(result.distanceM);
        const roads = profile === 'transit' ? result.legs?.filter(leg => leg.mode === 'ride').map(leg => leg.name || text('transit')) ?? [] : result.roadNames;
        const via = document.createElement('span'); via.className = 'navigation-via';
        via.textContent = roads.length ? `${text('via')} ${roads.slice(0, 2).join(' · ')}${roads.length > 2 ? '…' : ''}` : text(profile === 'transit' ? 'walkingOnly' : 'unnamed');
        card.append(distance, via);
        if (profile === 'transit') {
          label.hidden = true; via.replaceChildren();
          const legs = result.legs!;
          for (const [index, leg] of legs.entries()) {
            if (index) via.append(this.transferArrow());
            if (leg.mode === 'ride') via.append(lineCapsule(leg.name || text('transit'), leg.color));
            else via.append(walkCapsule(leg.distanceM, this.client?.data.transit?.costModel?.timeModel?.walkSecondsPerMeter ?? WALK_SECONDS_PER_METER, leg.walkKind === 'transfer' ? legs[index + 1]?.transfer : undefined));
          }
          const long = result.legs?.find(leg => leg.walkKind === 'transfer' && leg.distanceM > LONG_TRANSFER_METERS);
          if (long) {
            const notice = document.createElement('span'); notice.className = 'navigation-transfer-notice';
            notice.textContent = `${text('longTransfer')} ${distanceLabel(long.distanceM)}`; card.append(notice);
          }
          if (candidate && this.transitRoutes.length > 1) {
            const advantages = document.createElement('span'); advantages.className = 'navigation-route-advantages';
            for (const [key, metric] of [
              ['walkingLess', (route: TransitCandidate) => route.walkingDistanceM!],
              ['transfersLess', (route: TransitCandidate) => Math.max(0, route.boardings!-1)],
              ['routeShorter', (route: TransitCandidate) => route.distanceM],
            ] as const) if (this.transitRoutes.every(other => other === candidate || metric(candidate) < metric(other))) {
              const badge = document.createElement('span'); badge.textContent = text(key); advantages.append(badge);
            }
            card.append(advantages);
          }
        }
      }
      if (profile !== 'transit' && result && !this.busy) {
        card.classList.add('navigation-route-card');
        if (profile === this.profile) {
          this.routeCard = document.createElement('div');
          this.routeCard.className = 'navigation-map-card';
          this.routeCard.dataset.routeProfile = profile;
          this.routeCard.setAttribute('aria-label', text('routeDetails'));
          this.routeCard.append(label.cloneNode(true), duration.cloneNode(true));
        }
      }
      card.addEventListener('click', () => {
        if (candidate) {
          this.selectTransitCandidate(candidate.candidateId);
          this.summary.querySelector<HTMLButtonElement>(`.navigation-route-card[data-candidate-id="${candidate.candidateId}"]`)?.focus({preventScroll: true});
          return;
        }
        this.selectDrivingProfile(profile);
        this.summary.querySelector<HTMLButtonElement>(`[data-profile="${profile}"]`)?.focus();
      });
      if (profile !== 'transit' || !candidate) {
        this.summary.append(card);
        continue;
      }
      const row = document.createElement('div'); row.className = 'navigation-choice';
      row.append(card); this.summary.append(row);
      const actions = document.createElement('div'); actions.className = 'navigation-choice-actions';
      const details = this.button('routeDetails', () => {
        this.selectTransitCandidate(candidate.candidateId); this.showTransitDetails(true);
      });
      details.dataset.candidateId = candidate.candidateId;
      details.setAttribute('aria-label', [text('routeDetails'), duration.textContent,
        candidate.legs!.filter(leg => leg.mode === 'ride').map(leg => leg.name).join(' → ') || text('walkingOnly')].join(' · '));
      details.className = 'navigation-open-details';
      delete details.dataset.navigationKey;
      details.title = text('routeDetails');
      const icon = document.createElementNS('http://www.w3.org/2000/svg','svg');
      icon.setAttribute('viewBox','0 0 24 24'); icon.setAttribute('aria-hidden','true');
      icon.innerHTML = '<path d="M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>';
      details.replaceChildren(icon);
      actions.append(details); row.append(actions);
    }
    this.updateRoutePopup();
    this.updateDetailView();
  }

  private transferArrow(): HTMLSpanElement {
    const arrow = document.createElement('span');
    arrow.className = 'navigation-transfer-arrow';
    arrow.setAttribute('aria-hidden', 'true');
    arrow.textContent = '▸';
    return arrow;
  }

  private updateRoutePopup(progress: number | null = this.progressMeters): void {
    if (!this.routeCard || !this.result || this.picking || progress !== null) {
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
    this.transitDetails.hidden = !this.detailsOpen || this.profile !== 'transit' || !this.result;
    this.syncRouteOptions();
    this.summary.hidden = !this.transitDetails.hidden;
    this.sortControl.hidden = !this.transitDetails.hidden || (this.profile === 'transit' ? this.transitRoutes : this.drivingRoutes).length < 2;
    this.transitSummary.hidden = this.backButton.hidden = this.transitDetails.hidden;
    this.rideSegmentsLabel.hidden = this.fitButton.hidden = this.result?.costProfile !== 'transit';
    this.onRideSegmentsOnlyChanged(!this.rideSegmentsLabel.hidden && this.rideSegmentsOnly.checked ? this.result : null,
      this.client?.data.transit?.stationObjects);
    this.panel.classList.toggle('navigation-details-open', !this.transitDetails.hidden);
  }

  private showTransitDetails(open: boolean): void {
    if (open) this.listScroll = this.panel.scrollTop;
    this.detailsOpen = open;
    this.displayResult();
    if (open) { this.panel.scrollTop = 0; this.backButton.focus({preventScroll: true}); }
    else {
      this.panel.scrollTop = this.listScroll;
      this.summary.querySelector<HTMLButtonElement>(`.navigation-open-details[data-candidate-id="${this.selectedCandidateId}"]`)?.focus({preventScroll: true});
    }
  }

  private fitRoute(): void {
    if (!this.result) return;
    this.fitGeometry(this.result.geometry);
  }

  private fitGeometry(points: XYZ[]): void {
    this.preview3d.reset();
    const bounds = new maplibregl.LngLatBounds(); points.forEach(p => bounds.extend(geo(p)));
    const panel = this.panel.getBoundingClientRect(), canvas = this.map.getCanvas(), narrow = window.innerWidth <= 520;
    this.map.fitBounds(bounds, {padding: {top: narrow ? 90 : 40, right: 40,
      left: narrow ? 40 : Math.min(panel.right+24, canvas.clientWidth*.45),
      bottom: narrow ? Math.min(panel.height+40, canvas.clientHeight*.65) : 40},
      maxZoom: 18, bearing: this.map.getBearing(), duration: 300});
  }

  private displayResult(): void {
    this.steps.replaceChildren();
    this.transitSteps.replaceChildren();
    this.resultActions.hidden = !this.result || this.profile === 'transit';
    const result = this.result;
    this.routeDetails.hidden = !result || result.costProfile === 'transit';
    this.updateDetailView();
    this.simulation.setRoute(result);
    if (result) this.message.replaceChildren();
    if (result?.legs) {
      if (this.detailsOpen) this.renderTransitItinerary(result);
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

  private renderTransitItinerary(result: RouteResult): void {
    const legs = result.legs!;
    const totalTime = document.createElement('span');
    totalTime.className = 'navigation-transit-total';
    totalTime.textContent = timelineMinutes(result.durationSeconds);
    const subtitle = document.createElement('span');
    subtitle.className = 'navigation-transit-subtitle';
    subtitle.textContent = transitSubtitle(result);
    this.transitSummary.replaceChildren(totalTime, subtitle);

    const endpointName = (key: 'origin' | 'destination', station?: string) => {
      const endpoint = this[key];
      return endpoint?.place?.name || (endpoint?.snap.mode === 'ACCESS' && station) || endpoint?.snap.name || text(key);
    };
    const rides = legs.filter(leg => leg.mode === 'ride');
    const start = endpointName('origin', rides[0]?.fromStop);
    const end = endpointName('destination', rides.at(-1)?.toStop);
    const neutral = 'var(--nav-border)';
    const mix = CSS.supports('color', 'color-mix(in srgb, red 12%, gray)');
    const connector = (color?: string) => color && mix ? `color-mix(in srgb, ${color} 12%, ${neutral})` : neutral;
    const event = (kind: string, before: string, after: string, heading: string, description: string) => {
      const item = document.createElement('li');
      const {row, content} = timelineRow(kind, before, after);
      const title = document.createElement('div'), info = document.createElement('div');
      title.className = 'navigation-event-title'; title.textContent = spaceMixedText(heading);
      info.className = 'navigation-event-info'; info.textContent = spaceMixedText(description);
      content.append(title, info);
      item.append(row);
      this.transitSteps.append(item);
    };

    const metersLabel = (meters: number) => distanceLabel(meters);
    const stationName = (name?: string) => name ? spaceMixedText(name) : text('unnamedStop');
    const data = this.client!.data.transit!;
    event('endpoint', 'transparent', neutral, text('timelineDepart'), start);

    for (const [index, leg] of legs.entries()) {
      const previous = legs[index-1], next = legs[index+1];
      if (leg.mode === 'walk') {
        if (leg.walkKind === 'transfer' && next?.transfer) continue;
        const destination = leg.toStopRef?.name ||
          (leg.walkKind === 'access' && rides[0] ? stationName(rides[0].fromStop) : end);
        event('walk', connector(previous?.color), connector(next?.color),
          text('timelineWalkTo', {place: destination}), text('timelineWalkDuration', {
            distance: metersLabel(leg.distanceM), time: timelineMinutes(leg.distanceM * (data.costModel?.timeModel?.walkSecondsPerMeter ?? WALK_SECONDS_PER_METER)),
          }));
        continue;
      }

      const lineName = leg.name || text('transit');
      const color = leg.color || 'var(--nav-secondary)';
      const before = previous || leg.transfer ? connector(leg.color) : neutral;
      const after = next ? connector(leg.color) : neutral;
      if (leg.transfer) {
        const transfer = leg.transfer;
        const time = timelineMinutes(transfer.durationSeconds);
        const description = transfer.sameStation ? text('timelineInsideTransfer', {time})
          : text('timelineOutsideTransfer', {place: stationName(leg.fromStop),
            distance: metersLabel(transfer.walkingDistanceM), time});
        const incoming = previous?.mode === 'walk' ? legs[index-2] : previous;
        event('walk', connector(incoming?.color), before, text('timelineTransferLine', {line: lineName}), description);
      }

      const item = document.createElement('li');
      item.style.setProperty('--stop-color', color);
      const boarding = timelineRow('ride-stop boarding', before, color);
      const select = document.createElement('button');
      select.type = 'button';
      select.className = 'navigation-segment navigation-event-title';
      select.append(lineCapsule(lineName, leg.color), stationName(leg.fromStop));
      select.setAttribute('aria-pressed', String(this.selectedLeg === index));
      select.addEventListener('click', () => {
        this.selectedLeg = index;
        this.transitSteps.querySelectorAll('button.navigation-segment').forEach(button =>
          button.setAttribute('aria-pressed', String(button === select)));
        const edges = new Map(data.edges.map(edge => [edge.id, edge]));
        const points = result.traversals.slice(leg.traversalStart, leg.traversalEnd).flatMap(part => {
          const edge = edges.get(part.edgeId)!;
          const geometry = data.geometries[edge.geometryRef];
          return slice(geometry, cumulative(geometry), edge.reverse ? 1-part.fromFraction : part.fromFraction,
            edge.reverse ? 1-part.toFraction : part.toFraction);
        });
        if (points.length) this.fitGeometry(points);
      });
      boarding.content.append(select);
      const initialWait = leg === rides[0] ? waitSeconds(leg.transitKind!, this.client?.data.transit?.costModel?.timeModel) : null;
      if (initialWait !== null) {
        const wait = document.createElement('div'); wait.className = 'navigation-event-info';
        wait.textContent = text('timelineWait', {time: timelineMinutes(initialWait)});
        boarding.content.append(wait);
      }
      item.append(boarding.row);

      const stops = leg.stopSequence ?? [];
      const intermediate = stops.slice(1, -1);
      const description = text('timelineRideDuration', {stops: leg.stops,
        time: timelineMinutes(stops.at(-1)?.elapsedSeconds)});
      if (intermediate.length) {
        const toggle = document.createElement('button');
        toggle.type = 'button';
        toggle.className = 'navigation-event-info navigation-stops-toggle';
        toggle.textContent = description;
        const sequence = document.createElement('ol');
        sequence.className = 'navigation-timeline-stops';
        sequence.id = `navigation-stops-list-${index}`;
        sequence.hidden = true;
        toggle.setAttribute('aria-controls', sequence.id);
        toggle.setAttribute('aria-expanded', 'false');
        toggle.addEventListener('click', () => {
          sequence.hidden = !sequence.hidden;
          toggle.setAttribute('aria-expanded', String(!sequence.hidden));
        });
        boarding.content.append(toggle);
        for (const stop of intermediate) {
          const stopItem = document.createElement('li');
          const passing = timelineRow('via-stop', color, color);
          const name = document.createElement('span'), time = document.createElement('span');
          name.textContent = stationName(stop.name);
          time.className = 'navigation-event-info';
          time.textContent = timelineMinutes(stop.elapsedSeconds);
          passing.content.append(name, time);
          stopItem.append(passing.row);
          sequence.append(stopItem);
        }
        item.append(sequence);
      } else {
        const duration = document.createElement('div');
        duration.className = 'navigation-event-info';
        duration.textContent = description;
        boarding.content.append(duration);
      }

      const alighting = timelineRow('ride-stop alighting', color, after);
      const title = document.createElement('div');
      title.className = 'navigation-event-title';
      title.textContent = stationName(leg.toStop);
      alighting.content.append(title);
      item.append(alighting.row);
      this.transitSteps.append(item);
    }
    event('endpoint arrival', neutral, 'transparent', text('timelineArrive'), end);
  }

  private renderCollection(features = this.routeFeatures): GeoJSON.FeatureCollection {
    this.routeFeatures = features;
    this.renderZoom = Math.floor(this.map.getZoom());
    return {type: 'FeatureCollection', features: renderRouteFeatures(features, this.renderZoom)};
  }

  private draw(): void {
    for (const marker of this.marks) marker.remove(); this.marks = [];
    const features: GeoJSON.Feature[] = [];
    this.routeStrokes = [];
    this.routeArrows = [];
    if (this.result && this.client) {
      const data = this.profile === 'transit' ? this.client.data.transit! : this.client.data;
      const byId = new Map(data.edges.map(edge => [edge.id, edge]));
      const alternatives = this.profile === 'transit' ? [] : this.drivingRoutes.map(({route}) => route).filter(route => route !== this.result);
      for (const route of [...alternatives, this.result]) {
        const alternative = route !== this.result;
        const strokes: RouteStroke[] = [];
        for (const traversal of route.traversals) {
          const edge = byId.get(traversal.edgeId)!, points = data.geometries[edge.geometryRef];
          const from = edge.reverse ? 1-traversal.fromFraction : traversal.fromFraction;
          const to = edge.reverse ? 1-traversal.toFraction : traversal.toFraction;
          strokes.push({properties: {...this.roadStyle.properties(edge), alternative, routeProfile: route.costProfile,
            mode: edge.mode, color: edge.color, schematic: edge.schematic ?? false, congestion: edge.congestion ?? -1},
            points: slice(points, cumulative(points), from, to)});
          if (edge.mode === 'RIDE') for (const [node, name] of [[edge.fromNode, edge.fromStop], [edge.toNode, edge.toStop]] as const)
            features.push({type: 'Feature', properties: {mode: 'STOP', color: edge.color, sourceKind: 'stop', sourceId: node.slice(5), name},
              geometry: {type: 'Point', coordinates: geo(data.nodes[node])}});
        }
        const roadFeatures = routeStrokeFeatures(strokes, !alternative && this.profile !== 'transit' ? 2 : Infinity)
          .map((feature, id) => ({...feature, id: alternative ? `${route.costProfile}:${id}` : id}));
        features.push(...roadFeatures);
        if (!alternative && this.profile !== 'transit') this.routeStrokes = roadFeatures;
      }
      this.routeArrows = turnArrowFeatures(this.client.data, this.result, this.roadStyle.widthMeters);
      features.push(...this.routeArrows);
    }
    for (const endpoint of ['origin', 'destination'] as const) {
      const value = this[endpoint]; if (!value) continue;
      if (value.place) features.push({type: 'Feature', properties: {mode: 'BUILDING', color: endpoint === 'origin' ? '#0067c0' : '#c52a3a'}, geometry: value.place.geometry});
      const element = document.createElement('button'); element.type = 'button'; element.className = `navigation-pin ${endpoint}`;
      setButtonContent(element, text(endpoint), endpoint === 'origin' ? 'map-pin' : 'flag');
      element.setAttribute('aria-label', text(endpoint === 'origin' ? 'start' : 'end'));
      const marker = new maplibregl.Marker({element, draggable: true}).setLngLat(geo(value.position)).addTo(this.map);
      marker.on('dragstart', () => { this.cancel(); this.resetResults();
        const source = this.map.getSource('navigation') as GeoJSONSource | undefined; source?.setData(this.renderCollection([])); });
      marker.on('drag', () => {
        window.clearTimeout(this.previewTimer);
        const operation = this.operation;
        this.previewTimer = window.setTimeout(() => {
          const point = marker.getLngLat(), position: XYZ = [point.lat*111195, 0, -point.lng*111195];
          void this.ensureClient().then(client => client.snap(position, this.profile, undefined,
            this.profile === 'transit' ? {} : this.drivingPreferences)).then(snaps => {
            if (operation !== this.operation) return;
            const source = this.map.getSource('navigation') as GeoJSONSource | undefined;
            source?.setData(this.renderCollection([{type: 'Feature', properties: {mode: 'ACCESS'},
              geometry: {type: 'LineString', coordinates: [geo(position), geo(snaps[0].position)]}}]));
          }).catch(error => this.fail(error, operation));
        }, 150);
      });
      marker.on('dragend', () => { const point = marker.getLngLat(); this.picking = endpoint; void this.choose([point.lat*111195, 0, -point.lng*111195], this.placeAt(this.map.project(point))); });
      this.marks.push(marker);
      features.push({type: 'Feature', properties: {mode: 'ACCESS'}, geometry: {type: 'LineString', coordinates: [geo(value.position), geo(value.snap.position)]}});
    }
    const collection = this.renderCollection(features);
    const source = this.map.getSource('navigation') as GeoJSONSource | undefined;
    if (source) { this.map.removeFeatureState({source: 'navigation'}); source.setData(collection); }
    else {
      if (!this.loader) return;
      // 短线段参与进度着色，不能由瓦片简化按长度过滤。
      this.map.addSource('navigation', {type: 'geojson', data: collection, tolerance: 0});
      for (const [id, casing] of [[lineIds[11], true], [lineIds[12], false]] as const)
        this.map.addLayer({id, type: 'line', source: 'navigation', filter: ['==', ['get', 'alternative'], true],
          layout: {'line-cap': 'round', 'line-join': 'round'}, paint: {
            'line-color': casing ? '#869AAE' : alternativeRouteColor, 'line-opacity': 1,
            'line-color-transition': {duration: 0}, 'line-width': this.roadStyle.width(casing)}});
      this.map.addLayer({id: lineIds[0], type: 'line', source: 'navigation', filter: ['all', ['!=', ['get', 'alternative'], true], ['in', ['get', 'mode'], ['literal', ['GROUND', 'ELEVATED', 'TUNNEL', 'RIDE']]]], layout: {'line-cap': 'round', 'line-join': 'round'}, paint: {'line-color': ['case', ['==', ['get', 'mode'], 'RIDE'], '#ffffff', '#195ba5'], 'line-width': this.roadStyle.width(true)}});
      this.map.addLayer({id: lineIds[1], type: 'line', source: 'navigation', filter: ['all', ['!=', ['get', 'alternative'], true], ['in', ['get', 'mode'], ['literal', ['GROUND', 'ELEVATED', 'TUNNEL']]]], layout: {'line-cap': 'round', 'line-join': 'round'}, paint: {'line-color': currentRouteColor, 'line-color-transition': {duration: 0}, 'line-width': this.roadStyle.width(false)}});
      this.map.addLayer({id: lineIds[2], type: 'line', source: 'navigation', filter: ['==', ['get', 'mode'], 'ACCESS'], paint: {'line-color': '#64748b', 'line-width': 2, 'line-dasharray': [2, 2]}});
      this.map.addLayer({id: lineIds[3], type: 'fill', source: 'navigation', filter: ['==', ['get', 'mode'], 'BUILDING'], paint: {'fill-color': ['get', 'color'], 'fill-opacity': .25}});
      this.map.addLayer({id: lineIds[4], type: 'line', source: 'navigation', filter: ['==', ['get', 'mode'], 'BUILDING'], paint: {'line-color': ['get', 'color'], 'line-width': 3}});
      this.map.addLayer({id: lineIds[5], type: 'line', source: 'navigation', filter: ['all', ['==', ['get', 'mode'], 'RIDE'], ['!=', ['get', 'schematic'], true]], layout: {'line-cap': 'round', 'line-join': 'round'}, paint: {'line-color': ['get', 'color'], 'line-width': 6}});
      this.map.addLayer({id: lineIds[6], type: 'line', source: 'navigation', filter: ['==', ['get', 'mode'], 'WALK'], paint: {'line-color': '#64748b', 'line-width': 4, 'line-dasharray': [1, 1]}});
      this.map.addLayer({id: lineIds[7], type: 'line', source: 'navigation', filter: ['all', ['==', ['get', 'mode'], 'RIDE'], ['==', ['get', 'schematic'], true]], paint: {'line-color': ['get', 'color'], 'line-width': 6, 'line-dasharray': [2, 1]}});
      this.map.addLayer({id: lineIds[8], type: 'circle', source: 'navigation', filter: ['==', ['get', 'mode'], 'STOP'], paint: {'circle-color': '#ffffff', 'circle-radius': 5, 'circle-stroke-color': ['get', 'color'], 'circle-stroke-width': 2}});
      const arrowFilter: ExpressionSpecification = ['all', ['==', ['get', 'mode'], 'TURN_ARROW'], ['>=', ['zoom'], ['get', 'minZoom']]];
      const arrowOpacity: ExpressionSpecification = ['case', ['boolean', ['feature-state', 'completed'], false], 0, 1];
      this.map.addLayer({id: lineIds[9], type: 'fill', source: 'navigation', filter: arrowFilter,
        paint: {'fill-color': '#ffffff', 'fill-opacity': arrowOpacity, 'fill-opacity-transition': {duration: 0}}});
      this.map.addLayer({id: lineIds[10], type: 'line', source: 'navigation', filter: arrowFilter,
        layout: {'line-join': 'round'}, paint: {'line-color': '#195ba5', 'line-width': arrowOutlineWidth,
          'line-opacity': arrowOpacity, 'line-opacity-transition': {duration: 0}}});
    }
    const progress = this.progressMeters;
    this.progressMeters = NaN; this.completedStrokes = 0; this.completedArrows = 0;
    this.simulation.setRouteStrokes(this.routeStrokes);
    this.drawProgress(this.simulation.active ? progress : null);
    this.simulation.refreshBuildings();
  }

  private drawProgress(meters: number | null): void {
    if ((this.progressMeters === null) !== (meters === null)) {
      for (const id of ['navigation-alternative-casing', 'navigation-alternative-road'])
        if (this.map.getLayer(id)) this.map.setLayoutProperty(id, 'visibility', meters === null ? 'visible' : 'none');
      this.updateRoutePopup(meters);
    }
    if (this.progressMeters === meters) return;
    this.progressMeters = meters;
    const target = meters ?? -1;
    while (this.completedArrows > 0 && this.routeArrows[this.completedArrows-1].properties!.passedAt > target) {
      const feature = this.routeArrows[--this.completedArrows];
      this.map.setFeatureState({source: 'navigation', id: feature.id!}, {completed: false});
    }
    while (this.completedArrows < this.routeArrows.length && this.routeArrows[this.completedArrows].properties!.passedAt <= target) {
      const feature = this.routeArrows[this.completedArrows++];
      this.map.setFeatureState({source: 'navigation', id: feature.id!}, {completed: true});
    }
    while (this.completedStrokes > 0 && this.routeStrokes[this.completedStrokes-1].properties!.routeEnd > target) {
      const feature = this.routeStrokes[--this.completedStrokes];
      this.map.setFeatureState({source: 'navigation', id: feature.id!}, {completed: false});
    }
    while (this.completedStrokes < this.routeStrokes.length && this.routeStrokes[this.completedStrokes].properties!.routeEnd <= target) {
      const feature = this.routeStrokes[this.completedStrokes++];
      this.map.setFeatureState({source: 'navigation', id: feature.id!}, {completed: true});
    }
  }

  refreshStyle(): void {
    if (this.result) this.draw();
    for (const [id, casing] of [['navigation-casing', true], ['navigation-road', false],
      ['navigation-alternative-casing', true], ['navigation-alternative-road', false]] as const)
      if (this.map.getLayer(id)) this.map.setPaintProperty(id, 'line-width', this.roadStyle.width(casing));
    this.simulation.refreshBuildings();
  }
}
