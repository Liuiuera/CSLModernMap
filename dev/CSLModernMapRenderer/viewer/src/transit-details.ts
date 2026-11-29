import {i18n} from './i18n';
import {setButtonContent} from './control-icons';
import type {SearchFeature} from './preview-search';
import type {NavigationControl} from './routing/ui';
import type {LineDirection} from './routing/line-inspection';
import {lineCapsule} from './transit-line-label';
import {spaceMixedText} from './text-spacing';
import './transit-details.css';

// Station groups and timeline markup ported from AFObject/CSLModernMap, d81a4eade3 (routing/ui.ts).
const navText = (key: string) => i18n.t('navigation_' + key);
const stopName = (name?: string) => name?.trim() ? spaceMixedText(name) : navText('unnamedStop');

const timelineRow = (kind: string, before: string, after: string) => {
  const row = document.createElement('div');
  row.className = 'navigation-timeline-row ' + kind;
  row.style.setProperty('--track-before', before);
  row.style.setProperty('--track-after', after);
  const rail = document.createElement('span');
  rail.className = 'navigation-timeline-rail';
  rail.setAttribute('aria-hidden', 'true');
  const marker = document.createElement('span');
  marker.className = 'navigation-timeline-marker';
  rail.append(marker);
  const content = document.createElement('div');
  content.className = 'navigation-event-content';
  row.append(rail, content);
  return {row, content};
};

export class TransitDetails {
  readonly panel = document.createElement('section');
  private station?: SearchFeature;
  private line?: SearchFeature;
  private lines: SearchFeature[] = [];
  private stations: SearchFeature[] = [];
  private readonly heading = document.createElement('h2');
  private readonly body = document.createElement('div');

  constructor(private navigation: NavigationControl, private highlight: (feature: SearchFeature | null) => void) {
    this.panel.className = 'preview-transit-details'; this.panel.hidden = true;
    this.body.className = 'navigation-station-lines';
    this.heading.id = 'preview-transit-title'; this.heading.tabIndex = -1;
    this.panel.setAttribute('aria-labelledby', this.heading.id);
    this.panel.addEventListener('keydown', event => {
      if (event.key !== 'Escape') return;
      event.preventDefault(); event.stopPropagation(); this.back();
    });
  }

  open(feature: SearchFeature, lines: SearchFeature[], stations: SearchFeature[]): void {
    this.lines = lines; this.stations = stations;
    this.station = feature.properties.geometryRole === 'station' ? feature : undefined;
    this.line = this.station ? undefined : feature;
    this.panel.hidden = false; this.render();
  }

  close(): void {
    if (this.panel.hidden) return;
    this.panel.hidden = true; this.station = this.line = undefined; this.lines = []; this.stations = [];
    this.highlight(null);
  }

  private back(): void {
    if (this.line && this.station) {
      const id = String(this.line.properties.lineId);
      this.line = undefined; this.render(false);
      this.body.querySelector<HTMLButtonElement>(`[data-line-id="${CSS.escape(id)}"]`)?.focus();
    }
    else {
      this.close();
      document.querySelector<HTMLInputElement>('.preview-search input')?.focus();
    }
  }

  render(focus = true): void {
    const feature = this.line ?? this.station;
    if (!feature) return;
    const bar = document.createElement('div'); bar.className = 'preview-detail-heading';
    const name = feature.properties.name || (this.line ? '#' + feature.properties.lineId : navText('station'));
    this.heading.replaceChildren(this.line ? lineCapsule(name, feature.properties.color) : spaceMixedText(name));
    const close = document.createElement('button'); close.type = 'button';
    const returns = !!this.line && !!this.station;
    setButtonContent(close, i18n.t(returns ? 'controls_back' : 'controls_close'), returns ? 'arrow-back-up' : 'x');
    close.onclick = () => this.back();
    bar.append(this.heading, close); this.body.replaceChildren(); this.body.scrollTop = 0;
    this.panel.replaceChildren(bar, this.body); this.highlight(feature);
    if (focus) this.heading.focus({preventScroll: true});
    if (this.line) {
      const list = document.createElement('div'); this.body.append(list);
      void this.renderStops(this.line, list);
      return;
    }
    if (this.navigation.available && feature.geometry.type === 'Point') {
      const [lon, lat] = feature.geometry.coordinates;
      const actions = document.createElement('div'); actions.className = 'navigation-place-actions';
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
    const preferred = ['metro', 'monorail', 'train', 'bus'];
    const servedLines = this.lines.filter(line => served.has(String(line.properties.lineId)));
    for (const kind of [...preferred, 'other']) {
      const lines = servedLines.filter(({properties}) =>
        kind === 'other' ? !preferred.includes(properties.kind) : properties.kind === kind);
      if (!lines.length) continue;
      const label = document.createElement('h3');
      label.className = 'navigation-station-mode'; label.textContent = kind === 'other' ? navText('transit') : navText(`placeMode_${kind}`);
      const list = document.createElement('div');
      list.className = 'navigation-station-line-group';
      for (const feature of lines) {
        const line = feature.properties;
        const button = document.createElement('button');
        button.type = 'button'; button.className = 'navigation-station-line';
        button.dataset.lineId = String(line.lineId);
        button.append(lineCapsule(line.name || `#${line.lineId}`, line.color));
        button.addEventListener('click', () => { this.line = feature; this.render(); });
        list.append(button);
      }
      this.body.append(label, list);
    }
  }

  private async renderStops(line: SearchFeature, target: HTMLElement): Promise<void> {
    let directions: LineDirection[];
    try {
      const stations = this.stations.flatMap(({properties: p}) => p.memberStopIds?.length
        ? [{stationId: String(p.stationId), memberStopIds: p.memberStopIds}] : []);
      directions = await this.navigation.lineDirections(String(line.properties.lineId), stations);
    } catch (error) {
      if (target.isConnected) target.textContent = error instanceof Error ? error.message : String(error);
      return;
    }
    if (!target.isConnected || this.line !== line) return;
    if (!directions.length) { target.textContent = i18n.t('controls_noStopSequence'); return; }

    const summary = document.createElement('p');
    summary.className = 'preview-line-summary';
    const list = document.createElement('ol');
    list.className = 'preview-line-stops'; list.setAttribute('role', 'list');
    if (directions.length > 1) {
      const picker = document.createElement('select');
      picker.className = 'preview-line-direction'; picker.setAttribute('aria-label', i18n.t('controls_lineDirection'));
      directions.forEach(({edges}, index) => {
        const label = stopName(edges[0].fromStop) + ' → ' + stopName(edges.at(-1)!.toStop);
        picker.add(new Option(`${index + 1}. ${label}`, String(index)));
      });
      picker.onchange = () => this.renderDirection(directions[picker.selectedIndex], summary, list);
      target.append(picker);
    }
    target.append(summary, list); this.renderDirection(directions[0], summary, list);
  }

  private renderDirection({edges, geometry, elapsedSeconds}: LineDirection, summary: HTMLElement, list: HTMLOListElement): void {
    const line = this.line!;
    const color = line.properties.color || 'var(--nav-secondary)';
    this.highlight({...line, geometry});
    const members = new Set((this.station?.properties.memberStopIds ?? []).map((id: unknown) => 'stop:' + id));
    const stops = [{node: edges[0].fromNode, name: edges[0].fromStop},
      ...edges.map(edge => ({node: edge.toNode, name: edge.toStop}))];
    const distanceM = edges.reduce((total, edge) => total + edge.lengthM, 0);
    const distance = new Intl.NumberFormat(i18n.language, {style: 'unit',
      unit: distanceM >= 1000 ? 'kilometer' : 'meter', maximumFractionDigits: distanceM >= 1000 ? 2 : 0});
    const minutes = new Intl.NumberFormat(i18n.language, {style: 'unit', unit: 'minute', maximumFractionDigits: 0});
    const rideTime = (seconds: number, total = false) => {
      if (seconds === 0) return navText('durationZero');
      if (seconds < 30) return navText('durationUnderMinute');
      return total ? i18n.t('navigation_durationMinutes', {minutes: Math.round(seconds / 60)})
        : spaceMixedText(minutes.format(seconds / 60));
    };
    summary.textContent = [i18n.t('navigation_lineStopCount', {count: stops.length}),
      spaceMixedText(distance.format(distanceM >= 1000 ? distanceM / 1000 : distanceM)), elapsedSeconds
        ? rideTime(elapsedSeconds.at(-1)!, true)
        : i18n.t('controls_noLineEstimate')].join(' · ');
    list.replaceChildren();
    for (const [index, stop] of stops.entries()) {
      const first = index === 0, last = index === stops.length - 1;
      const kind = first ? 'boarding' : last ? 'alighting' : 'via-stop';
      const {row, content} = timelineRow('ride-stop line-stop ' + kind,
        first ? 'transparent' : color, last ? 'transparent' : color);
      row.style.setProperty('--stop-color', color);
      const title = document.createElement('div'), info = document.createElement('div');
      title.className = 'navigation-event-title';
      title.textContent = stopName(stop.name);
      title.title = title.textContent;
      info.className = 'navigation-event-info';
      if (members.has(stop.node)) {
        const current = document.createElement('span'); current.textContent = i18n.t('controls_thisStation'); info.append(current);
      }
      if (elapsedSeconds) {
        const elapsed = document.createElement('span');
        elapsed.className = 'preview-stop-elapsed'; elapsed.textContent = rideTime(elapsedSeconds[index]);
        info.append(elapsed);
      }
      content.append(title, info);
      const item = document.createElement('li');
      item.append(row);
      if (!last) {
        const segment = document.createElement('div');
        segment.className = 'navigation-line-distance';
        segment.style.setProperty('--segment-color', color);
        segment.textContent = (edges[index].schematic ? '≈ ' : '') + `${Math.round(edges[index].lengthM).toLocaleString(i18n.language)} m`;
        item.append(segment);
      }
      list.append(item);
    }
  }
}
