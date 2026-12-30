import type {ExpressionSpecification} from 'maplibre-gl';

export const BUILDING_FILL_ZOOM = [12.5, 12.75] as const;
export const BUILDING_OUTLINE_ZOOM = [14, 14.25] as const;

export function fadeByZoom([start, full]: readonly [number, number],
                           hidden: number | string, shown: number | string | ExpressionSpecification): ExpressionSpecification {
  return ['interpolate', ['linear'], ['zoom'], start, hidden, full, shown];
}
