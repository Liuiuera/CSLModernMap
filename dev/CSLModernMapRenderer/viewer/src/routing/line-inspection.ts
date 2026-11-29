// Direction and branch detection from AFObject/CSLModernMap, 7ea6115.
// The current export keeps platform ownership on map stations. Expose all directions to the picker.
import {cumulative, distance, geo, planarDistance, pointAt} from './geometry';
import {lineElapsedSeconds} from './line-timing';
import type {Edge, NavigationPackage} from './types';

export type StationPlatforms = {stationId: string; memberStopIds: (number | string)[]};
export type LineDirection = {edges: Edge[]; geometry: GeoJSON.LineString; elapsedSeconds: number[] | null};

function follows(before: Edge, after: Edge): boolean {
  return before.toStopIndex === after.fromStopIndex && before.toNode === after.fromNode;
}

export function inspectLineDirections(data: NonNullable<NavigationPackage['transit']>, lineId: string,
  stations: StationPlatforms[]): LineDirection[] {
  const routes = new Map<string, Edge[]>();
  for (const edge of data.edges) {
    if (edge.mode !== 'RIDE' || edge.lineId !== lineId || !edge.routeId) continue;
    let route = routes.get(edge.routeId);
    if (!route) routes.set(edge.routeId, route = []);
    route.push(edge);
  }
  if (!routes.size) return [];

  const stationOwners = new Map<string, Set<string>>();
  for (const {stationId: id, memberStopIds} of stations) {
    for (const platform of memberStopIds) {
      const node = 'stop:' + platform;
      let owners = stationOwners.get(node);
      if (!owners) stationOwners.set(node, owners = new Set());
      owners.add(id);
    }
  }
  const returnsToPreviousStation = (incoming: Edge, outgoing: Edge): boolean => {
    const a = incoming.fromNode, b = outgoing.toNode;
    if (a === b) return true;
    if ([...(stationOwners.get(a) ?? [])].some(owner => stationOwners.get(b)?.has(owner))) return true;
    const name = incoming.fromStop?.trim().toLowerCase();
    return Boolean(name && name === outgoing.toStop?.trim().toLowerCase() && distance(data.nodes[a], data.nodes[b]) < 200);
  };
  const retracesApproach = (incoming: Edge, outgoing: Edge): boolean => {
    if (incoming.schematic || outgoing.schematic) return false;
    // An express return may skip the previous platform but still retrace the approach.
    const before = data.geometries[incoming.geometryRef], after = data.geometries[outgoing.geometryRef];
    const beforeOffsets = cumulative(before), afterOffsets = cumulative(after);
    const beforeLength = beforeOffsets.at(-1)!, afterLength = afterOffsets.at(-1)!;
    const probe = Math.min(80, beforeLength / 2, afterLength / 2);
    return probe >= 20 && [probe / 2, probe].every(offset => {
      const arrival = pointAt(before, beforeOffsets, incoming.reverse ? offset / beforeLength : 1 - offset / beforeLength);
      const departure = pointAt(after, afterOffsets, outgoing.reverse ? 1 - offset / afterLength : offset / afterLength);
      return planarDistance(arrival, departure) <= Math.min(15, offset / 3);
    });
  };
  const directions: Edge[][] = [];
  const splitDirections = (chain: Edge[]) => {
    const closed = follows(chain.at(-1)!, chain[0]);
    // CS1 can store both directions in one closed chain, with a reversal at each terminus.
    const pairs = chain.flatMap((after, index) => index > 0 || closed
      ? [{before: chain[index - 1] ?? chain.at(-1)!, after, index}] : []);
    const stationTurns = new Set(pairs.filter(({before, after}) => returnsToPreviousStation(before, after))
      .map(({index}) => index));
    // A shared approach can also occur at an intermediate stop on a branch.
    const turns = stationTurns.size >= (closed ? 2 : 1) ? [...stationTurns]
      : pairs.filter(({before, after, index}) => stationTurns.has(index) || retracesApproach(before, after))
        .map(({index}) => index);
    if (closed && turns.length) {
      turns.forEach((start, index) => {
        const end = turns[index + 1];
        directions.push(end === undefined ? [...chain.slice(start), ...chain.slice(0, turns[0])] : chain.slice(start, end));
      });
    } else {
      const boundaries = [0, ...turns, chain.length];
      boundaries.slice(1).forEach((end, index) => directions.push(chain.slice(boundaries[index], end)));
    }
  };
  for (const route of routes.values()) {
    route.sort((a, b) => a.fromStopIndex! - b.fromStopIndex!);
    let start = 0;
    for (let i = 1; i < route.length; i++) {
      if (follows(route[i - 1], route[i])) continue;
      splitDirections(route.slice(start, i));
      start = i;
    }
    splitDirections(route.slice(start));
  }
  return directions.sort((a, b) => b.length - a.length).map(edges => ({
    edges, elapsedSeconds: lineElapsedSeconds(edges), geometry: {type: 'LineString', coordinates: edges.flatMap(edge => {
      const points = data.geometries[edge.geometryRef];
      return edge.reverse ? [...points].reverse() : points;
    }).map(geo)},
  }));
}
