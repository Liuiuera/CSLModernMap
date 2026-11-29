// AFObject/CSLModernMap bc7a7eb7b: running and intermediate dwell times for line inspection.
import type {Edge} from './types';

type Vehicle = readonly [speedKmh: number, acceleration: number, braking: number, dwellSeconds: number, waitSeconds: number];
const specs: Record<string, Vehicle> = {
  TRAIN: [120, .8, .8, 45, 90], METRO: [80, 1, 1, 30, 60],
  MONORAIL: [50, 1, 1, 30, 60], BUS: [40, .8, 1, 20, 60],
};
export function waitSeconds(kind: string): number | null {
  return Object.hasOwn(specs, kind) ? specs[kind][4] : null;
}

function runningSeconds(edge: Edge, [kmh, acceleration, braking]: Vehicle): number {
  const speed = kmh / 3.6, distance = edge.lengthM;
  const factor = edge.transitKind === 'BUS' ? 1.5 : 1.1;
  const rampDistance = speed * speed / (2 * acceleration) + speed * speed / (2 * braking);
  return factor * (distance >= rampDistance
    ? speed / acceleration + speed / braking + (distance - rampDistance) / speed
    : Math.sqrt(2 * distance * (acceleration + braking) / (acceleration * braking)));
}

export function lineElapsedSeconds(edges: Edge[]): number[] | null {
  const elapsed = [0];
  let durationSeconds = 0, dwell = 0;
  for (const edge of edges) {
    const kind = edge.transitKind ?? '';
    if (!Object.hasOwn(specs, kind)) return null;
    const vehicle = specs[kind];
    durationSeconds += runningSeconds(edge, vehicle) + dwell;
    elapsed.push(durationSeconds);
    dwell = vehicle[3];
  }
  return elapsed;
}
