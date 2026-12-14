import type {Box, Point} from './transit-badge-layout.js';

function cellKeys(box: Box): string[] {
  const keys: string[] = [];
  for (let x = Math.floor(box[0]/64); x <= Math.floor(box[2]/64); x++)
    for (let y = Math.floor(box[1]/64); y <= Math.floor(box[3]/64); y++) keys.push(`${x}:${y}`);
  return keys;
}

export function createLabelLayout() {
  const cells = new Map<string, Box[]>();

  function reserve(box: Box): void {
    for (const key of cellKeys(box)) {
      const cell = cells.get(key);
      if (cell) cell.push(box); else cells.set(key, [box]);
    }
  }

  function overlaps(b: Box): boolean {
    return cellKeys(b).some(key => cells.get(key)?.some(a =>
      b[0] < a[2] && a[0] < b[2] && b[1] < a[3] && a[1] < b[3]));
  }

  function overlapArea(b: Box): number {
    // 同一障碍物可能跨越多个网格，只计算一次交叠面积。
    const boxes = new Set(cellKeys(b).flatMap(key => cells.get(key) ?? []));
    let area = 0;
    for (const a of boxes) area += Math.max(0, Math.min(b[2], a[2])-Math.max(b[0], a[0]))
      * Math.max(0, Math.min(b[3], a[3])-Math.max(b[1], a[1]));
    return area;
  }

  function placeName(p: {x: number; y: number}, width: number, height: number, gap: number,
    mode: 'fixed' | 'avoid' | 'hide'): Point | null {
    const dx = gap + width/2, dy = gap + height/2;
    const offsets: Point[] = [[dx, 0], [-dx, 0], [0, -dy], [0, dy]];
    let best: {offset: Point; box: Box; area: number} | undefined;
    for (const offset of offsets) {
      const x = p.x + offset[0], y = p.y + offset[1];
      const box: Box = [x-width/2, y-height/2, x+width/2, y+height/2];
      if (mode === 'hide' && overlaps(box)) continue;
      const area = mode === 'avoid' ? overlapArea(box) : 0;
      if (!best || area < best.area) best = {offset, box, area};
      if (!area) break;
    }
    if (!best) return null;
    reserve(best.box);
    return best.offset;
  }

  return {reserve, overlaps, overlapArea, placeName};
}
