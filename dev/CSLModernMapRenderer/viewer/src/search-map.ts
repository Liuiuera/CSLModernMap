import {LngLatBounds, type Map as MapLibreMap} from 'maplibre-gl';
import {controlIcon} from './control-icons';
import type {Candidate, SearchFeature} from './preview-search';

export function placeIcon(item: Candidate, icons: Map<string, ImageData>) {
  const pixels = item.iconKey && icons.get(item.iconKey);
  if (!pixels) return controlIcon(item.kind === 'poi' ? 'map-pin' : item.kind === 'area' ? 'border-outer' : item.kind);
  const canvas = document.createElement('canvas');
  canvas.width = pixels.width; canvas.height = pixels.height;
  canvas.getContext('2d')!.putImageData(pixels, 0, 0);
  canvas.setAttribute('aria-hidden', 'true');
  return canvas;
}

type Position = [number, number];
function extend(bounds: LngLatBounds, coordinates: any[]): void {
  if (typeof coordinates[0] === 'number') bounds.extend(coordinates as Position);
  else for (const child of coordinates) extend(bounds, child);
}

export function placeAnchor(feature: SearchFeature): Position {
  if (feature.geometry.type === 'Point') return feature.geometry.coordinates as Position;
  if (feature.properties.navigationAnchor) return feature.properties.navigationAnchor;
  const bounds = new LngLatBounds();
  if ('coordinates' in feature.geometry) extend(bounds, feature.geometry.coordinates);
  return bounds.getCenter().toArray();
}

type Pin = {item: Candidate; point: Position; button?: HTMLButtonElement};

function pinFeatures({item}: Pin) {
  return item.roadParts ?? [item.feature];
}

export class SearchMap {
  private pins: Pin[] = [];
  private readonly layer = document.createElement('div');
  private active?: Pin;
  private overview?: {center: Position; zoom: number; bearing: number; pitch: number};
  private icons = new Map<string, ImageData>();
  private panel?: HTMLElement;
  private limit?: LngLatBounds;
  private timer?: number;
  onChoose!: (item: Candidate) => void;
  onHover!: (index: number) => void;

  constructor(private map: MapLibreMap,
    private highlight: (features: SearchFeature[]) => void,
    private prepare: () => void) {
    this.layer.className = 'search-pins';
    map.getContainer().append(this.layer);
    map.on('move', this.draw);
    map.on('resize', () => { if (this.layer.hidden) this.overview = undefined; else if (this.panel) this.fit(); });
  }

  setIcons(icons: Map<string, ImageData>) {
    this.icons = icons;
    for (const pin of this.pins) if (pin.button)
      pin.button.firstElementChild!.replaceWith(placeIcon(pin.item, icons));
  }

  show(items: Candidate[], panel: HTMLElement, delay = 0) {
    this.clear();
    if (!items.length) return;
    this.panel = panel;
    this.pins = items.map(item => ({item, point: placeAnchor(item.feature)}));
    this.layer.classList.toggle('compact', items.length > 12);
    this.timer = window.setTimeout(() => this.fit(), delay);
  }

  fit() {
    clearTimeout(this.timer);
    this.timer = undefined;
    if (!this.panel || !this.pins.length) return;
    this.prepare();
    this.frame(this.pins, this.panel);
    this.draw();
  }

  private frame(pins: Pin[], panel: HTMLElement) {
    const bounds = new LngLatBounds();
    const features = pins.flatMap(pinFeatures);
    this.highlight(features);
    for (const {geometry} of features) if ('coordinates' in geometry) extend(bounds, geometry.coordinates);
    for (const {point} of pins) bounds.extend(point);
    // In the iOS shell results share the bottom sheet with the search field.
    // Measure the entire sheet so pins remain visible above both.
    const sheet = panel.closest('html.ios .preview-search');
    const rect = (sheet ?? panel).getBoundingClientRect(), {clientWidth: w, clientHeight: h} = this.map.getCanvas();
    const rail = rect.right < w * .62;
    const bottomSheet = !rail && (sheet !== null || panel !== this.panel);
    const left = rail ? rect.right : 0, top = rail ? 0 : bottomSheet ? Math.min(h * .23, 100) : rect.bottom;
    const padding = {
      left: left + 48, right: rail ? 90 : 48,
      top: Math.min(h * .75, top + (rail ? 78 : bottomSheet ? 12 : 64)),
      bottom: bottomSheet ? Math.min(h * (sheet ? .68 : .5), h - rect.top + 12) : 38,
    };
    // 取景时让出面板占用的空间，退出搜索时恢复原边界。
    const limit = this.map.getMaxBounds();
    if (limit) { this.limit = limit; this.map.setMaxBounds(null); }
    this.map.fitBounds(bounds, {padding, maxZoom: 17, bearing: this.map.getBearing(), pitch: 0, linear: true, duration: 280});
  }

  detail(item: Candidate, panel: HTMLElement) {
    clearTimeout(this.timer);
    const map = this.map;
    if (this.pins.length && !map.isMoving() && this.timer === undefined)
      this.overview = {center: map.getCenter().toArray(), zoom: map.getZoom(), bearing: map.getBearing(), pitch: map.getPitch()};
    this.layer.hidden = true;
    this.prepare();
    this.frame([{item, point: placeAnchor(item.feature)}], panel);
  }

  back() {
    this.layer.hidden = false;
    if (this.overview) {
      this.highlight(this.pins.flatMap(pinFeatures));
      this.map.easeTo({...this.overview, duration: 260});
      this.overview = undefined;
      this.draw();
    } else this.fit();
  }

  clear() {
    clearTimeout(this.timer);
    if (this.limit) {
      this.map.setMaxBounds(this.limit);
      this.limit = undefined;
    }
    if (this.panel || this.layer.hidden) this.highlight([]);
    this.layer.replaceChildren(); this.layer.hidden = false;
    this.pins = []; this.active = this.panel = this.overview = undefined;
  }

  hover(index: number) {
    this.active?.button?.classList.remove('active');
    this.active = this.pins[index];
    this.active?.button?.classList.add('active');
  }

  private create(pin: Pin, index: number) {
    const button = document.createElement('button');
    button.type = 'button'; button.className = 'search-pin'; button.tabIndex = -1;
    button.title = pin.item.name;
    button.classList.toggle('active', pin === this.active);
    button.setAttribute('aria-label', `${index + 1} ${pin.item.name}`);
    button.append(placeIcon(pin.item, this.icons), String(index + 1));
    button.onclick = () => this.onChoose(pin.item);
    button.onpointerenter = () => this.onHover(index);
    button.onpointerleave = () => this.onHover(-1);
    this.layer.append(button);
    return button;
  }

  private readonly draw = () => {
    if (this.timer !== undefined || !this.pins.length || this.layer.hidden) return;
    this.pins.forEach((pin, index) => {
      const {x, y} = this.map.project(pin.point);
      const button = pin.button ??= this.create(pin, index);
      button.style.transform = `translate(${Math.round(x)}px,${Math.round(y)}px) translate(-50%,-100%)`;
    });
  };
}
