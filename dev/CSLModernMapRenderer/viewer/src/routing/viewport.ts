import type {Map as MapLibreMap} from 'maplibre-gl';

// 侧栏与上下布局都按实际遮挡范围取景。尺寸切换不改变选点和算路状态。
export function routePadding(map: MapLibreMap, header: HTMLElement, footer: HTMLElement) {
  const frame = map.getContainer().getBoundingClientRect();
  const head = header.getBoundingClientRect(), panel = footer.getBoundingClientRect();
  const side = getComputedStyle(footer).getPropertyValue('--route-side').trim() === '1';
  const left = side ? Math.max(head.right, panel.right) - frame.left : 0;
  const top = side || footer.contains(header) ? 0 : head.bottom - frame.top;
  const bottom = side ? 0 : frame.bottom - panel.top;
  const tools = map.getContainer().querySelector<HTMLElement>('.preview-view-actions')!;
  const right = tools.getClientRects().length ? frame.right - tools.getBoundingClientRect().left : 0;
  const width = frame.width - left - right, height = frame.height - top - bottom;
  if (width <= 0 || height <= 0) return null;
  const x = Math.min(width / 4, 48), y = Math.min(height / 4, 48);
  return {top:top+y, bottom:bottom+y, left:left+x, right:right+x};
}
