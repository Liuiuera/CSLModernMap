import type {Map as MapLibreMap, MapGeoJSONFeature, PointLike} from 'maplibre-gl';

export function queryRenderedFeatures(map: MapLibreMap, layerIds: string[],
  geometry?: PointLike | [PointLike, PointLike]): MapGeoJSONFeature[] | null {
  const layers = layerIds.filter(id => map.getLayer(id));
  if (!layers.length) return [];
  try {
    return map.queryRenderedFeatures(geometry, {layers});
  } catch (error) {
    // 符号放置结果持有独立的要素索引，瓦片加载完成后仍可能读到失配的图层字典。
    if (error instanceof Error
      && /^Out of bounds\. Index requested n=\d+ can't be >= this\._numberToString\.length \d+$/.test(error.message)
      && error.stack?.includes('lookupSymbolFeatures')) return null;
    throw error;
  }
}
