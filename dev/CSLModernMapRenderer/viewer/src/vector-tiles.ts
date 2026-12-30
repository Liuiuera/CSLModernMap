import {addProtocol, type VectorSourceSpecification} from 'maplibre-gl';
import type {ChunkTransport, VectorTiles} from './scene-resources';

export const CITY_SOURCE = 'city';
export const BUILDING_TRANSITION = {duration: 200, delay: 0};

export function citySource(tiles: VectorTiles, transport: ChunkTransport): VectorSourceSpecification {
  addProtocol('cmmtiles', async ({url}, {signal}) => {
    const range = tiles.blocks[url.slice('cmmtiles://'.length)];
    if (!range) return {data: new ArrayBuffer(0)};
    const [block, offset, length] = range;
    const encoded = await transport.readBase64Slice(`tile:${block}`, offset / 3 * 4, Math.ceil(length / 3) * 4, signal);
    signal.throwIfAborted();
    const binary = atob(encoded);
    const bytes = new Uint8Array(length);
    for (let i = 0; i < length; i++) bytes[i] = binary.charCodeAt(i);
    const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'));
    return {data: await new Response(stream).arrayBuffer()};
  });
  return {type: 'vector', tiles: ['cmmtiles://{z}/{x}/{y}'], minzoom: tiles.minZoom, maxzoom: tiles.maxZoom,
    promoteId: 'featureId'};
}
