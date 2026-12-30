import type {Map as MapLibreMap} from 'maplibre-gl';

// Standalone smooth maps on touch devices only.
export function enableMobileResolution(map: MapLibreMap, restingRatio: () => number) {
  let inMotion = false;
  function restoreResolution() {
    inMotion = false;
    const ratio = restingRatio();
    if (map.getPixelRatio() !== ratio) map.setPixelRatio(ratio);
  }

  let restore = 0, pendingFrame = 0;
  let cover: HTMLCanvasElement | undefined;
  function cancelFade() {
    map.off('render', capture);
    map.off('render', reveal);
    cancelAnimationFrame(pendingFrame);
    cover?.remove();
    cover = undefined;
  }
  function reveal() {
    if (!cover) return;
    const layer = cover;
    const animation = layer.animate([{opacity: 1}, {opacity: 0}], {
      duration: 180, easing: 'ease-in-out', fill: 'forwards',
    });
    animation.onfinish = () => {
      layer.remove();
      if (cover === layer) cover = undefined;
    };
  }
  function capture() {
    // Copy the current WebGL frame before the browser discards its buffer.
    const canvas = map.getCanvas();
    const layer = document.createElement('canvas');
    layer.width = canvas.width;
    layer.height = canvas.height;
    layer.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;pointer-events:none';
    layer.setAttribute('aria-hidden', 'true');
    const ctx = layer.getContext('2d');
    if (ctx) {
      ctx.drawImage(canvas, 0, 0);
      cover = layer;
      canvas.after(layer);
    }
    pendingFrame = requestAnimationFrame(() => {
      restoreResolution();
      if (cover) {
        map.once('render', reveal);
        map.triggerRepaint();
      }
    });
  }

  map.on('movestart', () => {
    // setPixelRatio also emits a synthetic movement pair during idle resize.
    if (!map.isMoving()) return;
    clearTimeout(restore);
    cancelFade();
    inMotion = true;
    const ratio = Math.min(1, restingRatio());
    // MapLibre 6.21 setPixelRatio calls stop() during touch drags.
    // Only resize the backing canvas here, without resetting gesture handlers.
    if (map.getPixelRatio() !== ratio) {
      map._overridePixelRatio = ratio;
      map._resizeInternal(false);
      map.triggerRepaint();
    }
  });
  map.on('moveend', () => {
    if (!inMotion) return;
    clearTimeout(restore);
    restore = window.setTimeout(() => {
      if (map.isMoving()) return;
      if (map.getPixelRatio() < restingRatio()
          && !matchMedia('(prefers-reduced-motion: reduce)').matches) {
        map.once('render', capture);
        map.triggerRepaint();
        return;
      }
      restoreResolution();
    }, 200);
  });
  function reset() {
    clearTimeout(restore);
    cancelFade();
    inMotion = false;
  }
  function resize() {
    reset();
    restoreResolution();
  }
  function interrupt() {
    if (!inMotion) cancelFade();
  }
  const canvas = map.getCanvas();
  canvas.addEventListener('pointerdown', interrupt);
  window.addEventListener('resize', resize);
  map.on('webglcontextlost', reset);
  map.on('webglcontextrestored', restoreResolution);
  map.on('remove', () => {
    reset();
    canvas.removeEventListener('pointerdown', interrupt);
    window.removeEventListener('resize', resize);
  });
}
