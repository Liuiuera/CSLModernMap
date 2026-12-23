// 道路按路名合并，其余地点按源对象区分。
import {i18n} from './i18n';
import {stationStopIds} from './poi-anchors';

export type SearchFeature = GeoJSON.Feature<GeoJSON.Geometry, Record<string, any>> & {
  searchLine?: GeoJSON.LineString | GeoJSON.MultiLineString;
};
export type SearchSources = Record<string, {features: SearchFeature[]}>;
export type Candidate = {
  name: string; names: string[]; kind: 'building' | 'road' | 'area' | 'poi';
  key: string; feature: SearchFeature; roadParts?: SearchFeature[]; iconKey?: string; context?: string;
  categoryId: string; categoryName: string; categoryLocale: string;
};
export type SearchGroup = {key: string; label: string; locale: string; items: Candidate[]};

const featureSources = [
  ['buildings', 'building', 'buildingId'], ['roads', 'road', 'roadId'],
  ['districts', 'area', 'areaId'], ['zones', 'area', 'areaId'],
] as const;
const poiSources = ['pois', 'transitViewPois', 'stations'];
export const searchSourceKeys = [...featureSources.map(([key]) => key), ...poiSources];

export function navigationPlace({name, key, kind, feature}: Candidate) {
  const p = feature.properties;
  return {name, key, kind, geometry: feature.geometry, target: {
    roadId: p.roadId?.toString(), roadIds: p.roadIds?.map(String), stopIds: stationStopIds(p),
    buildingId: p.buildingId?.toString() ?? (p.sourceKind === 'building' ? String(p.sourceId) : undefined),
  }};
}

export function placeContext(p: SearchFeature['properties'], title: string, district = p.districtName): string {
  const parts = [district, p.areaName, p.address].filter(part => part && part !== title);
  const fallback = p.context || p.roadName;
  if (!parts.length && fallback && fallback !== title) parts.push(fallback);
  return [...new Set(parts)].join(' · ');
}

// 取靠近整条路中心的实际路段，沿用它的图钉位置和导航入口。
function roadReference(parts: SearchFeature[]) {
  let x = 0, y = 0;
  for (const {properties: p} of parts) {
    x += p.navigationAnchor[0]; y += p.navigationAnchor[1];
  }
  x /= parts.length; y /= parts.length;
  const distance = ({properties: p}: SearchFeature) => Math.hypot(p.navigationAnchor[0] - x, p.navigationAnchor[1] - y);
  return parts.reduce((best, part) => distance(part) < distance(best) ? part : best);
}

export function searchCandidates(sources: SearchSources): Candidate[] {
  const unique = new Map<string, Candidate>();
  const add = (key: string, kind: Candidate['kind'], feature: SearchFeature, poi = false) => {
    const props = feature.properties, name = String(props.name ?? '').trim();
    if (kind === 'road') {
      if (!name || props.geometryRole === 'road-boundary') return;
      key = 'roads:' + name;
    }
    const existing = unique.get(key);
    if (kind === 'road' && existing) {
      (existing.roadParts ??= [existing.feature]).push(feature);
      return;
    }
    const place = existing?.feature.properties ?? props;
    const title = place.placeName || name || existing?.name || '';
    const category = props.categoryId && props.categoryName && props.categoryLocale ? props : existing;
    const item: Candidate = {
      key, kind: existing?.kind ?? kind, name: title,
      names: [...new Set([...(existing?.names ?? []), name, title].filter(Boolean))],
      feature: existing?.feature ?? feature, iconKey: poi ? (props.iconImage ?? props.iconKey) : existing?.iconKey,
      categoryId: category?.categoryId ?? '', categoryName: category?.categoryName ?? '',
      categoryLocale: category?.categoryLocale ?? '',
      context: placeContext(place, title),
    };
    unique.set(key, item);
  };
  for (const [source, kind, id] of featureSources) for (const feature of sources[source]?.features ?? [])
    add(`${source}:${feature.properties.placeBuildingId ?? feature.properties[id] ?? feature.properties.featureId ?? feature.id}`, kind, feature);

  const seenPois = new Set<string>();
  for (const source of poiSources) for (const feature of sources[source]?.features ?? []) {
    const p = feature.properties, id = String(p.poiId ?? p.featureId ?? feature.id);
    if (seenPois.has(id)) continue;
    seenPois.add(id);
    const key = p.stationId ? `station:${p.stationId}` : p.sourceKind === 'building' ? `buildings:${p.sourceId}`
      : p.sourceKind === 'park' ? `zones:${p.sourceId}` : `poi:${id}`;
    add(key, 'poi', feature, true);
  }
  const candidates = [...unique.values()].filter(item => item.name);
  for (const item of candidates) if (item.roadParts) item.feature = roadReference(item.roadParts);
  return candidates;
}

export function searchGroups(candidates: Candidate[], query: string): SearchGroup[] {
  const normalize = (value: string) => value.normalize('NFKC').toLocaleLowerCase(i18n.language);
  query = normalize(query.trim());
  if (!query) return [];
  const ranked = candidates.map(item => {
    const label = item.categoryName || i18n.t(`search_group_${item.kind}`);
    const address = item.feature.properties.address;
    const terms = address && address !== item.name ? [...item.names, address] : item.names;
    const ranks = terms.map(normalize).map(name => name === query ? 0 : name.startsWith(query) ? 1
      : name.includes(query) ? 2 : 4);
    return {item, label, rank: Math.min(...ranks, normalize(label).includes(query) ? 3 : 4)};
  }).filter(item => item.rank < 4).sort((a, b) => a.rank - b.rank
    || a.item.name.localeCompare(b.item.name, i18n.language) || a.item.key.localeCompare(b.item.key));
  return groupMatches(ranked);
}

function groupMatches(ranked: {item: Candidate; label: string}[]): SearchGroup[] {
  const groups = new Map<string, SearchGroup>();
  // 按已排序结果首次出现的顺序建组，保留组内最佳匹配的优先级。
  for (const {item, label} of ranked) {
    const key = item.categoryId ? `category:${item.categoryId}` : item.kind;
    let group = groups.get(key);
    if (!group) {
      group = {key, label, locale: item.categoryLocale, items: []}; groups.set(key, group);
    }
    group.items.push(item);
  }
  return [...groups.values()];
}

// 分类依据地图中的设施类型和名称，不依赖界面语言。
const categories = [
  ['navigation_placeMode_metro', 'rail', /metro|subway|地铁站|地鐵站/i],
  ['map_park', 'park', /\bparks?\b|公园|公園/i],
  ['map_health', 'health', /hospital|医院|醫院/i],
  ['map_school', 'school', /school|学校|學校/i],
  ['map_university', 'school', /university|大学|大學/i],
  ['map_shop', 'shop', /shopping|\bmall\b|商场|商場/i],
  ['map_plane', 'plane', /airport|机场|機場/i],
  ['navigation_placeMode_train', 'rail', /train station|trainstation|stop:train|火车站|火車站/i],
  ['map_hotel', 'hotel', /hotel|酒店/i],
] as const;

export function placeCategories(candidates: Candidate[]) {
  const groups = categories.map(([key, icon, pattern]) => ({key, icon, pattern, items: [] as Candidate[]}));
  for (const item of candidates) {
    if (item.kind === 'road') continue;
    const type = [item.categoryId, item.categoryName, item.iconKey, ...item.names].join(' ');
    for (const group of groups) if (group.pattern.test(type)) group.items.push(item);
  }
  return groups.filter(group => group.items.length);
}

export function categoryGroups(items: Candidate[]) {
  const groups = groupMatches(items.map(item => ({item, label:item.categoryName || i18n.t(`search_group_${item.kind}`)})));
  for (const group of groups) group.items.sort((a,b) =>
    Number(a.name === group.label) - Number(b.name === group.label) || a.name.localeCompare(b.name, i18n.language));
  return groups;
}
