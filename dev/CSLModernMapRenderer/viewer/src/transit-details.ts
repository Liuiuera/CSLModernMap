import {i18n} from './i18n';
import {setButtonContent} from './control-icons';
import type {SearchFeature} from './preview-search';
import type {NavigationControl} from './routing/ui';
import type {Edge} from './routing/types';
import {lineLabel} from './transit-line-label';

// AFObject's station → line → station interaction, using this scene's IDs and exported stop order.
export class TransitDetails {
  readonly panel = document.createElement('section');
  private station?: SearchFeature;
  private line?: SearchFeature;
  private lines: SearchFeature[] = [];
  private readonly heading = document.createElement('h2');
  private readonly body = document.createElement('div');

  constructor(private navigation: NavigationControl, private highlight: (feature: SearchFeature | null) => void) {
    this.panel.className = 'preview-transit-details'; this.panel.hidden = true;
    this.heading.id = 'preview-transit-title'; this.heading.tabIndex = -1;
    this.panel.setAttribute('aria-labelledby', this.heading.id);
    this.panel.addEventListener('keydown', event => {
      if (event.key !== 'Escape') return;
      event.preventDefault(); event.stopPropagation(); this.back();
    });
  }

  open(feature: SearchFeature, lines: SearchFeature[]): void {
    this.lines = lines;
    this.station = feature.properties.geometryRole === 'station' ? feature : undefined;
    this.line = this.station ? undefined : feature;
    this.panel.hidden = false; this.render();
  }

  close(): void {
    if (this.panel.hidden) return;
    this.panel.hidden = true; this.station = this.line = undefined; this.lines = [];
    this.highlight(null);
  }

  private back(): void {
    if (this.line && this.station) { this.line = undefined; this.render(); }
    else {
      this.close();
      document.querySelector<HTMLInputElement>('.preview-search input')?.focus();
    }
  }

  render(focus = true): void {
    const feature = this.line ?? this.station;
    if (!feature) return;
    const navText = (key: string) => i18n.t('navigation_' + key);
    const bar = document.createElement('div'); bar.className = 'preview-detail-heading';
    this.heading.textContent = feature.properties.name || (this.line ? '#' + feature.properties.lineId : navText('station'));
    const close = document.createElement('button'); close.type = 'button';
    const returns = !!this.line && !!this.station;
    setButtonContent(close, i18n.t(returns ? 'controls_back' : 'controls_close'), returns ? 'arrow-back-up' : 'x');
    close.onclick = () => this.back();
    bar.append(this.heading, close); this.body.replaceChildren();
    this.panel.replaceChildren(bar, this.body); this.highlight(feature);
    if (focus) this.heading.focus({preventScroll: true});
    if (this.line) {
      const list = document.createElement('div'); this.body.append(list);
      void this.renderStops(this.line, list);
      return;
    }
    if (this.navigation.available && feature.geometry.type === 'Point') {
      const [lon, lat] = feature.geometry.coordinates;
      const actions = document.createElement('div'); actions.className = 'preview-place-actions';
      for (const side of ['origin', 'destination'] as const) {
        const button = document.createElement('button'); button.type = 'button';
        setButtonContent(button, navText(side === 'origin' ? 'start' : 'end'), side === 'origin' ? 'map-pin' : 'flag');
        button.onclick = () => this.navigation.choosePlace(side, [lat*111195, 0, -lon*111195],
          {name: feature.properties.name || navText('station'), geometry: feature.geometry});
        actions.append(button);
      }
      this.body.append(actions);
    }
    const served = new Set((feature.properties.servingLineIds ?? []).map(String));
    for (const line of this.lines.filter(item => served.has(String(item.properties.lineId)))) {
      const row = document.createElement('button'); row.type = 'button'; row.className = 'preview-serving-line';
      row.append(lineLabel(line.properties.name || '#' + line.properties.lineId, line.properties.color));
      row.onclick = () => { this.line = line; this.render(); };
      this.body.append(row);
    }
  }

  private async renderStops(line: SearchFeature, target: HTMLElement): Promise<void> {
    let edges: Edge[];
    try { edges = await this.navigation.lineStops(String(line.properties.lineId)); }
    catch (error) {
      if (this.line === line) target.textContent = String(error instanceof Error ? error.message : error);
      return;
    }
    if (!target.isConnected || this.line !== line) return;
    if (!edges.length) { target.textContent = i18n.t('controls_noStopSequence'); return; }
    const routes = new Map<string, Edge[]>();
    for (const edge of edges) {
      const route = routes.get(edge.routeId!);
      if (route) route.push(edge); else routes.set(edge.routeId!, [edge]);
    }
    const stopName = (name?: string) => name || i18n.t('navigation_unnamedStop');
    for (const route of routes.values()) {
      route.sort((a, b) => a.fromStopIndex! - b.fromStopIndex!);
      let list: HTMLOListElement, previous: Edge | undefined;
      for (const edge of route) {
        if (!previous || previous.toNode !== edge.fromNode || previous.toStopIndex !== edge.fromStopIndex) {
          list = document.createElement('ol'); list.className = 'preview-line-stops';
          list.style.setProperty('--line-color', line.properties.color);
          const first = document.createElement('li'); first.textContent = stopName(edge.fromStop);
          list.append(first); target.append(list);
        }
        const stop = document.createElement('li'), length = document.createElement('small');
        stop.textContent = stopName(edge.toStop);
        length.textContent = (edge.schematic ? '≈ ' : '') + Math.round(edge.lengthM).toLocaleString(i18n.language) + ' m';
        stop.append(length); list!.append(stop); previous = edge;
      }
    }
  }
}
