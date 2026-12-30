import type {ExpressionSpecification} from 'maplibre-gl';

const stops: [number, string][] = [[0, '#28B878'], [.3, '#F4AE35'], [.6, '#E5483B'], [.85, '#A72728']];
// 方案 A（柔墨嵌线）低饱和莫兰迪色板：浅色与深色分别校准对比度。
export const mutedLightTrafficRamp: [number, string][] = [
  [0, '#6BA889'], [.3, '#D8B05B'], [.6, '#CE755E'], [.85, '#A8484B'], [1, '#7D2E37'],
];
export const mutedDarkTrafficRamp: [number, string][] = [
  [0, '#4C9978'], [.3, '#C8A04F'], [.6, '#C86A54'], [.85, '#B2464D'], [1, '#8F2D3A'],
];
const legacyPresetRamps = new Set([
  '#2AA96D,#F2C14E,#EF733C,#C1322B,#921519',
  '#61A96A,#E6B54D,#D85B4A,#D85B4A,#D85B4A',
  '#49C58A,#F0C252,#F5685F,#F5685F,#F5685F',
]);
const missing = '#D9DDDA';
export const missingRouteTrafficColor = '#0078D4';
export const completedRouteColor = '#92989F';

export function resolveTrafficRamp(ramp?: [number, string][], dark = false): [number, string][] {
  if (!ramp?.length) return dark ? mutedDarkTrafficRamp : mutedLightTrafficRamp;
  const signature = ramp.map(([, color]) => String(color).toUpperCase()).join(',');
  return legacyPresetRamps.has(signature) ? (dark ? mutedDarkTrafficRamp : mutedLightTrafficRamp) : ramp;
}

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
