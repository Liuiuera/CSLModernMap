import type {ExpressionSpecification, Map as MapLibreMap} from 'maplibre-gl';
import {completedRouteColor, missingRouteTrafficColor, trafficColor} from '../traffic-paint';
import {arrowOutlineWidth} from './turn-arrows';
import type {DrivingProfile, Edge} from './types';

export type NavigationRoadStyle = {
  properties: (edge: Edge) => Record<string, unknown>;
  width: (casing: boolean, alternative?: boolean) => ExpressionSpecification;
  widthMeters: (edge: Edge) => number;
};

const currentRouteColor: ExpressionSpecification = ['case',
  ['boolean', ['feature-state', 'completed'], false], completedRouteColor,
  ['interpolate', ['linear'], ['get', 'trafficBlend'],
    0, trafficColor(['get', 'congestion'], missingRouteTrafficColor),
    1, trafficColor(['get', 'trafficNeighbor'], missingRouteTrafficColor)]];
// 混入浅底色而不是降低透明度，重叠的分段不会因此加深。
const alternativeRouteColor: ExpressionSpecification = ['interpolate', ['linear'], .55,
  0, '#E5E9EE', 1, currentRouteColor];

const ids = {
  casing: 'navigation-casing', road: 'navigation-road', access: 'navigation-access',
  building: 'navigation-building', outline: 'navigation-building-outline', transit: 'navigation-transit',
  walk: 'navigation-walk', schematic: 'navigation-schematic', stops: 'navigation-stops',
  turn: 'navigation-turn-fill', turnOutline: 'navigation-turn-outline',
};
export const ROUTE_STOP_LAYER = ids.stops;
export const routeLayerIds = Object.values(ids);
const activeLayers = [[ids.casing, true], [ids.road, false]] as const;
export const searchRoadLayers = [['search-road-casing', true], ['search-road-fill', false]] as const;
export const drivingSource = 'navigation-driving';
const profiles: DrivingProfile[] = ['car-balanced', 'car-fastest', 'car-shortest'];
const drivingLayers = profiles.map(profile => ({
  profile, casing: `navigation-casing-${profile}`, road: `navigation-road-${profile}`,
  turn: `navigation-turn-${profile}`, outline: `navigation-outline-${profile}`,
}));
const alternatives = [['navigation-alternative-casing', true], ['navigation-alternative-road', false]] as const;
const roadLayers = [...activeLayers, ...searchRoadLayers, ...drivingLayers.flatMap(({casing, road}) => [[casing, true], [road, false]] as const)];
// MapLibre 也会拾取透明图层，隐藏的主线不应扩大备选线的点击范围。
export function selectableLayers(profile: DrivingProfile): string[] {
  const {casing, road} = drivingLayers.find(layer => layer.profile === profile)!;
  return [casing, road, ...alternatives.map(([id]) => id)];
}
const round = {'line-cap': 'round', 'line-join': 'round'} as const;
export function routeRoadLine(style: NavigationRoadStyle, casing: boolean,
  color: string | ExpressionSpecification = missingRouteTrafficColor) {
  return {type: 'line' as const, layout: round, paint: {
    'line-color': casing ? '#195ba5' : color, 'line-width': style.width(casing),
  }};
}
const roads = ['GROUND', 'ELEVATED', 'TUNNEL'];
const mode = (name: string): ExpressionSpecification => ['==', ['get', 'mode'], name];

// 图层筛选固定，切换只改常量透明度，不触发重新切片。主线覆盖下方更窄的备选线。
export function addDrivingLayers(map: MapLibreMap, style: NavigationRoadStyle, data: GeoJSON.FeatureCollection): void {
  const source = drivingSource;
  map.addSource(source, {type: 'geojson', data, tolerance: 0});
  const line = {'line-opacity': 0, 'line-opacity-transition': {duration: 0}};
  // 随瓦片缩放级别选取预制线，缩放和切换候选都不重写数据源。
  const roadFilter: ExpressionSpecification = ['case', ['<', ['zoom'], 15], mode('OVERVIEW'),
    ['in', ['get', 'mode'], ['literal', roads]]];
  for (const [id, casing] of alternatives)
    map.addLayer({id, type: 'line', source, filter: roadFilter, layout: round,
      paint: {...line, 'line-color': casing ? '#869AAE' : alternativeRouteColor, 'line-width': style.width(casing, true)}});
  for (const {profile, casing, road, turn, outline} of drivingLayers) {
    const match: ExpressionSpecification = ['==', ['get', 'routeProfile'], profile];
    const filter: ExpressionSpecification = ['all', match, roadFilter];
    for (const [id, outer] of [[casing, true], [road, false]] as const) {
      const stroke = routeRoadLine(style, outer, currentRouteColor);
      map.addLayer({id, source, filter, ...stroke, paint: {...stroke.paint, ...line}});
    }
    const arrow: ExpressionSpecification = ['all', match, mode('TURN_ARROW'), ['>=', ['zoom'], ['get', 'minZoom']]];
    map.addLayer({id: turn, type: 'fill', source, filter: arrow,
      paint: {'fill-color': '#ffffff', 'fill-opacity': 0, 'fill-opacity-transition': {duration: 0}}});
    map.addLayer({id: outline, type: 'line', source, filter: arrow, layout: {'line-join': 'round'},
      paint: {...line, 'line-color': '#195ba5', 'line-width': arrowOutlineWidth}});
  }
}

export function showDrivingRoute(map: MapLibreMap, selected: DrivingProfile | null): void {
  for (const [id] of alternatives) map.setPaintProperty(id, 'line-opacity', selected ? 1 : 0);
  for (const {profile, casing, road, turn, outline} of drivingLayers) {
    const opacity = profile === selected ? 1 : 0;
    for (const id of [casing, road, outline]) map.setPaintProperty(id, 'line-opacity', opacity);
    map.setPaintProperty(turn, 'fill-opacity', opacity);
  }
}

export function removeDrivingLayers(map: MapLibreMap): void {
  for (const [id] of alternatives) map.removeLayer(id);
  for (const {casing, road, turn, outline} of drivingLayers)
    for (const id of [casing, road, turn, outline]) map.removeLayer(id);
  map.removeSource(drivingSource);
}

export function refreshRoadWidths(map: MapLibreMap, style: NavigationRoadStyle): void {
  for (const layers of [roadLayers, alternatives])
    for (const [id, casing] of layers)
      if (map.getLayer(id)) map.setPaintProperty(id, 'line-width', style.width(casing, layers === alternatives));
}

export function addRouteLayers(map: MapLibreMap, style: NavigationRoadStyle): void {
  for (const [id, casing] of activeLayers)
    map.addLayer({id, type: 'line', source: 'navigation', layout: round,
      filter: ['in', ['get', 'mode'], ['literal', casing ? [...roads, 'RIDE'] : roads]],
      paint: casing ? {'line-color': ['case', mode('RIDE'), '#ffffff', '#195ba5'], 'line-width': style.width(true)}
        : {'line-color': currentRouteColor, 'line-color-transition': {duration: 0}, 'line-width': style.width(false)}});
  map.addLayer({id: ids.access, type: 'line', source: 'navigation', filter: mode('ACCESS'), paint: {'line-color': '#64748b', 'line-width': 2, 'line-dasharray': [2, 2]}});
  map.addLayer({id: ids.building, type: 'fill', source: 'navigation', filter: mode('BUILDING'), paint: {'fill-color': ['get', 'color'], 'fill-opacity': .25}});
  map.addLayer({id: ids.outline, type: 'line', source: 'navigation', filter: mode('BUILDING'), paint: {'line-color': ['get', 'color'], 'line-width': 3}});
  map.addLayer({id: ids.transit, type: 'line', source: 'navigation', filter: ['all', mode('RIDE'), ['!=', ['get', 'schematic'], true]], layout: round, paint: {'line-color': ['get', 'color'], 'line-width': 6}});
  map.addLayer({id: ids.walk, type: 'line', source: 'navigation', filter: mode('WALK'), paint: {'line-color': '#64748b', 'line-width': 4, 'line-dasharray': [1, 1]}});
  map.addLayer({id: ids.schematic, type: 'line', source: 'navigation', filter: ['all', mode('RIDE'), ['==', ['get', 'schematic'], true]], paint: {'line-color': ['get', 'color'], 'line-width': 6, 'line-dasharray': [2, 1]}});
  map.addLayer({id: ids.stops, type: 'circle', source: 'navigation', filter: mode('STOP'), paint: {'circle-color': '#ffffff', 'circle-radius': 5, 'circle-stroke-color': ['get', 'color'], 'circle-stroke-width': 2}});
  const arrowFilter: ExpressionSpecification = ['all', mode('TURN_ARROW'), ['>=', ['zoom'], ['get', 'minZoom']]];
  const arrowOpacity: ExpressionSpecification = ['case', ['boolean', ['feature-state', 'completed'], false], 0, 1];
  map.addLayer({id: ids.turn, type: 'fill', source: 'navigation', filter: arrowFilter,
    paint: {'fill-color': '#ffffff', 'fill-opacity': arrowOpacity, 'fill-opacity-transition': {duration: 0}}});
  map.addLayer({id: ids.turnOutline, type: 'line', source: 'navigation', filter: arrowFilter,
    layout: {'line-join': 'round'}, paint: {'line-color': '#195ba5', 'line-width': arrowOutlineWidth,
      'line-opacity': arrowOpacity, 'line-opacity-transition': {duration: 0}}});
}

export function markProgress(map: MapLibreMap, features: GeoJSON.Feature[], key: 'passedAt' | 'routeEnd',
                             count: number, target: number): number {
  const mark = (index: number, completed: boolean) =>
    map.setFeatureState({source: 'navigation', id: features[index].id!}, {completed});
  while (count && features[count - 1].properties![key] > target) mark(--count, false);
  while (count < features.length && features[count].properties![key] <= target) mark(count++, true);
  return count;
}
