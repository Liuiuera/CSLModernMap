import type {ExpressionSpecification, GeoJSONSource, GeoJSONFeatureDiff} from 'maplibre-gl';

type PointFeature = GeoJSON.Feature<GeoJSON.Point, Record<string, any>>;

type PoiFeature = GeoJSON.Feature<GeoJSON.Geometry, Record<string, any>>;
// A new scene creates new sources. Keep the previous snapshot with its source.
const poiSnapshots = new WeakMap<GeoJSONSource, Map<string, PoiFeature>>();

export function syncPoiSource(source: GeoJSONSource | undefined, features: PoiFeature[]) {
  if (!source) return;
  const previous = poiSnapshots.get(source);
  if (!previous && !features.length) return;
  const next = new Map<string, PoiFeature>();
  for (const feature of features) next.set(feature.properties.featureId, feature);
  poiSnapshots.set(source, next);
  if (!previous) {
    source.setData({type: 'FeatureCollection', features});
    return;
  }
  const add: PoiFeature[] = [], remove: string[] = [], update: GeoJSONFeatureDiff[] = [];
  for (const id of previous.keys()) if (!next.has(id)) remove.push(id);
  for (const [id, feature] of next) {
    const old = previous.get(id);
    if (!old) add.push(feature);
    else if (old !== feature && JSON.stringify(old) !== JSON.stringify(feature)) {
      update.push({id, newGeometry: feature.geometry, removeAllProperties: true,
        addOrUpdateProperties: Object.entries(feature.properties).map(([key, value]) => ({key, value}))});
    }
  }
  if (add.length || remove.length || update.length) source.updateData({add, remove, update});
}

export function featureIds(value: unknown): string[] {
  // MapLibre can return GeoJSON array properties as JSON strings in rendered hits.
  if (typeof value === 'string' && value.startsWith('[')) {
    try { value = JSON.parse(value); } catch (error) {
      if (!(error instanceof SyntaxError)) throw error;
      return [];
    }
  }
  return Array.isArray(value) ? value.filter(id => typeof id === 'number' || typeof id === 'string').map(String) : [];
}

export function stationStopIds(properties: Record<string, unknown>): string[] {
  const members = featureIds(properties.memberStopIds);
  return members.length ? members : properties.sourceKind === 'stop' && properties.sourceId != null
    ? [String(properties.sourceId)] : [];
}

export function ridePoiFilter(stopIds: ReadonlySet<string>, lineIds: ReadonlySet<number>,
  buildingIds: ReadonlySet<string>): ExpressionSpecification {
  const members: ExpressionSpecification = ['coalesce', ['get', 'memberStopIds'], ['literal', []]];
  const stops: ExpressionSpecification = ['any',
    ['in', ['to-string', ['get', 'sourceId']], ['literal', [...stopIds]]],
    ...[...stopIds].map<ExpressionSpecification>(id => ['in', id, members])];
  const lines: ExpressionSpecification = ['any', ['!=', ['get', 'lineRelated'], true],
    ...[...lineIds].map<ExpressionSpecification>(id => ['in', id, ['get', 'servingLineIds']])];
  return ['case', ['==', ['get', 'sourceKind'], 'stop'], stops,
    ['==', ['get', 'stationBuilding'], true], ['in', ['to-string', ['get', 'sourceId']], ['literal', [...buildingIds]]], lines];
}

export function ridePoiVisible(properties: Record<string, any>, stopIds: ReadonlySet<string>, lineIds: ReadonlySet<number>,
  buildingIds: ReadonlySet<string>): boolean {
  if (properties.sourceKind === 'stop') return stationStopIds(properties).some(id => stopIds.has(id));
  if (properties.stationBuilding === true) return buildingIds.has(String(properties.sourceId));
  return properties.lineRelated !== true || (properties.servingLineIds ?? []).some((id: number) => lineIds.has(id));
}

export function stationAnchors(features: PointFeature[], stations: PointFeature[], visible: boolean): PointFeature[] {
  if (!visible || !features.length || !stations.length) return features;
  const byStop = new Map<number, PointFeature>();
  for (const station of stations)
    for (const id of station.properties.memberStopIds ?? []) byStop.set(Number(id), station);
  return features.map(feature => {
    const station = feature.properties.sourceKind === 'stop'
      ? byStop.get(Number(feature.properties.sourceId)) : undefined;
    if (!station) return feature;
    return {...feature, properties: {...feature.properties, name: station.properties.name, stationAnchor: true},
      geometry: station.geometry};
  });
}

export function stationFacilityOffset(iconSize: number, stationSize: number): [number, number] {
  if (iconSize <= 0) return [0, 0];
  const stationRadius = Math.max(3, stationSize / 2) + 1.5, iconRadius = iconSize / 2;
  const distance = stationRadius + iconRadius + 3;
  return [distance, -distance];
}

export function stationIconOffset(iconSize: number, stationSize: number): ExpressionSpecification {
  const offset = stationFacilityOffset(iconSize, stationSize);
  // icon-offset 会乘 icon-size；这里将屏幕像素换回 24px 图集的单位。
  return ['case', ['==', ['get', 'stationAnchor'], true],
    ['literal', iconSize > 0 ? offset.map(value => value * 24 / iconSize) : offset], ['literal', [0, 0]]];
}
