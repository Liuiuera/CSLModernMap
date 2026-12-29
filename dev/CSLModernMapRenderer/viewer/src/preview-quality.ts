import type {Map as MapLibreMap, GeoJSONSourceSpecification, LayerSpecification} from 'maplibre-gl';

export type PreviewQuality = {
  pixelScale: number;
  lineDetail: 'standard' | 'fine';
  polygonDetail: 'standard' | 'fine';
  textPercent: number;
  linePercent: number;
  iconPercent: number;
};

export const previewQualityPresets = ['smooth', 'standard', 'fine'] as const;
export type PreviewQualityPreset = typeof previewQualityPresets[number];

export const DEFAULT_PREVIEW_QUALITY: PreviewQuality = {
  pixelScale: 1, lineDetail: 'standard', polygonDetail: 'standard', textPercent: 100, linePercent: 100, iconPercent: 100,
};

export function htmlPreviewQuality(preset: string): PreviewQuality {
  switch (preset) {
    case 'smooth': return {...DEFAULT_PREVIEW_QUALITY, pixelScale: .75};
    case 'fine': return {...DEFAULT_PREVIEW_QUALITY, pixelScale: 1.25, lineDetail: 'fine', polygonDetail: 'fine'};
    default: return {...DEFAULT_PREVIEW_QUALITY};
  }
}

export function previewQualityForPreset(preset: PreviewQualityPreset, previous = DEFAULT_PREVIEW_QUALITY): PreviewQuality {
  const next = htmlPreviewQuality(preset);
  return {...previous, pixelScale: next.pixelScale, lineDetail: next.lineDetail, polygonDetail: next.polygonDetail};
}

export function previewQualityPreset(quality: PreviewQuality): PreviewQualityPreset | 'custom' {
  for (const preset of previewQualityPresets) {
    const candidate = previewQualityForPreset(preset, quality);
    if (candidate.pixelScale === quality.pixelScale && candidate.lineDetail === quality.lineDetail &&
        candidate.polygonDetail === quality.polygonDetail) return preset;
  }
  return 'custom';
}

export function readPreviewQuality(value: unknown, previous = DEFAULT_PREVIEW_QUALITY,
  recovered?: (fields: string[]) => void): PreviewQuality {
  const result = {...previous};
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    recovered?.(Object.keys(result));
    return result;
  }
  const fields: string[] = [];
  for (const key of Object.keys(result) as (keyof PreviewQuality)[]) {
    const candidate = (value as Record<string, unknown>)[key];
    if (candidate === undefined) continue;
    const valid = key === 'pixelScale' ? [.75, 1, 1.25].includes(candidate as number)
      : key === 'lineDetail' || key === 'polygonDetail' ? ['standard', 'fine'].includes(candidate as string)
      : typeof candidate === 'number' && Number.isInteger(candidate) && candidate >= 50 && candidate <= 200;
    if (valid) Object.assign(result, {[key]: candidate});
    else fields.push(key);
  }
  if (fields.length) recovered?.(fields);
  return result;
}

export function previewTolerance(key: string, quality: PreviewQuality): number {
  if (['roads', 'labels', 'railway'].includes(key)) return quality.lineDetail === 'fine' ? .375 : 1;
  if (['buildings', 'zones'].includes(key)) return quality.polygonDetail === 'fine' ? .125 : .375;
  return 0;
}

// Recreate only the affected sources and their layers through public APIs.
// The original GeoJSON, camera, layer order, and visibility remain authoritative.
export function applyPreviewQuality(map: MapLibreMap, previous: PreviewQuality, next: PreviewQuality): void {
  const sources = ['roads', 'labels', 'railway', 'buildings', 'zones']
    .filter(id => previewTolerance(id, previous) !== previewTolerance(id, next) && map.getSource(id));
  if (sources.length) {
    const style = map.getStyle();
    const layers = style.layers.filter(layer => 'source' in layer && sources.includes(String(layer.source)));
    for (const layer of layers) map.removeLayer(layer.id);
    for (const id of sources) {
      const source = style.sources[id] as GeoJSONSourceSpecification;
      map.removeSource(id);
      map.addSource(id, {...source, tolerance: previewTolerance(id, next)});
    }
    for (const layer of layers) {
      const index = style.layers.findIndex(item => item.id === layer.id);
      const before = style.layers.slice(index + 1).find(item => map.getLayer(item.id));
      map.addLayer(layer as LayerSpecification, before?.id);
    }
  }
  map.setPixelRatio(window.devicePixelRatio * next.pixelScale);
}
