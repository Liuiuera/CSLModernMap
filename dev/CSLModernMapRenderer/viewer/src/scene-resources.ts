import {i18n} from './i18n';
import type {PreviewPerformance} from './performance';
import type {RoadTheme} from './road-paint';
import type {SurfaceDistanceSpec} from './surface-distance-layer';

export type FullTheme = Record<string, any> & { road: RoadTheme };
export type VectorTiles = {
  minZoom: number; maxZoom: number; buildingZoom: number;
  continuousRoadAxes?: boolean;
  roadKinds: {properties: Record<string, any>; lod?: {district: boolean}}[];
  pairedRoadKinds?: VectorTiles['roadKinds'];
  blocks: Record<string, [block: number, offset: number, length: number]>;
  pairedLayers: Record<string, string>;
  buildingHeight?: {present: boolean; measured: boolean};
  pairedBuildingHeight?: VectorTiles['buildingHeight'];
};
export type SceneManifest = {
  trees3d?: {url: string};
  preview3d?: {url: string};
  performanceDiagnostics?: boolean;
  schemaVersion: number;
  sceneId: string;
  revision: number;
  distanceDetail?: boolean;
  vectorTiles?: VectorTiles;
  htmlQuality?: string;
  completion?: 'base' | 'complete';
  roadOrder?: {flatGroups?: unknown[]};
  world: { bounds?: [number, number, number, number]; geoBounds: [[number, number], [number, number]] };
  sources: Record<string, string>;
  sourceRevisions: Record<string, number>;
  poiAtlas?: { appearance?: 'light' | 'dark'; image: string; index: string };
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
  layers: Record<string, boolean>;
  renderStack?: string[];
  theme: FullTheme;
};

type EmbeddedScene = {
  manifest: SceneManifest;
  embedded: {
    sources: Record<string, any>;
    images: Record<string, string>;
    poiAtlasIndex: Record<string, any>;
  };
};
export type EmbeddedPayload = EmbeddedScene & { pairedTheme?: EmbeddedScene & {dark: boolean} };

export type ChunkedThemeMeta = {
  manifest: SceneManifest;
  poiAtlasIndex: Record<string, any>;
  sources: string[];
  images: Record<string, string>;
};
export type ChunkedSceneMeta = ChunkedThemeMeta & {
  format: 'cmm-chunks-v1';
  pairedTheme?: ChunkedThemeMeta & {dark: boolean};
};

export type ChunkTransport = {
  readJson(chunkId: string, signal?: AbortSignal): Promise<any>;
  readImageUrl(chunkId: string, mime: string, signal?: AbortSignal): Promise<string> | string;
  readBase64Slice(chunkId: string, start: number, length: number, signal?: AbortSignal): Promise<string> | string;
};

export type ResourceProvider = {
  base: string;
  usePaired?: boolean;
  json(url: URL, trace?: PreviewPerformance, signal?: AbortSignal): Promise<any>;
  image(url: string, trace?: PreviewPerformance, signal?: AbortSignal): Promise<ImageBitmap>;
  imageUrlFor(url: string): Promise<string> | string;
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

function base64GzipStream(encoded: string): ReadableStream<Uint8Array<ArrayBuffer>> {
  if (typeof DecompressionStream !== 'function')
    throw new Error(i18n.t('main_gzipRequired'));
  const cleaned = encoded.trim();
  const fromB64 = (Uint8Array as unknown as {fromBase64?: (s: string) => Uint8Array<ArrayBuffer>}).fromBase64;
  if (typeof fromB64 === 'function') {
    const bytes = fromB64(cleaned);
    return new Blob([bytes]).stream();
  }
  // Stream 1 MiB (divisible by 4) Base64 slices into DecompressionStream so large sources
  // never allocate a full-file binary string or full compressed buffer on the JS heap.
  const step = 1048576;
  let offset = 0;
  const rawStream = new ReadableStream<Uint8Array<ArrayBuffer>>({
    pull(controller) {
      if (offset >= cleaned.length) {
        controller.close();
        return;
      }
      const slice = cleaned.slice(offset, offset + step);
      offset += step;
      const binary = atob(slice);
      const bytes = new Uint8Array(binary.length);
      for (let i = 0; i < bytes.length; i++) bytes[i] = binary.charCodeAt(i);
      controller.enqueue(bytes);
    },
  });
  return rawStream;
}

export async function unpackGzipBase64Json(encoded: string): Promise<any> {
  return new Response(base64GzipStream(encoded).pipeThrough(new DecompressionStream('gzip'))).json();
}

function applyColorOverride(base: any, variant: any): any {
  const fields: Record<string, (string | null)[]> | null = variant.featureColorFields
    ?? (variant.featureColorField ? {[variant.featureColorField]: variant.colors} : null);
  if (!fields) return variant;
  const entries = Object.entries(fields);
  return {
    ...base,
    features: base.features.map((feature: GeoJSON.Feature, index: number) => {
      if (!feature.properties) return feature;
      const nextProps: Record<string, any> = {...feature.properties};
      for (const [field, colors] of entries) {
        const val = colors[index];
        if (val == null) delete nextProps[field];
        else nextProps[field] = val;
      }
      return {...feature, properties: nextProps};
    }),
  };
}

async function readEmbeddedSource(sources: EmbeddedScene['embedded']['sources'], key: string) {
  const value = sources[key];
  if (!value || typeof value.gzip !== 'string')
    return typeof value === 'string' ? JSON.parse(value) : await value;
  // Decode on demand without writing the expanded FeatureCollection back into embedded.sources.
  return unpackGzipBase64Json(value.gzip);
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
    base: 'embedded://scene/manifest.json', imageUrlFor,
    async json(url) {
      const key = filename(url.href);
      if (key === 'manifest.json') return manifest;
      const variantSources = alternative?.embedded.sources;
      if (variantSources && key in variantSources) {
        const variant = await readEmbeddedSource(variantSources, key);
        if (!variant.featureColorField && !variant.featureColorFields) return variant;
        const base = await readEmbeddedSource(embedded.sources, key);
        return applyColorOverride(base, variant);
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

export function createDomChunkTransport(): ChunkTransport {
  const elements = new Map<string, HTMLScriptElement>();
  for (const el of document.querySelectorAll<HTMLScriptElement>('script[data-cmm-chunk]')) {
    const id = el.dataset.cmmChunk;
    if (id) elements.set(id, el);
  }
  const inFlight = new Map<string, Promise<any>>();

  // Themes, traffic, terrain and navigation can request the same resource again.
  // Keep compressed bytes outside the DOM, never a second expanded scene.
  const packed = new Map<string, Blob>();
  function element(id: string) {
    const el = elements.get(id);
    if (!el) throw new Error(i18n.t("main_embeddedProvider_efba963919", {p0: id}));
    return el;
  }

  async function decode(id: string) {
    let blob = packed.get(id);
    if (!blob) {
      const el = element(id);
      blob = await new Response(base64GzipStream(el.textContent ?? '')).blob();
      packed.set(id, blob);
      el.remove();
      elements.delete(id);
    }
    return new Response(blob.stream().pipeThrough(new DecompressionStream('gzip'))).json();
  }

  return {
    readJson(id) {
      const pending = inFlight.get(id);
      if (pending) return pending;
      const task = decode(id).finally(() => inFlight.delete(id));
      inFlight.set(id, task);
      return task;
    },
    readImageUrl(id, mime) {
      return 'data:' + mime + ';base64,' + element(id).textContent;
    },
    readBase64Slice(id, start, length) {
      return (element(id).textContent ?? '').slice(start, start + length);
    },
  };
}

export function chunkedProvider(
  meta: ChunkedSceneMeta,
  transport: ChunkTransport,
  usePaired = false,
  manifestOverride?: SceneManifest,
): ResourceProvider {
  const filename = (url: string) => url.split('?')[0].split('/').pop()!;
  const paired = usePaired ? meta.pairedTheme : undefined;
  const activeManifest = manifestOverride ?? (paired ?? meta).manifest;
  const pairedSourceSet = new Set(meta.pairedTheme?.sources ?? []);
  const baseSourceSet = new Set(meta.sources);

  async function resolveImageUrl(url: string, signal?: AbortSignal): Promise<string> {
    const key = filename(url);
    if (paired && key in paired.images) {
      return transport.readImageUrl(`paired-image:${key}`, paired.images[key], signal);
    }
    if (key in meta.images) {
      return transport.readImageUrl(`image:${key}`, meta.images[key], signal);
    }
    throw new Error(i18n.t("main_embeddedProvider_9985ab4875", {p0: url}));
  }

  return {
    base: 'embedded://scene/manifest.json',
    usePaired,
    imageUrlFor: url => resolveImageUrl(url),
    async json(url, _trace, signal) {
      const key = filename(url.href);
      if (key === 'manifest.json') return activeManifest;
      if (paired && pairedSourceSet.has(key)) {
        const variant = await transport.readJson(`paired-source:${key}`, signal);
        if (!variant.featureColorField && !variant.featureColorFields) return variant;
        const base = await transport.readJson(`source:${key}`, signal);
        return applyColorOverride(base, variant);
      }
      if (baseSourceSet.has(key)) {
        return transport.readJson("source:" + key, signal);
      }
      const atlas = paired?.poiAtlasIndex[key] ?? meta.poiAtlasIndex[key];
      if (atlas !== undefined) return atlas;
      throw new Error(i18n.t("main_embeddedProvider_efba963919", {p0: url.pathname}));
    },
    async image(url, _trace, signal) {
      const src = await resolveImageUrl(url, signal);
      if (src.startsWith('data:')) {
        const image = new Image();
        image.src = src;
        await image.decode();
        return createImageBitmap(image);
      }
      const response = await fetch(src, {signal});
      if (!response.ok) throw new Error(`image HTTP ${response.status}`);
      return createImageBitmap(await response.blob());
    },
  };
}

export type ResolvedOfflineBoot =
  | { kind: 'legacy'; payload: EmbeddedPayload; manifest: SceneManifest }
  | { kind: 'chunked'; meta: ChunkedSceneMeta; transport: ChunkTransport; manifest: SceneManifest };

export function resolveOfflineBoot(): ResolvedOfflineBoot | null {
  const g = globalThis as any;
  if (g.__CSL_CHUNK_SCENE__ && g.__CSL_CHUNK_TRANSPORT__) {
    const meta = g.__CSL_CHUNK_SCENE__ as ChunkedSceneMeta;
    if (meta.format !== 'cmm-chunks-v1') throw new Error('Unsupported map format');
    return {kind: 'chunked', meta, transport: g.__CSL_CHUNK_TRANSPORT__ as ChunkTransport, manifest: meta.manifest};
  }
  if (typeof document !== 'undefined') {
    const el = document.getElementById('cmm-scene');
    if (el?.textContent) {
      const meta = JSON.parse(el.textContent) as ChunkedSceneMeta;
      if (meta.format !== 'cmm-chunks-v1') throw new Error('Unsupported map format');
      return {kind: 'chunked', meta, transport: createDomChunkTransport(), manifest: meta.manifest};
    }
  }
  if (g.__CSL_SCENE__) {
    const payload = g.__CSL_SCENE__ as EmbeddedPayload;
    return {kind: 'legacy', payload, manifest: payload.manifest};
  }
  return null;
}
