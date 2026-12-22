import * as maplibregl from 'maplibre-gl';
import type {JumpToOptions, Map as MapLibreMap} from 'maplibre-gl';
import {i18n} from '../i18n';
import {controlIcon, setButtonContent, type ControlIcon} from '../control-icons';
import {completedRouteColor, missingRouteTrafficColor, mixedTrafficColor} from '../traffic-paint';
import {geo} from './geometry';
import {advance, angularDelta, approachZoom, guidanceDistance, nextManeuver, routeTrack, turnToward} from './simulation-motion';
import {maneuverIcons} from './maneuver-icons';
import {routePadding} from './viewport';
import {optionCards} from '../map-cards';
import type {Maneuver, RouteResult} from './types';
import './simulation.css';
import type {NavigationViewMode, Preview3D, ViewMode} from '../preview-3d';

const text = (key: string, values: Record<string, number> = {}): string => i18n.t(`simulation_${key}`, values);
const speedPresets = {slow: 150, standard: 300, fast: 600, fastest: 1200};
const simulationIcons: Record<string, ControlIcon> = {
  start: 'navigation', exit: 'logout', settings: 'adjustments', pause: 'player-pause', follow: 'navigation',
  restart: 'player-skip-back', overview: 'zoom-scan', play: 'player-play', resume: 'player-play', replay: 'arrow-back-up',
};
const updateText = (element: HTMLElement, value: string): void => {
  if (element.textContent !== value) element.textContent = value;
};

export class NavigationSimulation {
  readonly startButton: HTMLButtonElement;
  private readonly settings = document.createElement('div');
  private readonly instruction = document.createElement('div');
  private readonly guidance = document.createElement('div');
  private readonly footer = document.createElement('div');
  private readonly view: RadioNodeList;
  private readonly orientation: RadioNodeList;
  private readonly customSpeed = document.createElement('input');
  private readonly zoom = document.createElement('input');
  private readonly smooth = document.createElement('input');
  private readonly progress = document.createElement('input');
  private readonly speedValue = document.createElement('output');
  private readonly turn = document.createElement('span');
  private displayedTurn: Maneuver['kind'] | null = null;
  private readonly nextDistance = document.createElement('strong');
  private readonly nextRoad = document.createElement('span');
  private readonly remainingTime = document.createElement('strong');
  private readonly remainingDistance = document.createElement('strong');
  private readonly arrival = document.createElement('span');
  private readonly afterTurn = document.createElement('div');
  private readonly play: HTMLButtonElement;
  private readonly followButton: HTMLButtonElement;
  private readonly marker: maplibregl.Marker;
  private route: RouteResult | null = null;
  private track: ReturnType<typeof routeTrack> | null = null;
  private savedCamera: JumpToOptions | null = null;
  private savedView: ReturnType<Preview3D['snapshot']>['mode'] = 'flat';
  private meters = 0;
  private playing = false;
  private entering = false;
  private following = true;
  private speedKmh = speedPresets.standard;
  private heading = 0;
  private bearing = 0;
  private pitch = 0;
  private turnDistance = 0;
  private frame = 0;
  private previousTime = 0;
  private uiTime = 0;
  private displayedMeters = -1;
  private readonly languageChanged = () => this.translate();
  private readonly visibilityChanged = () => {
    if (document.hidden) { this.pause(); cancelAnimationFrame(this.frame); this.frame = 0; }
    else this.wake();
  };
  private readonly zoomValue = document.createElement('output');
  private zoomOffset = 0;
  private baseZoom(): number {
    // 以地图 CSS 高度维持前方视距。限制自动基准，手动偏移在此范围之外仍生效。
    const height = this.map.getContainer().clientHeight;
    return Math.max(15.7, Math.min(16.6, 16.3 + Math.log2(height / 800)));
  }
  private readonly resized = () => {
    this.zoom.value = (this.baseZoom() + this.zoomOffset).toFixed(1);
    this.zoomValue.value = Number(this.zoom.value).toFixed(1);
    this.wake();
  };
  private readonly entered = () => {
    this.entering = false; this.previousTime = performance.now();
    this.bearing = this.map.getBearing(); this.pitch = this.map.getPitch(); this.wake();
  };
  private readonly mapGesture = (event: {originalEvent?: Event}) => {
    if (this.active && event.originalEvent) this.detach();
  };

  constructor(private readonly map: MapLibreMap, private readonly root: HTMLElement,
    private readonly progressChanged: (meters: number | null) => void, private readonly preview3d: Preview3D) {
    this.startButton = this.button('start', () => this.start());
    this.startButton.className = 'navigation-simulate'; this.startButton.hidden = true;
    this.settings.className = 'navigation-simulation-settings';
    this.instruction.className = 'navigation-simulation-instruction';
    this.footer.className = 'navigation-simulation-footer';
    const heading = document.createElement('div'); heading.className = 'navigation-heading';
    const title = document.createElement('h2'); title.dataset.simulationKey = 'settings';
    const exit = this.button('exit', () => { this.stop(); this.startButton.focus(); });
    exit.className = 'map-exit';
    heading.append(title);
    const options = document.createElement('form'); options.className = 'navigation-simulation-options';
    options.onsubmit = event => { event.preventDefault(); this.customSpeed.blur(); };
    this.view = this.cards(options, 'view', ['flat', 'tilt', 'buildings'], 'buildings', () => {
      this.preview3d.setMode(this.view.value as NavigationViewMode, false);
      if (!this.following) this.map.easeTo({pitch: this.targetPitch(), duration: 250});
      this.wake();
    });
    this.orientation = this.cards(options, 'orientation', ['north', 'heading'], 'heading', () => this.follow());
    this.customSpeed.type = 'number'; this.customSpeed.min = '0'; this.customSpeed.step = 'any';
    this.customSpeed.required = true; this.customSpeed.disabled = true; this.customSpeed.value = String(this.speedKmh);
    this.customSpeed.inputMode = 'decimal'; this.customSpeed.dataset.simulationLabel = 'customSpeed';
    const speedRow = document.createElement('div'); speedRow.className = 'map-speed';
    const speedTitle = document.createElement('span'); speedTitle.dataset.simulationKey = 'speed';
    const custom = document.createElement('label'); custom.hidden = true;
    custom.append(this.customSpeed, 'km/h');
    this.speedValue.textContent = `${this.speedKmh} km/h`;
    speedRow.append(speedTitle, this.speedValue, custom); options.append(speedRow);
    this.cards(options, 'speed', [...Object.keys(speedPresets), 'custom'], 'standard', key => {
      this.customSpeed.disabled = custom.hidden = key !== 'custom'; this.speedValue.hidden = !custom.hidden;
      if (custom.hidden) this.setSpeed(speedPresets[key as keyof typeof speedPresets]);
      else { this.applyCustomSpeed(); this.customSpeed.focus(); this.customSpeed.select(); }
    });
    this.range(this.zoom, 14, 21, .1, this.baseZoom());
    this.smooth.type = 'checkbox'; this.smooth.checked = true;
    this.smooth.setAttribute('role', 'switch');
    this.zoomValue.value = Number(this.zoom.value).toFixed(1);
    const tuning = document.createElement('div'); tuning.className = 'map-tuning';
    tuning.append(this.field('zoom', this.zoom, this.zoomValue), this.field('smooth', this.smooth));
    options.append(tuning);
    const settingsToggle = this.button('settings', () => {
      const expanded = this.settings.classList.toggle('expanded'); settingsToggle.setAttribute('aria-expanded', String(expanded));
    });
    settingsToggle.className = 'navigation-simulation-settings-toggle'; settingsToggle.setAttribute('aria-expanded', 'false');
    this.settings.append(heading, options);
    this.turn.className = 'navigation-simulation-turn'; this.turn.setAttribute('aria-hidden', 'true');
    const maneuver = document.createElement('div'); maneuver.append(this.nextDistance, this.nextRoad);
    this.afterTurn.className = 'map-after-turn';
    this.instruction.append(this.turn, maneuver);
    this.guidance.className = 'map-guidance';
    this.guidance.append(this.instruction, this.afterTurn);
    const metrics = document.createElement('div'); metrics.className = 'navigation-simulation-metrics';
    for (const [key, value] of [['remainingTime', this.remainingTime], ['remainingDistance', this.remainingDistance]] as const) {
      const item = document.createElement('div'), label = document.createElement('span'); label.dataset.simulationKey = key;
      item.append(value, label); metrics.append(item);
    }
    const actions = document.createElement('div'); actions.className = 'navigation-actions';
    this.play = this.button('pause', () => this.playing ? this.pause() : this.resume());
    delete this.play.dataset.simulationKey; this.play.className = 'navigation-simulation-play';
    this.followButton = this.button('follow', () => this.follow());
    this.arrival.className = 'map-arrival'; metrics.append(this.arrival);
    const extras = document.createElement('div'); extras.className = 'map-extras';
    const dismiss = () => this.closeSettings();
    const close = document.createElement('button');
    close.type = 'button'; close.className = 'map-dismiss';
    close.append(controlIcon('x')); close.onclick = dismiss; heading.append(close);
    extras.append(this.button('restart', () => { dismiss(); this.pause(); this.seek(0); this.follow(); }),
      this.button('overview', () => { dismiss(); this.overview(); }));
    this.settings.append(extras);
    this.map.on('click', this.dismissSettings);
    const floating = document.createElement('aside'); floating.className = 'map-floating';
    floating.append(this.settings, this.followButton);
    actions.append(settingsToggle, this.play, exit);
    this.range(this.progress, 0, 1000, 1, 0); this.progress.className = 'navigation-simulation-progress';
    this.progress.style.setProperty('--navigation-completed-color', completedRouteColor);
    this.progress.dataset.simulationLabel = 'progress';
    this.footer.append(metrics, this.progress, actions);
    this.settings.hidden = this.instruction.hidden = this.footer.hidden = true;
    root.append(this.guidance, floating, this.footer);
    const element = document.createElement('div'); element.className = 'navigation-car';
    element.innerHTML = '<svg viewBox="0 0 36 42" width="36" height="42" aria-hidden="true"><path d="M18 3L32 36L18 29L4 36Z" stroke-width="3" stroke-linejoin="round"/></svg>';
    this.marker = new maplibregl.Marker({element, rotationAlignment: 'map', pitchAlignment: 'viewport'});
    this.smooth.onchange = () => this.wake();
    this.customSpeed.oninput = () => this.applyCustomSpeed();
    this.customSpeed.onchange = () => this.customSpeed.reportValidity();
    this.zoom.oninput = () => {
      this.zoomOffset = Number(this.zoom.value) - this.baseZoom();
      this.zoomValue.value = Number(this.zoom.value).toFixed(1);
      this.follow(); this.map.setZoom(Number(this.zoom.value));
    };
    this.progress.oninput = () => { if (this.track) this.seek(Number(this.progress.value)/1000*this.track.total); };
    map.on('pitchstart', this.mapGesture); map.on('dragstart', this.mapGesture); map.on('zoomstart', this.mapGesture); map.on('rotatestart', this.mapGesture);
    map.on('resize', this.resized);
    document.addEventListener('visibilitychange', this.visibilityChanged);
    i18n.on('languageChanged', this.languageChanged); this.translate();
  }

  get active(): boolean { return this.savedCamera !== null; }
  private readonly dismissSettings = () => this.closeSettings();
  closeSettings(): boolean {
    if (!this.settings.classList.contains('expanded')) return false;
    this.settings.classList.remove('expanded');
    this.root.querySelector('.navigation-simulation-settings-toggle')!.setAttribute('aria-expanded','false');
    return true;
  }
  get followingCamera(): boolean { return this.active && this.following; }

  private setSpeed(speed: number): void {
    this.advanceClock(performance.now()); this.speedKmh = speed;
    this.speedValue.textContent = `${speed} km/h`; this.updateUI();
  }
  private applyCustomSpeed(): void {
    const speed = this.customSpeed.valueAsNumber;
    const valid = Number.isFinite(speed) && speed > 0;
    this.customSpeed.setCustomValidity(valid ? '' : text('invalidSpeed'));
    if (valid) this.setSpeed(speed);
  }

  private button(key: string, action: () => void): HTMLButtonElement {
    const b = document.createElement('button'); b.type = 'button'; b.dataset.simulationKey = key;
    setButtonContent(b, text(key), simulationIcons[key]); b.onclick = action; return b;
  }
  private cards(parent: HTMLFormElement, group: string, keys: string[], initial: string, change: (key: string) => void): RadioNodeList {
    parent.append(optionCards(group, keys, initial, change));
    return parent.elements.namedItem(group) as RadioNodeList;
  }
  private range(input: HTMLInputElement, min: number, max: number, step: number, value: number): void {
    input.type = 'range'; input.min = String(min); input.max = String(max); input.step = String(step); input.value = String(value);
  }
  private field(key: string, control: HTMLElement, output?: HTMLElement): HTMLLabelElement {
    const label = document.createElement('label'), caption = document.createElement('span'); caption.dataset.simulationKey = key;
    control.dataset.simulationLabel = key; label.append(caption, control); if (output) label.append(output); return label;
  }
  private translate(): void {
    for (const el of this.root.querySelectorAll<HTMLElement>('[data-simulation-key]')) {
      const key = el.dataset.simulationKey!;
      if (el instanceof HTMLButtonElement) setButtonContent(el, text(key), simulationIcons[key]);
      else el.textContent = text(key);
    }
    for (const el of this.root.querySelectorAll<HTMLElement>('[data-simulation-label]')) el.setAttribute('aria-label', text(el.dataset.simulationLabel!));
    this.settings.querySelector('.map-dismiss')!.setAttribute('aria-label', i18n.t('controls_close'));
    delete this.afterTurn.dataset.kind;
    this.settings.querySelector<HTMLElement>('[data-simulation-key=buildings]')!.title = text('buildingHeight');
    setButtonContent(this.startButton, text('start'), 'navigation'); this.updateUI();
  }

  setRoute(route: RouteResult | null): void {
    if (this.route === route) return;
    this.stop(); this.route = route;
    this.track = route && route.costProfile !== 'transit' && route.distanceM > 0 ? routeTrack(route.geometry) : null;
    this.startButton.hidden = this.track === null;
  }
  setRouteStrokes(features: GeoJSON.Feature[]): void {
    const total = Number(features.at(-1)?.properties?.routeEnd ?? 0);
    const runs: {color: string; start: number; end: number}[] = [];
    for (const {properties: p} of features) {
      const color = mixedTrafficColor(p!.congestion, p!.trafficNeighbor, p!.trafficBlend, missingRouteTrafficColor);
      const previous = runs.at(-1);
      if (previous?.color === color && previous.end === p!.routeStart) previous.end = p!.routeEnd;
      else runs.push({color, start: p!.routeStart, end: p!.routeEnd});
    }
    const stops = runs.flatMap(({color, start, end}) => [`${color} ${start/total*100}%`, `${color} ${end/total*100}%`]);
    this.progress.style.setProperty('--navigation-traffic', total > 0 ? `linear-gradient(to right,${stops.join(',')})` : '#D9DDDA');
    this.displayedMeters = -1;
    this.updateUI();
  }
  private start(): void {
    if (!this.track || this.active) return;
    this.map.stop();
    this.savedView = this.preview3d.mode;
    this.savedCamera = {center: this.map.getCenter(), zoom: this.map.getZoom(), bearing: this.map.getBearing(),
      pitch: this.map.getPitch(), padding: {...this.map.getPadding()}};
    this.preview3d.setMode(this.view.value as NavigationViewMode, false);
    this.root.classList.add('navigation-simulation-active');
    this.settings.hidden = this.instruction.hidden = this.footer.hidden = false;
    this.meters = 0; this.heading = this.track.heading(0);
    this.bearing = this.orientation.value === 'north' ? 0 : this.heading; this.pitch = this.targetPitch();
    const center = geo(this.track.at(0));
    this.marker.setLngLat(center).addTo(this.map);
    this.following = true; this.playing = true; this.previousTime = performance.now();
    this.updateUI();
    this.entering = true;
    this.map.once('moveend', this.entered);
    this.map.easeTo({center, zoom: this.targetZoom(),
      bearing: this.bearing, pitch: this.pitch, padding: this.followPadding(),
      duration: 1500, easing: t => t*t*(3-2*t)});
    this.wake(); this.play.focus();
  }
  stop(restoreCamera = true): void {
    if (!this.active) return;
    this.playing = false; cancelAnimationFrame(this.frame); this.frame = 0;
    this.progressChanged(null);
    this.cancelEntry();
    this.marker.remove();
    this.preview3d.setMode(this.savedView, false);
    this.root.classList.remove('navigation-simulation-active');
    this.closeSettings();
    this.settings.hidden = this.instruction.hidden = this.footer.hidden = true;
    const camera = this.savedCamera!; this.savedCamera = null; this.map.stop();
    if (restoreCamera) this.map.jumpTo(camera);
  }
  private advanceClock(now: number): number {
    const dt = (now-this.previousTime)/1000; this.previousTime = now;
    if (this.playing && !this.entering && this.track) {
      this.meters = advance(this.meters, this.speedKmh, dt, this.track.total);
      if (this.meters >= this.track.total) this.playing = false;
    }
    return dt;
  }
  private pause(): void {
    if (!this.active) return;
    this.advanceClock(performance.now()); this.playing = false; this.updateUI();
  }
  private resume(): void {
    if (!this.track) return;
    if (this.meters >= this.track.total) this.seek(0);
    this.playing = true; this.previousTime = performance.now(); this.updateUI(); this.wake();
  }
  private seek(meters: number): void {
    if (!this.track) return;
    this.cancelEntry();
    this.meters = meters; this.previousTime = performance.now(); this.heading = this.track.heading(meters);
    if (meters >= this.track.total) this.playing = false;
    this.updateUI(); this.render(0); this.wake();
  }
  private cancelEntry(): void {
    if (!this.entering) return;
    this.map.off('moveend', this.entered); this.entering = false; this.map.stop();
    this.bearing = this.map.getBearing(); this.pitch = this.map.getPitch();
    this.previousTime = performance.now();
  }
  private detach(): void { this.cancelEntry(); this.following = false; this.updateUI(); }
  private follow(): void {
    this.cancelEntry();
    this.map.stop(); this.following = true; this.bearing = this.map.getBearing(); this.pitch = this.map.getPitch(); this.updateUI(); this.wake();
  }
  private overview(): void {
    if (!this.route) return;
    this.detach(); this.view.value = 'flat'; this.preview3d.setMode('flat');
    const bounds = new maplibregl.LngLatBounds(); this.route.geometry.forEach(p => bounds.extend(geo(p)));
    const padding = routePadding(this.map, this.guidance, this.footer);
    if (padding) this.map.fitBounds(bounds, {bearing: 0, pitch: 0, maxZoom: 18, duration: 300, padding});
  }
  private targetPitch(): number { return this.view.value === 'flat' ? 0 : 52; }
  private targetZoom(): number {
    return approachZoom(Number(this.zoom.value), this.turnDistance);
  }
  private followPadding() {
    return {top: this.map.getContainer().clientHeight*.16, bottom: 0, left: 0, right: 0};
  }
  setView(mode: ViewMode): void {
    if (!this.active) return;
    this.view.value = mode === 'terrain' ? 'buildings' : mode; this.detach();
  }
  refreshBuildings(): void { this.preview3d.refresh(); }
  private render(dt: number): boolean {
    if (!this.track) return false;
    const smooth = this.smooth.checked, center = geo(this.track.at(this.meters));
    const targetHeading = this.track.heading(this.meters, smooth ? 18 : 2);
    this.heading = smooth ? turnToward(this.heading, targetHeading, dt, .12, 180) : targetHeading;
    const headingPending = smooth && Math.abs(angularDelta(this.heading, targetHeading)) > .01;
    if (!headingPending) this.heading = targetHeading;
    const markerCenter = this.marker.getLngLat();
    if (markerCenter.lng !== center[0] || markerCenter.lat !== center[1]) this.marker.setLngLat(center);
    if (this.marker.getRotation() !== this.heading) this.marker.setRotation(this.heading);
    if (!this.following || this.entering) return headingPending;
    const target = this.orientation.value === 'north' ? 0
      : smooth ? this.track.heading(this.meters+8, 24) : targetHeading;
    this.bearing = smooth ? turnToward(this.bearing, target, dt) : target;
    const bearingPending = smooth && Math.abs(angularDelta(this.bearing, target)) > .01;
    if (!bearingPending) this.bearing = target;
    const targetPitch = this.targetPitch();
    this.pitch += (targetPitch-this.pitch)*(1-Math.exp(-dt/.22));
    if (Math.abs(targetPitch-this.pitch) <= .01) this.pitch = targetPitch;
    const padding = this.followPadding();
    const currentZoom = this.map.getZoom(), targetZoom = this.targetZoom();
    const deltaZoom = (targetZoom-currentZoom)*(1-Math.exp(-dt/3));
    // 自动缩放独立于转向开关；小于千分之一级时收敛，暂停后不保留浮点尾巴。
    const zoom = Math.abs(targetZoom-currentZoom) <= .001 ? targetZoom
      : currentZoom+Math.max(-.15*dt, Math.min(.15*dt, deltaZoom));
    const last = this.map.getCenter(), oldPadding = this.map.getPadding();
    if (Math.abs(last.lng-center[0]) > 1e-10 || Math.abs(last.lat-center[1]) > 1e-10
        || Math.abs(angularDelta(this.map.getBearing(), this.bearing)) > 1e-8
        || Math.abs(this.map.getPitch()-this.pitch) > 1e-8 || Math.abs(currentZoom-zoom) > 1e-10
        || Math.abs((oldPadding.top ?? 0)-padding.top) > .1 || oldPadding.left !== padding.left)
      this.map.jumpTo({center, bearing: this.bearing, pitch: this.pitch, zoom, padding});
    return headingPending || bearingPending || this.pitch !== targetPitch || zoom !== targetZoom;
  }
  private updateUI(): void {
    const key = this.playing ? 'pause' : this.track && this.meters >= this.track.total ? 'replay' : this.meters > 0 ? 'resume' : 'play';
    if (this.play.dataset.simulationKey !== key) {
      this.play.dataset.simulationKey = key;
      setButtonContent(this.play, text(key), simulationIcons[key]);
    }
    this.followButton.hidden = this.following;
    if (!this.track || !this.route) return;
    const next = nextManeuver(this.route, this.meters);
    this.turnDistance = this.track.straightAhead(this.meters, next.remainingM);
    const remaining = Math.max(0, this.track.total-this.meters), seconds = Math.ceil(remaining/(this.speedKmh/3.6));
    updateText(this.remainingDistance, guidanceDistance(remaining));
    const eta = new Date(Date.now() + seconds * 1000);
    const clock = [eta.getHours(),eta.getMinutes()].map(v => String(v).padStart(2,'0')).join(':');
    updateText(this.arrival, remaining < .1 ? i18n.t('map_arrived') : i18n.t('map_eta', {time:clock}));
    updateText(this.remainingTime, seconds < 60 ? text('seconds', {seconds})
      : text('minutes', {minutes: Math.floor(seconds/60), seconds: seconds%60}));
    this.updateProgress();
    this.progress.setAttribute('aria-valuetext', `${Math.round(this.meters/this.track.total*100)}%`);
    if (this.displayedTurn !== next.kind) {
      this.turn.replaceChildren(controlIcon(maneuverIcons[next.kind]));
      this.displayedTurn = next.kind;
    }
    const after = next.kind !== 'arrive' ? nextManeuver(this.route, this.meters + next.remainingM) : null;
    this.afterTurn.hidden = !after;
    if (after && this.afterTurn.dataset.kind !== after.kind) {
      this.afterTurn.dataset.kind = after.kind;
      this.afterTurn.replaceChildren(i18n.t('map_then'),controlIcon(maneuverIcons[after.kind]));
      this.afterTurn.setAttribute('aria-label',i18n.t('map_then') + ' ' + (after.kind === 'uTurn' ? i18n.t('navigation_uTurn') : text(after.kind)));
    }
    updateText(this.nextDistance, remaining < .1 ? text('arrived') : guidanceDistance(next.remainingM));
    const instruction = next.kind === 'uTurn' ? i18n.t('navigation_uTurn') : text(next.kind);
    updateText(this.nextRoad, instruction+(next.kind === 'arrive' ? '' : ` · ${next.roadName || text('unnamed')}`));
  }
  private wake(): void {
    if (!this.active || this.frame || document.hidden) return;
    this.previousTime = performance.now(); this.frame = requestAnimationFrame(this.tick);
  }
  private readonly tick = (now: number): void => {
    this.frame = 0;
    if (!this.active || document.hidden) return;
    const wasPlaying = this.playing, dt = this.advanceClock(now);
    if (wasPlaying && !this.entering && (!this.playing || now-this.uiTime >= 250)) {
      this.updateUI(); this.uiTime = now;
    } else this.updateProgress();
    const settling = this.render(dt);
    if (this.playing || this.entering || settling) this.frame = requestAnimationFrame(this.tick);
  };
  private updateProgress(): void {
    if (!this.track) return;
    if (this.displayedMeters !== this.meters) {
      this.displayedMeters = this.meters;
      this.progress.value = String(this.meters/this.track.total*1000);
      this.progress.style.setProperty('--navigation-completed', `${this.meters/this.track.total*100}%`);
    }
    if (this.active) this.progressChanged(this.meters);
  }
  dispose(): void {
    this.stop(); this.settings.remove(); this.instruction.remove(); this.footer.remove();
    this.map.off('pitchstart', this.mapGesture); this.map.off('dragstart', this.mapGesture); this.map.off('zoomstart', this.mapGesture); this.map.off('rotatestart', this.mapGesture);
    this.map.off('click', this.dismissSettings);
    this.map.off('resize', this.resized);
    document.removeEventListener('visibilitychange', this.visibilityChanged); i18n.off('languageChanged', this.languageChanged);
  }
}
