import type {Map as MapLibreMap} from 'maplibre-gl';
import {candidate_points, group_candidates, obstacle_score, placement_reason, rank_candidates,
  type Point, type Box, type Candidate, type Placed} from './transit-badge-layout.js';

// 预览与导出共用 preview_scene._transit_label_style 下发的像素规范。
type TransitLabelStyle = {
  preset: string;
  presets: Record<string, {padding: number; border: number; radius: number; height: number; accent: string; icon: boolean;
    icon_size?: number; icon_gap?: number; icon_width?: number}>;
  palette: {surface: string; text: string; border: string};
  icons: Record<string, string>;
  fontSizeBase: number;
  fontWeight: number;
  font: string;
  mergeDistance: number;
};

const TRANSIT_LABEL_FALLBACK: TransitLabelStyle = {
  preset: 'split-sign', presets: {}, palette: {surface: '#FFFFFF', text: '#26352F', border: '#D4DDD7'}, icons: {},
  fontSizeBase: 15,
  fontWeight: 700, font: 'Microsoft YaHei', mergeDistance: 40,
};

export function badgeStyle(raw: Record<string, any> = {}, preset?: string): TransitLabelStyle {
  const merged: Record<string, any> = {...TRANSIT_LABEL_FALLBACK};
  for (const key of Object.keys(merged)) {
    const value = raw[key];
    if (value === undefined || value === null || value === '') continue;
    if (typeof value === 'number' && !Number.isFinite(value)) continue;
    merged[key] = value;
  }

  merged.preset = String(preset ?? merged.preset);
  if (merged.preset === 'classic') merged.preset = 'split-sign';
  return merged as TransitLabelStyle;
}

function hexToRgb(hex: string): [number, number, number] {
  const normalized = hex.startsWith('#') ? hex.slice(1) : hex;
  if (normalized.length !== 6) return [0, 0, 0];
  return [parseInt(normalized.slice(0, 2), 16),
    parseInt(normalized.slice(2, 4), 16), parseInt(normalized.slice(4, 6), 16)];
}

export function badgeMetrics(style: TransitLabelStyle, size: number) {
  const preset = style.presets[style.preset];
  const outline = preset.border * size;
  const padX = preset.padding * size;
  const iconSize = preset.icon ? size * preset.icon_size! : 0;
  const iconGap = preset.icon ? size * preset.icon_gap! : 0;
  const iconWidth = preset.accent === 'split' ? size * preset.icon_width! : 0;
  const extraWidth = preset.accent === 'split'
    ? iconWidth + iconGap + padX + outline * 2
    : (padX + outline) * 2 + iconSize + iconGap;
  return {style, preset, extraWidth, iconSize, iconGap, iconWidth, size, padX, outline,
    height: size * preset.height, radius: size * preset.radius, seam: Math.max(1, Math.round(size * .4)) / 2};
}

function transitContrastText(hex: string): string {
  const luminance = (rgb: number[]) => rgb.map(v => v / 255)
    .map(v => v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4)
    .reduce((sum, v, i) => sum + v * [.2126, .7152, .0722][i], 0);
  const value = luminance(hexToRgb(hex)), dark = luminance(hexToRgb('#26352F'));
  return (Math.max(value, dark) + .05) / (Math.min(value, dark) + .05) >= 1.05 / (value + .05)
    ? '#26352F' : '#FFFFFF';
}

/** 创建和主题更新共用线路徽章样式。 */
export function paintTransitBadge(el: HTMLElement, metrics: ReturnType<typeof badgeMetrics>): void {
  const color = el.dataset.color!;
  const {style, preset} = metrics;
  const name = el.dataset.routeName ?? el.textContent ?? '';
  if (el.dataset.preset !== style.preset) {
    const title = document.createElement('span'); title.className = 'transit-badge-name';
    el.replaceChildren(title);
    if (preset.icon) {
      const tile = document.createElement('span'); tile.className = 'transit-badge-mode';
      tile.setAttribute('aria-hidden', 'true');
      const icon = document.createElement('span'); icon.className = 'transit-badge-icon';
      tile.append(icon); el.prepend(tile);
    }
    el.dataset.preset = style.preset;
  }
  el.querySelector('.transit-badge-name')!.textContent = name;
  el.style.setProperty('--badge-color', color);
  sizeTransitBadge(el, metrics);
  if (preset.icon) {
    const icon = el.querySelector('.transit-badge-icon') as HTMLElement;
    icon.style.maskImage = `url("${style.icons[el.dataset.routeKind ?? '']}")`;
    const tile = el.querySelector('.transit-badge-mode') as HTMLElement;
    tile.style.color = preset.accent === 'split' ? transitContrastText(color) : style.palette.text;
  }
  el.style.fontWeight = String(style.fontWeight);
  el.style.fontFamily = `"${style.font}", "Microsoft YaHei", sans-serif`;
  el.style.background = preset.accent === 'fill' ? color : style.palette.surface;
  el.style.color = preset.accent === 'fill' ? transitContrastText(color) : style.palette.text;
  el.style.borderColor = preset.accent === 'frame' ? color : style.palette.border;
}
export function sizeTransitBadge(el: HTMLElement, metrics: ReturnType<typeof badgeMetrics>): void {
  el.style.setProperty('--badge-pad', `${metrics.padX}px`);
  el.style.setProperty('--badge-outline', `${metrics.outline}px`);
  el.style.setProperty('--badge-size', `${metrics.size}px`);
  el.style.setProperty('--badge-icon-size', `${metrics.iconSize}px`);
  el.style.setProperty('--badge-icon-gap', `${metrics.iconGap}px`);
  el.style.setProperty('--badge-icon-width', `${metrics.iconWidth}px`);
  el.style.boxSizing = 'border-box'; el.style.display = 'flex';
  el.style.height = `${metrics.height}px`;
  el.style.maxWidth = `${180 + metrics.extraWidth}px`;
  el.style.overflow = 'hidden';
  el.style.fontSize = `${metrics.size}px`;
  el.style.borderWidth = `${metrics.outline}px`;
  el.style.borderRadius = `${metrics.radius}px`;
}

type BadgeLayout = {
  features: any[]; badge: Record<string, any>; options: Record<string, any>; repeatInterval?: number;
  selectedRoutes: Set<number>; stationPoints: Point[]; viewport: Point;
  reserve(box: Box): void; overlaps(box: Box): boolean; overlapArea(box: Box): number;
  measuredLabelWidth(name: string, font: string): number;
  marker(id: string, point: Point): HTMLElement;
};

export function placeTransitBadges(map: MapLibreMap, metrics: ReturnType<typeof badgeMetrics>, layout: BadgeLayout): void {
  const {features, badge, options, repeatInterval, selectedRoutes, stationPoints, viewport,
    reserve, overlaps, overlapArea, measuredLabelWidth, marker} = layout;
  const {style, size, seam} = metrics;
  const interval = Number(repeatInterval ?? options.repeat_interval ?? badge.repeatInterval ?? 600);
  const maximum = Math.max(1, Number(options.max_per_line ?? badge.maxPerLine ?? 4));
  const step = options.candidate_interval ?? 110;
  const limit = Math.max(maximum, options.candidate_limit ?? 72);
  const padding = Number(options.clearance_padding ?? 14);
  const font = `${style.fontWeight} ${size}px "${style.font}", "Microsoft YaHei", sans-serif`;
  type Member = {id: string; name: string; color: string; kind: string; width: number};
  const samples: Candidate<Member>[] = [];
  for (const feature of features) {
    const props = feature.properties;
    if (!selectedRoutes.has(Number(props.lineId))) continue;
    const name = String(props.name ?? '').trim();
    if (!name) continue;
    const id = String(Number(props.lineId));
    const member = {id, name, color: String(props.color), kind: String(props.kind ?? '').toLowerCase(),
      width: Math.min(180, measuredLabelWidth(name, font)) + metrics.extraWidth};
    const paths: Point[][] = feature.geometry.type === 'MultiLineString'
      ? feature.geometry.coordinates : [feature.geometry.coordinates];
    // 视野外也保留候选点，平移后已有经纬度锚点可随地图进入屏幕。
    for (const path of paths) {
      let left = Infinity, top = Infinity, right = -Infinity, bottom = -Infinity, length = 0;
      const projected = path.map(coordinate => {
        const {x, y} = map.project(coordinate);
        left = Math.min(left, x); top = Math.min(top, y);
        right = Math.max(right, x); bottom = Math.max(bottom, y);
        return [x, y] as Point;
      });
      for (let i = 1; i < projected.length; i++)
        length += Math.hypot(projected[i][0] - projected[i-1][0], projected[i][1] - projected[i-1][1]);
      const points = projected.map(([x, y]): Point => [x - left, y - top]);
      for (const [x, y] of candidate_points(points, Math.max(step, length / limit), limit, right - left, bottom - top))
        samples.push([x + left, y + top, id, member]);
    }
  }
  const groups = group_candidates(samples, options.merge_dist ?? style.mergeDistance);
  const badgeBox = (x: number, y: number, members: Member[]): Box => {
    const w = members.reduce((sum, m) => sum + m.width, seam * (members.length - 1));
    return [x - w/2, y - metrics.height/2, x + w/2, y + metrics.height/2];
  };
  const ranked: [number, number, number, number, {index: number; box: Box}][] = [];
  const pad = Math.max(2, Math.round(padding));
  groups.forEach(([x, y, , members], index) => {
    const box = badgeBox(x, y, members);
    const [outside, cost, clearance] = obstacle_score(box, stationPoints, viewport, padding);
    const area = overlapArea([box[0]-pad, box[1]-pad, box[2]+pad, box[3]+pad]);
    const occupancy = area / ((box[2]-box[0] + 2*pad) * (metrics.height + 2*pad));
    ranked.push([outside, cost, occupancy, -clearance, {index, box}]);
  });
  rank_candidates(ranked);
  const placed: Placed[] = [], counts: Record<string, number> = {};
  const used = new Set<number>();
  const add = (index: number, x: number, y: number, box: Box, members: Member[]) => {
    reserve(box);
    const id = `badge:${index}:${JSON.stringify(members.map(member => member.id))}`;
    const el = marker(id, map.unproject([x, y]).toArray());
    if (members.length > 1) {
      el.classList.add('map-transit-badge-group');
      el.style.gap = `${seam}px`;
      while (el.childElementCount < members.length) el.append(document.createElement('span'));
    }
    members.forEach((member, i) => {
      const part = members.length === 1 ? el : el.children[i] as HTMLElement;
      part.classList.add('map-transit-badge');
      part.dataset.routeId = member.id;
      part.dataset.routeName = member.name;
      part.dataset.routeKind = member.kind;
      part.dataset.color = member.color;
      paintTransitBadge(part, metrics);
    });
  };

  // 先为每条线保留首个标签；没有空位时可压住普通标注，但仍须避让已放置的线路。
  for (const force of [false, true]) {
    candidate: for (const [, , , , {index}] of ranked) {
      const [x, y, , candidates] = groups[index];
      const members = candidates.filter(member => !counts[member.id]);
      if (!members.length) continue;
      const ids = members.map(member => member.id);
      let labelY = y;
      let box = badgeBox(x, y, members);
      while (placement_reason(x, labelY, box, ids, 0, 0, maximum, placed, counts,
          force ? () => false : overlaps) !== 'placed') {
        if (!force) continue candidate;
        const step = metrics.height + 5;
        labelY = labelY <= y ? y + (y - labelY) + step : y - (labelY - y);
        box = badgeBox(x, labelY, members);
      }
      used.add(index);
      add(index, x, labelY, box, members);
    }
  }
  for (const [, , , , {index, box}] of ranked) {
    if (used.has(index)) continue;
    const [x, y, keys, members] = groups[index];
    if (placement_reason(x, y, box, keys, options.min_gap ?? 350, interval,
      maximum, placed, counts, overlaps) === 'placed') add(index, x, y, box, members);
  }
}
