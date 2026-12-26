import {LngLatBounds, MercatorCoordinate, type Map as MapLibreMap} from 'maplibre-gl';
import type {SceneManifest} from './scene-resources';

const mercator = MercatorCoordinate.fromLngLat;

export function browseCamera(map: MapLibreMap, geoBounds: SceneManifest['world']['geoBounds'], bearing: number) {
  const bounds = new LngLatBounds(geoBounds);
  const nw = mercator(bounds.getNorthWest()), se = mercator(bounds.getSouthEast());
  const center = new MercatorCoordinate((nw.x + se.x) / 2, (nw.y + se.y) / 2).toLngLat();
  const width = se.x - nw.x, height = se.y - nw.y;
  const cover = () => {
    const {clientWidth: w, clientHeight: h} = map.getContainer();
    const sideways = Math.abs(bearing) % 180 === 90;
    // 墨卡托坐标的世界宽为 1，对应 MapLibre 零级的 512 CSS 像素。
    return Math.log2(Math.max((sideways ? h : w) / width, (sideways ? w : h) / height) / 512);
  };
  function home(duration: number) {
    map.easeTo({center, zoom:cover(), pitch:0, bearing, duration});
  }
  let searching = false;
  function lock() {
    if (searching) return;
    map.setMaxBounds(bounds);
    // maxBounds 在平面视图下直接限制拖动。旋转或倾斜时，用实际四角投影补足视野。
    map.setTransformCameraUpdate(next => {
      if (!next.pitch && !next.bearing) return {};
      const visible = map.getBounds();
      const a = mercator(visible.getNorthWest()), b = mercator(visible.getSouthEast());
      const c = mercator(map.getCenter()), requested = mercator(next.center);
      // 倾斜时远端比近端更宽。按距中心最远的边计算，缩放期间中心受限也能覆盖屏幕。
      const spanX = 2 * Math.max(c.x - a.x, b.x - c.x);
      const spanY = 2 * Math.max(c.y - a.y, b.y - c.y);
      const zoom = Math.max(next.zoom, map.getZoom() + Math.log2(Math.max(spanX / width, spanY / height)));
      const ratio = 2 ** (map.getZoom() - zoom);
      const x = Math.max(nw.x + (c.x-a.x)*ratio, Math.min(requested.x, se.x - (b.x-c.x)*ratio));
      const y = Math.max(nw.y + (c.y-a.y)*ratio, Math.min(requested.y, se.y - (b.y-c.y)*ratio));
      if (x === requested.x && y === requested.y && zoom === next.zoom) return {};
      return {center: new MercatorCoordinate(x, y).toLngLat(), zoom};
    });
  }
  return {
    home,
    // 搜索结果需要留出面板空间，退出后恢复整屏覆盖与拖动边界。
    search(active: boolean) {
      searching = active;
      if (active) map.setTransformCameraUpdate(null);
      else lock();
    },
    open(animate: boolean) {
      if (!animate) { lock(); return; }
      map.once('moveend', lock);
      home(1050);
    },
  };
}
