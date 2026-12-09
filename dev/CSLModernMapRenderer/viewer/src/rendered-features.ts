import type {Map as MapLibreMap, MapGeoJSONFeature, PointLike} from 'maplibre-gl';

export function queryRenderedFeatures(map: MapLibreMap, layerIds: string[],
  geometry?: PointLike | [PointLike, PointLike]): MapGeoJSONFeature[] {
  const layers = layerIds.filter(id => map.getLayer(id));
  return layers.length ? map.queryRenderedFeatures(geometry, {layers}) : [];
}
