import {i18n} from './i18n';
import type {PreviewPerformance} from './performance';
import type {RoadTheme} from './road-paint';
import type {SurfaceDistanceSpec} from './surface-distance-layer';

export type FullTheme = Record<string, any> & { road: RoadTheme };
export type SceneManifest = { trees3d?: {url: string}; preview3d?: {url: string}; performanceDiagnostics?: boolean; schemaVersion: number; sceneId: string; revision: number;
  htmlQuality?: string; completion?: 'base' | 'complete';
  roadOrder?: {flatGroups?: unknown[]};
  world: { bounds?: [number, number, number, number]; geoBounds: [[number, number], [number, number]] }; sources: Record<string, string>;
  sourceRevisions: Record<string, number>; poiAtlas?: { appearance?: 'light' | 'dark'; image: string; index: string };
  fonts?: Record<string, {family: string; url: string}>;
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
export type EmbeddedPayload = {
  manifest: SceneManifest;
  embedded: {
    sources: Record<string, any>;          // 文件名(无查询串) -> FeatureCollection
    images: Record<string, string>;        // 文件名 -> data URI
    fonts?: Record<string, string>;        // 文件名 -> data URI
    poiAtlasIndex: Record<string, any>;    // 文件名 -> 解析后的 atlas 索引
  };
};

export type ResourceProvider = {
  base: string;
  json(url: URL, trace?: PreviewPerformance, signal?: AbortSignal): Promise<any>;
  image(url: string, trace?: PreviewPerformance, signal?: AbortSignal): Promise<ImageBitmap>;
  imageUrlFor(url: string): string;
  fontUrl(url: string): string | undefined;
};

export function httpProvider(base: string): ResourceProvider {
  const resolve = (url: string) => new URL(url, base).href;
  return {
    base, imageUrlFor: resolve, fontUrl: resolve,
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

export function embeddedProvider({manifest, embedded}: EmbeddedPayload): ResourceProvider {
  const filename = (url: string) => url.split('?')[0].split('/').pop()!;
  function imageUrlFor(url: string) {
    const data = embedded.images[filename(url)];
    if (data === undefined) throw new Error(i18n.t("main_embeddedProvider_9985ab4875", {p0: url}));
    return data;
  }
  return {
    // 清单也通过同一入口读取，基址必须包含文件名。
    base: 'embedded://scene/manifest.json', imageUrlFor,
    fontUrl: url => embedded.fonts?.[url.split('?')[0]],
    async json(url) {
      const key = filename(url.href);
      if (key === 'manifest.json') return manifest;
      const value = embedded.sources[key] ?? embedded.poiAtlasIndex[key];
      if (value === undefined) throw new Error(i18n.t("main_embeddedProvider_efba963919", {p0: url.pathname}));
      return typeof value === 'string' ? JSON.parse(value) : value;
    },
    async image(url) {
      const image = new Image();
      image.src = imageUrlFor(url);
      await image.decode();
      return createImageBitmap(image);
    },
  };
}

const loadedFonts = new Set<string>();
export async function loadSceneFonts(manifest: SceneManifest, provider: ResourceProvider, current: () => boolean,
                                     warn: (error: unknown) => void, onLoad: () => void): Promise<void> {
  const assets = new Map(Object.values(manifest.fonts ?? {}).map(asset => [asset.family, asset]));
  await Promise.all([...assets.values()].map(async asset => {
    if (loadedFonts.has(asset.family)) return;
    const url = provider.fontUrl(asset.url);
    if (!url) throw new Error(i18n.t("main_loadSceneFonts_1bbe594fcf", {p0: asset.url.split('?')[0]}));
    const font = await new FontFace(asset.family, `url("${url}")`, {
      weight: asset.family.endsWith('-Bold') ? '700' : '400',
    }).load();
    if (!current()) return;
    document.fonts.add(font);
    loadedFonts.add(asset.family);
    onLoad();
  }).map(task => task.catch(warn)));
}
