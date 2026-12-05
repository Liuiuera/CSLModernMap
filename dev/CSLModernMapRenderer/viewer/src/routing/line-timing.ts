// AFObject/CSLModernMap bc7a7eb7b: running and intermediate dwell times for line inspection.
import type {Edge, TransitTimeModel, Vehicle} from './types';

// Line-inspector defaults for snapshots without timing parameters.
export const legacyTiming: TransitTimeModel = {
  id: 'cs1-transit-time-v1', walkSecondsPerMeter: .96, stationTransferSeconds: 60,
  minimumTransferMeters: 100, lessWalkingFactor: 1.5, extraTransferSeconds: 300,
  vehicles: {TRAIN: [120,.8,.8,45,90,1.1], METRO: [80,1,1,30,60,1.1],
    MONORAIL: [50,1,1,30,60,1.1], BUS: [40,.8,1,20,60,1.5]},
};

export function validTimeModel(model?: TransitTimeModel): boolean {
  const positive = (n: number) => Number.isFinite(n) && n > 0;
  return model?.id === 'cs1-transit-time-v1' && positive(model.walkSecondsPerMeter)
    && positive(model.stationTransferSeconds) && positive(model.minimumTransferMeters)
    && positive(model.extraTransferSeconds) && Number.isFinite(model.lessWalkingFactor) && model.lessWalkingFactor >= 1
    && !!model.vehicles && typeof model.vehicles === 'object' && !Array.isArray(model.vehicles)
    && Object.values(model.vehicles).every(v => Array.isArray(v) && v.length === 6 && v.every(positive));
}
export function waitSeconds(kind: string, {vehicles: specs} = legacyTiming): number | null {
  return Object.hasOwn(specs, kind) ? specs[kind][4] : null;
}

export function runningSeconds(edge: Edge, [kmh, acceleration, braking, , , factor]: Vehicle): number {
  const speed = kmh / 3.6, distance = edge.lengthM;
  const rampDistance = speed * speed / (2 * acceleration) + speed * speed / (2 * braking);
  return factor * (distance >= rampDistance
    ? speed / acceleration + speed / braking + (distance - rampDistance) / speed
    : Math.sqrt(2 * distance * (acceleration + braking) / (acceleration * braking)));
}

export function lineElapsedSeconds(edges: Edge[], {vehicles: specs} = legacyTiming): number[] | null {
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
