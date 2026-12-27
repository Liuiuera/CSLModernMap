import type {Map as MapLibreMap} from 'maplibre-gl';
import {geo} from './geometry';
import type {DrivingGeometry} from './route-geometry';

const svg = 'http://www.w3.org/2000/svg';
const revealDurationMs = 1100;

// 展开时只更新 SVG 的描边进度，不修改已就绪的路线数据。
export function revealRoutes(map: MapLibreMap, candidates: DrivingGeometry[], selected: DrivingGeometry,
                             show: () => void): () => void {
  const overlay = document.createElementNS(svg, 'svg');
  overlay.classList.add('navigation-reveal');
  overlay.setAttribute('aria-hidden', 'true');
  const routes = candidates.filter(route => route !== selected);
  routes.push(selected);
  const paths = routes.map(route => {
    const primary = route === selected;
    const path = document.createElementNS(svg, 'path');
    path.setAttribute('pathLength', '1');
    path.setAttribute('stroke-width', primary ? '14' : '11');
    path.setAttribute('stroke', primary ? '#195ba5' : '#869aae');
    overlay.append(path);
    const inner = path.cloneNode() as SVGPathElement;
    inner.setAttribute('stroke-width', primary ? '8' : '5');
    inner.setAttribute('stroke', primary ? '#379fff' : '#c5d9ee');
    overlay.append(inner);
    const overview = route.overview.flatMap(f => f.geometry.coordinates as [number, number][]);
    return {path, inner, overview, route, detail: undefined as [number, number][] | undefined};
  });
  // 窄屏结果面板展开时会再次自动取景，动画跟随相机。用户操作地图则直接显示最终路线。
  const project = () => {
    for (const item of paths) {
      const {path, inner, overview, route} = item;
      const points = map.getZoom() < 15 ? overview : (item.detail ??= route.parts.flatMap(part => part.points.map(geo)));
      const d = 'M' + points.map(point => {
        const p = map.project(point);
        return `${p.x.toFixed(2)},${p.y.toFixed(2)}`;
      }).join('L');
      path.setAttribute('d', d);
      inner.setAttribute('d', d);
    }
  };
  let frame = 0, previous = 0, elapsed = 0;
  const remove = () => {
    cancelAnimationFrame(frame);
    map.off('move', project);
    map.off('movestart', finish);
    map.off('render', fade);
    overlay.remove();
  };
  const fade = () => {
    overlay.animate({opacity: [1, 0]}, {duration: 120, fill: 'forwards'}).onfinish = remove;
  };
  const finish = (event: {originalEvent?: Event}) => {
    if (!event.originalEvent) return;
    remove();
    show();
  };
  // 从首个可绘制帧计时，避免大地图上一帧的耗时吞掉展开动画。
  const draw = (now: number) => {
    if (previous) elapsed += Math.min(80, now - previous);
    previous = now;
    const t = Math.min(1, elapsed / revealDurationMs);
    overlay.style.strokeDashoffset = String(1 - t*t*(3 - 2*t));
    if (t < 1) frame = requestAnimationFrame(draw);
    else {
      map.off('movestart', finish);
      map.once('render', fade);
      show();
    }
  };
  project();
  map.on('move', project);
  map.on('movestart', finish);
  map.getCanvas().after(overlay);
  frame = requestAnimationFrame(draw);
  return remove;
}
