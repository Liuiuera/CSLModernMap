import {lineElapsedSeconds, waitSeconds} from './line-timing';
import type {Edge, NavigationPackage, Snap, TransitCandidate, TransitLeg} from './types';

// AFObject/CSLModernMap d81a4eade3, time-planner.ts: walking, boarding and transfer estimates.
export const WALK_SECONDS_PER_METER = 16 * 60 / 1000;

export class JourneyTiming {
  private readonly rides = new Map<string, Edge>();
  private readonly owners = new Map<string, Set<string>>();

  constructor(data: NonNullable<NavigationPackage['transit']>) {
    for (const edge of data.edges) if (edge.mode === 'RIDE') this.rides.set(edge.id, edge);
    for (const [station, object] of Object.entries(data.stationObjects ?? {})) {
      for (const id of object.platforms) {
        const owners = this.owners.get(id) ?? new Set<string>();
        owners.add(station); this.owners.set(id, owners);
      }
    }
  }

  // Annotate the Viewer's copy after the Worker has ranked the snapshot routes.
  apply(route: TransitCandidate, origin: Snap, destination: Snap): void {
    const legs = route.legs = route.legs!.filter(leg => leg.mode === 'ride' || leg.distanceM > 0);
    for (const [side, snap] of [origin, destination].entries()) {
      if (!snap.distanceM) continue;
      route.distanceM += snap.distanceM; route.walkingDistanceM! += snap.distanceM;
      const leg = side ? legs.at(-1) : legs[0];
      if (leg?.mode === 'walk') leg.distanceM += snap.distanceM;
      else {
        const index = side ? route.traversals.length : 0;
        const walk: TransitLeg = {mode: 'walk', name: '', stops: 0, distanceM: snap.distanceM,
          traversalStart: index, traversalEnd: index, walkKind: !route.boardings ? 'walking-only' : side ? 'egress' : 'access'};
        if (side) legs.push(walk); else legs.unshift(walk);
      }
    }
    let total = 0, complete = true;
    let lastStop: string | undefined;
    for (const [index, leg] of legs.entries()) {
      if (leg.mode === 'walk') {
        if (leg.walkKind !== 'transfer') total += leg.distanceM * WALK_SECONDS_PER_METER;
        continue;
      }
      const edges = route.traversals.slice(leg.traversalStart, leg.traversalEnd).map(part => this.rides.get(part.edgeId)!);
      const elapsed = lineElapsedSeconds(edges);
      const wait = waitSeconds(leg.transitKind!);
      if (elapsed) {
        leg.stopSequence!.forEach((stop, i) => { stop.elapsedSeconds = elapsed[i]; });
        total += elapsed.at(-1)!;
      } else complete = false;
      const firstStop = leg.stopSequence![0].stopId;
      if (lastStop !== undefined) {
        const previous = legs[index - 1];
        const meters = previous.walkKind === 'transfer' ? previous.distanceM : 0;
        const sameStation = lastStop === firstStop ||
          [...(this.owners.get(lastStop) ?? [])].some(station => this.owners.get(firstStop)?.has(station));
        // The 100 m minimum is a timing assumption. Keep measured walking distance in the UI.
        const connection = sameStation ? 60 : Math.max(100, meters) * WALK_SECONDS_PER_METER;
        leg.transfer = {sameStation, walkingDistanceM: meters, walkingSeconds: connection, durationSeconds: wait === null ? null : connection + wait};
        total += connection;
      }
      if (wait !== null) total += wait;
      lastStop = leg.stopSequence!.at(-1)!.stopId;
    }
    route.durationSeconds = complete ? total : null;
    route.durationModel = complete ? 'cs1-transit-time-v1' : null;
    route.quality.duration = route.durationModel ?? 'unavailable';
  }
}
