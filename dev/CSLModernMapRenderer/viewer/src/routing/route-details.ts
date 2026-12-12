import {i18n} from '../i18n';
import {spaceMixedText} from '../text-spacing';
import {timelineRow, walkingIcon} from '../transit-timeline';
import {lineCapsule} from '../transit-line-label';
import {WALK_SECONDS_PER_METER} from './journey-timing';
import {waitSeconds} from './line-timing';
import {traversalPoints} from './geometry';
import type {Endpoint, NavigationPackage, RouteResult, TransitCandidate, TransitLeg, XYZ} from './types';

type TransitData = NonNullable<NavigationPackage['transit']>;
const LONG_TRANSFER_METERS = 800;
export const text = (key: string, values: Record<string, string | number> = {}): string => i18n.t(`navigation_${key}`, values);
export const distanceLabel = (meters: number) => meters >= 1000 ? `${(meters/1000).toFixed(2)} km` : `${Math.round(meters)} m`;
export const durationLabel = (seconds: number): string => {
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
  const chip = navElement('span', 'walk-capsule');
  const time = minuteLabel(transfer?.walkingSeconds ?? meters * secondsPerMeter);
  chip.setAttribute('aria-label', text('walk')+' '+distanceLabel(meters)+' · '+time);
  chip.title = chip.getAttribute('aria-label')!;
  chip.append(walkingIcon(), time);
  return chip;
}

export function navElement<K extends keyof HTMLElementTagNameMap>(tag: K, name: string, content?: string): HTMLElementTagNameMap[K] {
  const element = document.createElement(tag);
  element.className = 'navigation-' + name;
  if (content !== undefined) element.textContent = content;
  return element;
}

export function transitChoice(card: HTMLButtonElement, candidate: TransitCandidate, routes: TransitCandidate[], data: TransitData) {
  card.dataset.candidateId = candidate.candidateId;
  const duration = navElement('span', 'duration', timelineMinutes(candidate.durationSeconds));
  duration.classList.toggle('has-estimate', candidate.durationSeconds != null);
  card.append(duration);
  transitCard(card, candidate, routes, data);

  const details = navElement('button', 'open-details');
  details.type = 'button';
  details.title = text('routeDetails');
  details.dataset.candidateId = candidate.candidateId;
  const rides = candidate.legs!.filter(leg => leg.mode === 'ride').map(leg => leg.name);
  details.setAttribute('aria-label', [details.title, duration.textContent, rides.join(' → ') || text('walkingOnly')].join(' · '));
  const icon = document.createElementNS('http://www.w3.org/2000/svg','svg');
  icon.setAttribute('viewBox','0 0 24 24'); icon.setAttribute('aria-hidden','true');
  icon.innerHTML = '<path d="M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>';
  details.append(icon);
  const row = navElement('div', 'choice'), actions = navElement('div', 'choice-actions');
  actions.append(details);
  row.append(card, actions);
  return {row, details};
}

function transitCard(card: HTMLButtonElement, candidate: TransitCandidate, routes: TransitCandidate[], data: TransitData): void {
  const via = navElement('span', 'via');
  card.append(navElement('span', 'distance', transitSubtitle(candidate)), via);
  const legs = candidate.legs!;
  const pace = data.costModel?.timeModel?.walkSecondsPerMeter ?? WALK_SECONDS_PER_METER;
  for (const [index, leg] of legs.entries()) {
    if (index) {
      const arrow = navElement('span', 'transfer-arrow', '▸');
      arrow.setAttribute('aria-hidden', 'true');
      via.append(arrow);
    }
    via.append(leg.mode === 'ride' ? lineCapsule(leg.name || text('transit'), leg.color)
      : walkCapsule(leg.distanceM, pace, leg.walkKind === 'transfer' ? legs[index + 1]?.transfer : undefined));
  }
  const long = legs.find(leg => leg.walkKind === 'transfer' && leg.distanceM > LONG_TRANSFER_METERS);
  if (long) card.append(navElement('span', 'transfer-notice', text('longTransfer') + ' ' + distanceLabel(long.distanceM)));
  if (routes.length < 2) return;
  const advantages = navElement('span', 'route-advantages');
  for (const [key, metric] of [
    ['walkingLess', (route: TransitCandidate) => route.walkingDistanceM!],
    ['transfersLess', (route: TransitCandidate) => Math.max(0, route.boardings!-1)],
    ['routeShorter', (route: TransitCandidate) => route.distanceM],
  ] as const) if (routes.every(other => other === candidate || metric(candidate) < metric(other))) {
    const badge = document.createElement('span');
    badge.textContent = text(key);
    advantages.append(badge);
  }
  card.append(advantages);
}

export function renderTransitItinerary(result: RouteResult, data: TransitData,
  {origin, destination, summary, steps, selectedLeg, selectLeg}: {
    origin: Endpoint | null; destination: Endpoint | null; summary: HTMLElement; steps: HTMLElement;
    selectedLeg: number | null; selectLeg(index: number, points: XYZ[]): void;
  }): void {
  const legs = result.legs!;
  summary.replaceChildren(navElement('span', 'transit-total', timelineMinutes(result.durationSeconds)),
    navElement('span', 'transit-subtitle', transitSubtitle(result)));

  const endpointName = (key: 'origin' | 'destination', station?: string) => {
    const endpoint = key === 'origin' ? origin : destination;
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
    content.append(navElement('div', 'event-title', spaceMixedText(heading)),
      navElement('div', 'event-info', spaceMixedText(description)));
    item.append(row);
    steps.append(item);
  };

  const stationName = (name?: string) => name ? spaceMixedText(name) : text('unnamedStop');
  const model = data.costModel?.timeModel;
  event('endpoint', 'transparent', neutral, text('timelineDepart'), start);

  for (const [index, leg] of legs.entries()) {
    const previous = legs[index-1], next = legs[index+1];
    if (leg.mode === 'walk') {
      if (leg.walkKind === 'transfer' && next?.transfer) continue;
      const destination = leg.toStopRef?.name ||
        (leg.walkKind === 'access' && rides[0] ? stationName(rides[0].fromStop) : end);
      event('walk', connector(previous?.color), connector(next?.color),
        text('timelineWalkTo', {place: destination}), text('timelineWalkDuration', {
          distance: distanceLabel(leg.distanceM), time: timelineMinutes(leg.distanceM * (model?.walkSecondsPerMeter ?? WALK_SECONDS_PER_METER)),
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
          distance: distanceLabel(transfer.walkingDistanceM), time});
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
    select.setAttribute('aria-pressed', String(selectedLeg === index));
    select.addEventListener('click', () => {
      steps.querySelectorAll('button.navigation-segment').forEach(button =>
        button.setAttribute('aria-pressed', String(button === select)));
      const edges = new Map(data.edges.map(edge => [edge.id, edge]));
      const points = result.traversals.slice(leg.traversalStart, leg.traversalEnd)
        .flatMap(part => traversalPoints(data, edges.get(part.edgeId)!, part));
      selectLeg(index, points);
    });
    boarding.content.append(select);
    const initialWait = leg === rides[0] ? waitSeconds(leg.transitKind!, model) : null;
    if (initialWait !== null) {
      boarding.content.append(navElement('div', 'event-info', text('timelineWait', {time: timelineMinutes(initialWait)})));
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
      const sequence = navElement('ol', 'timeline-stops');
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
        const name = document.createElement('span');
        name.textContent = stationName(stop.name);
        passing.content.append(name, navElement('span', 'event-info', timelineMinutes(stop.elapsedSeconds)));
        stopItem.append(passing.row);
        sequence.append(stopItem);
      }
      item.append(sequence);
    } else {
      boarding.content.append(navElement('div', 'event-info', description));
    }

    const alighting = timelineRow('ride-stop alighting', color, after);
    alighting.content.append(navElement('div', 'event-title', stationName(leg.toStop)));
    item.append(alighting.row);
    steps.append(item);
  }
  event('endpoint arrival', neutral, 'transparent', text('timelineArrive'), end);
}
