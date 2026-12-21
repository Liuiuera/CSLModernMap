import {cumulative, geo, edgesById, traversalPoints} from './geometry';
import {overviewStrokes, routeStrokeFeatures, type RoadProperties, type RouteStroke} from './route-stroke';
import {turnArrowFeatures} from './turn-arrows';
import type {DrivingCandidate, DrivingProfile, Edge, NavigationPackage, RouteResult} from './types';

type RoutePaint = {properties: RoadProperties; width: number};
export type RoutePaints = Map<string, RoutePaint>;

function routeParts(data: Pick<NavigationPackage, 'edges' | 'geometries'>, route: RouteResult,
                    properties: (edge: Edge) => RoadProperties): RouteStroke[] {
  const byId = edgesById(data.edges);
  return route.traversals.map(traversal => {
    const edge = byId.get(traversal.edgeId)!;
    const points = traversalPoints(data, edge, traversal);
    return {properties: {...properties(edge), routeProfile: route.costProfile,
      mode: edge.mode, color: edge.color, schematic: edge.schematic ?? false, congestion: edge.congestion ?? -1},
      edge, points, lengths: cumulative(points)};
  });
}

export function transitGeometry(network: NavigationPackage, route: RouteResult,
                                properties: (edge: Edge) => RoadProperties): GeoJSON.Feature[] {
  const data = network.transit!;
  const parts = routeParts(data, route, properties);
  const features: GeoJSON.Feature[] = [];
  for (const {edge} of parts) {
    if (edge.mode === 'RIDE') for (const [node, name] of [[edge.fromNode, edge.fromStop], [edge.toNode, edge.toStop]] as const)
      features.push({type: 'Feature', properties: {mode: 'STOP', color: edge.color, sourceKind: 'stop', sourceId: node.slice(5), name},
        geometry: {type: 'Point', coordinates: geo(data.nodes[node])}});
  }
  return features.concat(routeStrokeFeatures(parts));
}

export type DrivingGeometry = {
  profile: DrivingProfile; parts: RouteStroke[]; strokes: GeoJSON.Feature[]; arrows: GeoJSON.Feature[];
  overview: GeoJSON.Feature<GeoJSON.LineString>[];
};

export function prepareDrivingRoutes(network: NavigationPackage, candidates: DrivingCandidate[], paints: RoutePaints): DrivingGeometry[] {
  return candidates.map(({route}) => {
    const profile = route.costProfile;
    const parts = routeParts(network, route, edge => paints.get(edge.id)!.properties);
    const lengths = cumulative(route.geometry);
    const arrows = turnArrowFeatures(network, route, lengths, parts, edge => paints.get(edge.id)!.width);
    // 只有模拟导航需要每两米更新一次进度。选线时保留路况和路宽过渡即可。
    const strokes = routeStrokeFeatures(parts);
    return {profile, parts, strokes, overview: overviewStrokes(route, lengths, strokes), arrows};
  });
}
