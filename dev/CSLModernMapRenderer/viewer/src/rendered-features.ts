import type {Map as MapLibreMap, MapGeoJSONFeature, PointLike} from 'maplibre-gl';

let reportFailure: (error: unknown) => void = error => console.warn('Feature query skipped', error);

export function setFeatureQueryErrorHandler(handler: (error: unknown) => void): void {
  reportFailure = handler;
}

export function queryRenderedFeaturesOnce(map: MapLibreMap, layerIds: string[],
  geometry?: PointLike | [PointLike, PointLike]): MapGeoJSONFeature[] {
  const layers = layerIds.filter(id => map.getLayer(id));
  return layers.length ? map.queryRenderedFeatures(geometry, {layers}) : [];
}

/** Picking remains synchronous; an unavailable query is distinct from no hits. */
export function queryRenderedFeatures(map: MapLibreMap, layerIds: string[],
  geometry?: PointLike | [PointLike, PointLike]): MapGeoJSONFeature[] | null {
  for (let attempt = 0; attempt < 2; attempt++) {
    try { return queryRenderedFeaturesOnce(map, layerIds, geometry); }
    catch (error) { if (attempt === 1) reportFailure(error); }
  }
  return null;
}
