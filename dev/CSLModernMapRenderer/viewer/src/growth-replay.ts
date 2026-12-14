import Flatbush from 'flatbush';

export type GrowthBounds = [number, number, number, number];
export type GrowthFeature = GeoJSON.Feature<GeoJSON.Geometry, Record<string, any>> & {
  growthStart?: number; growthParts?: GrowthFeature[];
};
type Interval = [number, number, GrowthFeature];
export const growthSources = ['roads', 'buildings', 'railway', 'labels', 'pois'] as const;
export type GrowthSource = typeof growthSources[number];
export const growthGeometry = ['roads', 'buildings', 'railway'] as const;

export class GrowthTrack {
  readonly intervals: Interval[];
  private readonly symbolIndex?: Flatbush;
  // Geometry variants with the same lifetime share one MapLibre feature-state ID.
  readonly groups = new Map<string, [number, number]>();
  readonly geometry: GrowthFeature[] = [];

  constructor(present: GrowthFeature[], split: GrowthFeature[] | undefined, geometry: boolean) {
    const intervals: Interval[] = [];
    const add = (first: number, end: number, feature: GrowthFeature) => {
      if (first < 100) intervals.push([first, end, feature]);
      if (!geometry) return;
      const id = `growth-${first}-${end}`;
      this.groups.set(id, [first, end]);
      this.geometry.push({type: 'Feature', geometry: feature.geometry, properties: {...feature.properties,
        featureId: id, growthId: feature.properties.featureId, growthFirst: first, growthEnd: end}});
    };
    // Ordinary surfaces live through the present. Only merged lines need a historical alternative.
    if (split) for (const f of split) {
      if ((f.growthStart ?? 100) < 100) add(f.growthStart!, 100, f);
    }
    for (const f of present) {
      if (f.growthParts) for (const part of f.growthParts) {
        if ((part.growthStart ?? 100) < 100) add(part.growthStart!, 100, part);
      }
      add(split || f.growthParts ? 100 : f.growthStart ?? 100, 101, f);
    }
    this.intervals = intervals;
    if (!geometry) {
      if (!intervals.length) return;
      this.symbolIndex = new Flatbush(intervals.length);
      for (const [, , feature] of intervals) {
        const shape = feature.geometry;
        if (shape.type === 'Point') {
          const [x, y] = shape.coordinates;
          this.symbolIndex.add(x, y, x, y);
        } else if (shape.type === 'LineString') {
          let west = Infinity, south = Infinity, east = -Infinity, north = -Infinity;
          for (const [x, y] of shape.coordinates) {
            west = Math.min(west, x); south = Math.min(south, y);
            east = Math.max(east, x); north = Math.max(north, y);
          }
          this.symbolIndex.add(west, south, east, north);
        } else throw new Error(`Unsupported city growth symbol geometry: ${shape.type}`);
      }
      this.symbolIndex.finish();
      return;
    }
  }

  symbols(stage: number, bounds: GrowthBounds): GrowthFeature[] {
    const indices = this.symbolIndex?.search(...bounds) ?? [];
    return indices.sort((a, b) => a - b)
      .filter(i => this.intervals[i][0] <= stage && stage < this.intervals[i][1])
      .map(i => this.intervals[i][2]);
  }

  collectionAt(stage: number): GeoJSON.FeatureCollection {
    // Replay draws from feature state and the symbol index. Only inspection and search need a full list.
    const {intervals} = this;
    let features: GrowthFeature[] | undefined;
    return {type: 'FeatureCollection', get features() {
      return features ??= intervals.filter(([first, end]) => first <= stage && stage < end).map(row => row[2]);
    }};
  }
}
