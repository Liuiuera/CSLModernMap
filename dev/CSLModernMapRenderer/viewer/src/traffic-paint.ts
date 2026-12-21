import type {ExpressionSpecification} from 'maplibre-gl';

const stops: [number, string][] = [[0, '#28B878'], [.3, '#F4AE35'], [.6, '#E5483B'], [.85, '#A72728']];
const missing = '#D9DDDA';
export const missingRouteTrafficColor = '#0078D4';
export const completedRouteColor = '#92989F';

export function trafficRamp(value: ExpressionSpecification, ramp?: [number, string][]): string | ExpressionSpecification {
  if (!ramp) return ['step', value, stops[0][1], ...stops.slice(1).flat()] as ExpressionSpecification;
  return ramp.length === 1 ? ramp[0][1]
    : ['interpolate', ['linear'], value, ...ramp.flat()] as ExpressionSpecification;
}

export function trafficColor(value: ExpressionSpecification, missingColor = missing,
                             ramp?: [number, string][]): ExpressionSpecification {
  return ['case', ['>=', value, 0], trafficRamp(value, ramp), missingColor];
}

export function trafficGrade(value: number): number {
  for (let i = stops.length - 1; i >= 0; i--) if (value >= stops[i][0]) return i;
  return -1;
}

export function mixedTrafficColor(value: number, neighbor: number, blend: number, missingColor = missing): string {
  const rgb = (congestion: number) => {
    const hex = stops[trafficGrade(congestion)]?.[1] ?? missingColor;
    return [1, 3, 5].map(start => parseInt(hex.slice(start, start+2), 16));
  };
  const a = rgb(value), b = rgb(neighbor);
  return `rgb(${a.map((channel, i) => Math.round(channel+(b[i]-channel)*blend)).join(',')})`;
}
