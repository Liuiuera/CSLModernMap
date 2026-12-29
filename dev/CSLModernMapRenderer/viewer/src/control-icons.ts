// 共用按钮内容；文字更新时保留图标，避免播放进度刷新时重复创建节点。
import {iconPaths} from './control-icon-paths';
import fluent from './fluent.json';
import material from './material.json';
import ionicons from '../../resources/ios/ionicons.json';
import './control-icons.css';

const outlinePaths = {
  trees: 'M9 3 3 12h3l-4 6h14l-4-6h3ZM9 18v4M16 4l5 8h-2l3 6h-4m-1 0v3',
  depart: 'M12 13V3m-4 4 4-4 4 4m-1 11a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z',
  straight: 'M12 21V4m-5 5 5-5 5 5',
  'turn-left': 'M17 21v-9a4 4 0 0 0-4-4H4m5-5L4 8l5 5',
  'turn-right': 'M7 21v-9a4 4 0 0 1 4-4h9m-5-5 5 5-5 5',
  'turn-around': 'M6 20V9a6 6 0 0 1 12 0v10m-4-4 4 4 4-4',
  arrive: 'M5 21V4m0 1c5-4 9 4 14 0v10c-5 4-9-4-14 0',
} as const;

export type ControlIcon = keyof typeof fluent | keyof typeof outlinePaths;

export function controlIcon(name: ControlIcon): SVGSVGElement {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.classList.add('preview-icon');
  svg.setAttribute('aria-hidden', 'true'); svg.setAttribute('focusable', 'false');
  svg.setAttribute('viewBox', '0 0 24 24');
  const style = document.documentElement.dataset.iconStyle;
  if (name in fluent) {
    const key = name as keyof typeof fluent;
    if (style === 'ionicons') {
      svg.setAttribute('viewBox', '0 0 512 512');
      svg.innerHTML = ionicons[key];
    } else if (style === 'tabler' && name in iconPaths) {
      svg.setAttribute('viewBox', '0 0 1000 1000');
      svg.innerHTML = '<path d="' + iconPaths[name as keyof typeof iconPaths] + '"/>';
    } else svg.innerHTML = style === 'material' ? material[key] : fluent[key];
    return svg;
  }
  // Keep the directional geometry used by simulation instructions.
  const path = document.createElementNS(svg.namespaceURI, 'path');
  path.setAttribute('d', outlinePaths[name as keyof typeof outlinePaths]);
  path.setAttribute('fill', 'none'); path.setAttribute('stroke', 'currentColor');
  path.setAttribute('stroke-width', '2'); path.setAttribute('stroke-linecap', 'round');
  path.setAttribute('stroke-linejoin', 'round');
  svg.append(path); return svg;
}

export function setButtonContent(button: HTMLButtonElement, label: string, icon: ControlIcon): void {
  button.classList.add('preview-button');
  let caption = button.querySelector<HTMLSpanElement>(':scope > .preview-button-label');
  if (!caption || button.dataset.previewIcon !== icon) {
    caption = document.createElement('span'); caption.className = 'preview-button-label';
    button.replaceChildren(controlIcon(icon), caption);
    button.dataset.previewIcon = icon;
  }
  caption.textContent = label;
}
