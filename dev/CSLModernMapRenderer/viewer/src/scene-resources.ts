import {i18n} from './i18n';
import type {PreviewPerformance} from './performance';
import type {RoadTheme} from './road-paint';
import type {SurfaceDistanceSpec} from './surface-distance-layer';

export type FullTheme = Record<string, any> & { road: RoadTheme };
export type SceneManifest = { trees3d?: {url: string}; preview3d?: {url: string}; performanceDiagnostics?: boolean; schemaVersion: number; sceneId: string; revision: number;
  distanceDetail?: boolean; htmlQuality?: string; completion?: 'base' | 'complete';
  roadOrder?: {flatGroups?: unknown[]};
  world: { bounds?: [number, number, number, number]; geoBounds: [[number, number], [number, number]] }; sources: Record<string, string>;
  sourceRevisions: Record<string, number>; poiAtlas?: { appearance?: 'light' | 'dark'; image: string; index: string };
  navigation?: {schemaVersion: number; url: string};
  navigationIncomplete?: boolean;
  initialRegion?: [number, number, number, number];
  exportRegion?: [number, number, number, number];
  rotation?: number;
  view?: { mode: string; options: Record<string, any> };
  terrainCorners?: [number, number][] | null;
  satelliteCorners?: [number, number][] | null;
  satelliteAvailable?: boolean;
  satelliteSize?: number[];
  areaSurfaces?: boolean;
  surfaceFields?: {
    builtArea?: SurfaceDistanceSpec & { url: string; color?: string; bufferMeters?: number; edgeMeters?: number };
    forest?: SurfaceDistanceSpec & { url: string; edgeMeters: number; coverage: string };
  };
  layers: Record<string, boolean>; renderStack?: string[]; theme: FullTheme };
// 单文件导出：整份场景内联数据的结构（与 web_export_v2.py 的 payload 对应）
type EmbeddedScene = {
  manifest: SceneManifest;
  embedded: {
    sources: Record<string, any>;          // 文件名(无查询串) -> FeatureCollection
    images: Record<string, string>;        // 文件名 -> data URI
    poiAtlasIndex: Record<string, any>;    // 文件名 -> 解析后的 atlas 索引
  };
};
export type EmbeddedPayload = EmbeddedScene & { pairedTheme?: EmbeddedScene & {dark: boolean} };

export type ResourceProvider = {
  base: string;
  json(url: URL, trace?: PreviewPerformance, signal?: AbortSignal): Promise<any>;
  image(url: string, trace?: PreviewPerformance, signal?: AbortSignal): Promise<ImageBitmap>;
  imageUrlFor(url: string): string;
};

export function httpProvider(base: string): ResourceProvider {
  const resolve = (url: string) => new URL(url, base).href;
  return {
    base, imageUrlFor: resolve,
    async json(url, trace, signal) {
      const response = await fetch(url, {signal});
      if (!response.ok) throw new Error(`${url.pathname}: HTTP ${response.status}`);
      if (!trace?.enabled) return response.json();
      const key = url.pathname.split('/').pop()!;
      const text = await trace.async(`resource.${key}.body`, () => response.text());
      return trace.sync(`resource.${key}.parse`, () => JSON.parse(text));
    },
    async image(url, trace, signal) {
      const response = await fetch(resolve(url), {signal});
      if (!response.ok) throw new Error(`image HTTP ${response.status}`);
      if (!trace?.enabled) return createImageBitmap(await response.blob());
      const key = url.split('?')[0];
      const blob = await trace.async(`resource.${key}.body`, () => response.blob());
      return trace.async(`resource.${key}.decode`, () => createImageBitmap(blob));
    },
  };
}

async function unpackSource(encoded: string) {
  if (typeof DecompressionStream !== 'function')
    throw new Error(i18n.t('main_gzipRequired'));
  const binary = atob(encoded);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < bytes.length; i++) bytes[i] = binary.charCodeAt(i);
  const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'));
  return new Response(stream).json();
}

async function readEmbeddedSource(sources: EmbeddedScene['embedded']['sources'], key: string) {
  const value = sources[key];
  if (typeof value.gzip !== 'string') return typeof value === 'string' ? JSON.parse(value) : await value;
  // Share concurrent loads and release the encoded copy once decoded.
  const pending = unpackSource(value.gzip);
  sources[key] = pending;
  try { return sources[key] = await pending; }
  catch (error) { sources[key] = value; throw error; }
}

export function embeddedProvider({manifest, embedded}: EmbeddedScene, alternative?: EmbeddedScene): ResourceProvider {
  const filename = (url: string) => url.split('?')[0].split('/').pop()!;
  function imageUrlFor(url: string) {
    const key = filename(url);
    const data = alternative?.embedded.images[key] ?? embedded.images[key];
    if (data === undefined) throw new Error(i18n.t("main_embeddedProvider_9985ab4875", {p0: url}));
    return data;
  }
  return {
    // 清单也通过同一入口读取，基址必须包含文件名。
    base: 'embedded://scene/manifest.json', imageUrlFor,
    async json(url) {
      const key = filename(url.href);
      if (key === 'manifest.json') return manifest;
      const variantSources = alternative?.embedded.sources;
      if (variantSources && key in variantSources) {
        const variant = await readEmbeddedSource(variantSources, key);
        if (!variant.featureColorField) return variant;
        const base = await readEmbeddedSource(embedded.sources, key);
        const field: string = variant.featureColorField;
        const colors: (string | null)[] = variant.colors;
        return {...base, features: base.features.map((feature: GeoJSON.Feature, index: number) =>
          feature.properties && field in feature.properties
            ? {...feature, properties: {...feature.properties, [field]: colors[index]}}
            : feature)};
      }
      if (key in embedded.sources) return readEmbeddedSource(embedded.sources, key);
      const atlas = alternative?.embedded.poiAtlasIndex[key] ?? embedded.poiAtlasIndex[key];
      if (atlas !== undefined) return atlas;
      throw new Error(i18n.t("main_embeddedProvider_efba963919", {p0: url.pathname}));
    },
    async image(url) {
      const image = new Image();
      image.src = imageUrlFor(url);
      await image.decode();
      return createImageBitmap(image);
    },
  };
}
