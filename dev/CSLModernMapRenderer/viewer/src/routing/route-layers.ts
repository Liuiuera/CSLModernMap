import type {ExpressionSpecification, Map as MapLibreMap} from 'maplibre-gl';
import {completedRouteColor, missingRouteTrafficColor, trafficColor} from '../traffic-paint';
import {cumulative, geo, edgesById, traversalPoints} from './geometry';
import {routeStrokeFeatures, type RouteStroke} from './route-stroke';
import {arrowOutlineWidth, turnArrowFeatures} from './turn-arrows';
import type {DrivingCandidate, Edge, NavigationPackage, RouteResult} from './types';

export type NavigationRoadStyle = {
  properties: (edge: Edge) => Record<string, unknown>;
  width: (casing: boolean) => ExpressionSpecification;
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
  alternativeCasing: 'navigation-alternative-casing', alternativeRoad: 'navigation-alternative-road',
};
export const ROUTE_STOP_LAYER = ids.stops;
export const routeLayerIds = Object.values(ids);
const activeLayers = [[ids.casing, true], [ids.road, false]] as const;
export const alternativeLayers = [[ids.alternativeCasing, true], [ids.alternativeRoad, false]] as const;
export const roadLayers = [...activeLayers, ...alternativeLayers];
export const selectableLayers = roadLayers.map(([id]) => id);

export function routeGeometry(network: NavigationPackage, selected: RouteResult, candidates: DrivingCandidate[],
                              style: NavigationRoadStyle) {
  const transit = selected.costProfile === 'transit';
  const features: GeoJSON.Feature[] = [];
  let selectedStrokes: GeoJSON.Feature[] = [], arrows: GeoJSON.Feature[] = [];
  const data = transit ? network.transit! : network;
  const byId = edgesById(data.edges);
  const alternatives = transit ? [] : candidates.map(({route}) => route).filter(route => route !== selected);
  for (const route of [...alternatives, selected]) {
    const alternative = route !== selected;
    const driving = !alternative && !transit;
    const strokes: RouteStroke[] = [];
    for (const traversal of route.traversals) {
      const edge = byId.get(traversal.edgeId)!;
      const points = traversalPoints(data, edge, traversal);
      strokes.push({properties: {...style.properties(edge), alternative, routeProfile: route.costProfile,
        mode: edge.mode, color: edge.color, schematic: edge.schematic ?? false, congestion: edge.congestion ?? -1},
        edge, points, lengths: cumulative(points)});
      if (edge.mode === 'RIDE') for (const [node, name] of [[edge.fromNode, edge.fromStop], [edge.toNode, edge.toStop]] as const)
        features.push({type: 'Feature', properties: {mode: 'STOP', color: edge.color, sourceKind: 'stop', sourceId: node.slice(5), name},
          geometry: {type: 'Point', coordinates: geo(data.nodes[node])}});
    }
    const roadFeatures = routeStrokeFeatures(strokes, driving ? 2 : Infinity)
      .map((feature, id) => ({...feature, id: alternative ? `${route.costProfile}:${id}` : id}));
    features.push(...roadFeatures);
    if (driving) {
      selectedStrokes = roadFeatures;
      arrows = turnArrowFeatures(network, selected, strokes, style.widthMeters);
    }
  }
  features.push(...arrows);
  return {features, strokes: selectedStrokes, arrows};
}

export const searchRoadLayers = [['search-road-casing', true], ['search-road-fill', false]] as const;
const round = {'line-cap': 'round', 'line-join': 'round'} as const;

export function routeRoadLine(style: NavigationRoadStyle, casing: boolean,
                              color: ExpressionSpecification | string = casing ? '#195ba5' : missingRouteTrafficColor) {
  return {type: 'line' as const, layout: round, paint: {
    'line-color': color, 'line-width': style.width(casing), 'line-color-transition': {duration: 0},
  }};
}

export function addRouteLayers(map: MapLibreMap, style: NavigationRoadStyle): void {
  const mode = (name: string): ExpressionSpecification => ['==', ['get', 'mode'], name];
  const roads = ['GROUND', 'ELEVATED', 'TUNNEL'];
  for (const [id, casing] of alternativeLayers)
    map.addLayer({id, type: 'line', source: 'navigation', filter: ['==', ['get', 'alternative'], true],
      layout: round, paint: {'line-color': casing ? '#869AAE' : alternativeRouteColor, 'line-opacity': 1,
        'line-color-transition': {duration: 0}, 'line-width': style.width(casing)}});
  for (const [id, casing] of activeLayers) {
    const color: ExpressionSpecification = casing ? ['case', mode('RIDE'), '#ffffff', '#195ba5'] : currentRouteColor;
    map.addLayer({id, source: 'navigation', ...routeRoadLine(style, casing, color),
      filter: ['all', ['!=', ['get', 'alternative'], true],
        ['in', ['get', 'mode'], ['literal', casing ? [...roads, 'RIDE'] : roads]]]});
  }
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
