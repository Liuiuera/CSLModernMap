import {rolldown} from 'rolldown';

// Compile the pinned MapLibre worker from TypeScript. Keep node_modules untouched.
// Fail the build on upstream changes to the two line tessellation sites.
export async function buildWorker(file: string) {
  let transformed = false;
  const worker = await rolldown({
    transform: {typescript: {removeClassFieldsWithoutInitializer: true}},
    input: 'node_modules/maplibre-gl/src/source/worker.ts',
    plugins: [{
      name: 'building-rings',
      transform(code, id) {
        if (!id.endsWith('line_bucket.ts')) return;
        function insert(anchor: string, before: string) {
          if (code.split(anchor).length !== 2) throw new Error('Review MapLibre line_bucket.ts before upgrading');
          code = code.replace(anchor, before + anchor);
        }
        insert('const isPolygon = VectorTileFeature.types', `
          const building = this.layerIds.length === 1 && this.layerIds[0] === 'buildings-outline' && this.layers[0].metadata?.smooth;
          if (building) {
            const width = this.layers[0].getPaintProperty('line-width');
            // 256 tile units = 16 CSS pixels. Cull only rings wholly outside one padded edge.
            if (typeof width === 'number' && width >= 0 && width <= 8) {
              let outside = 15;
              for (const {x,y} of vertices) {
                outside &= (x < -256 ? 1 : x > 8448 ? 2 : 0) | (y < -256 ? 4 : y > 8448 ? 8 : 0);
                if (!outside) break;
              }
              if (outside) return;
            }
          }
        `);
        insert('this.addCurrentVertex(currentVertex, nextNormal, -offsetA, -offsetB, segment, false, offsetNormal);', `
          // Reuse the inner vertex only when both packed extrusion components match.
          const same = (a, b) => Math.round(63*a) === Math.round(63*b);
          const sign = lineTurnsLeft ? 1 : -1;
          if (building && prevVertex && currentJoin === 'fakeround' && this.distance < 15000 &&
              same(sign*prevNormal.x + prevNormal.y*offset, sign*nextNormal.x - nextNormal.y*offset) &&
              same(sign*prevNormal.y - prevNormal.x*offset, sign*nextNormal.y + nextNormal.x*offset)) {
            this.addHalfVertex(currentVertex, -sign*nextNormal.x, -sign*nextNormal.y,
              -sign*offsetNormal.x, -sign*offsetNormal.y, false, lineTurnsLeft, segment);
          } else `);
        transformed = true;
        return code;
      },
    }],
  });
  try {
    await worker.write({file, format: 'es', minify: true});
    if (!transformed) throw new Error('Missing MapLibre line bucket');
  }
  finally { await worker.close(); }
}
