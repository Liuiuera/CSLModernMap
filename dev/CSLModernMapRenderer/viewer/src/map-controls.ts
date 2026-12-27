import type {Map as MapLibreMap} from 'maplibre-gl';
import {i18n} from './i18n';
import {optionCards} from './map-cards';
import {CAMERA_TRANSITION_MS, type Preview3D, type ViewMode} from './preview-3d';
import {controlIcon, type ControlIcon} from './control-icons';
import {readPreviewQuality, type PreviewQuality} from './preview-quality';

declare global {
  interface Window { cmmOpenMap?: () => void; cmmBack?: () => boolean }
}

const text = (key: string) => i18n.t('map_' + key);

const sizeRows = [
  ['textPercent', 'text', .5], ['linePercent', 'lines', .75], ['iconPercent', 'icons', .5],
] as const;

export function savedSizes(base: PreviewQuality): PreviewQuality {
  if (!window.cmmOpenMap) return base;
  const overrides = Object.fromEntries(sizeRows.map(([id]) => [id, Number(localStorage.getItem('cmm.'+id) ?? base[id])]));
  return readPreviewQuality(overrides, base);
}

function sizeEditor(quality: PreviewQuality, apply: (value: PreviewQuality) => void) {
  const panel = document.createElement('section');
  panel.className = 'map-sizes'; panel.hidden = true;
  const title = button(i18n.t('controls_back'), controlIcon('arrow-back-up'), () => { panel.hidden = true; });
  title.append(text('sizes'));
  const header = document.createElement('div');
  for (const key of ['content','far','medium','near']) {
    const cell = document.createElement('span'); cell.textContent = text(key); header.append(cell);
  }
  panel.append(title, header);
  const values = {...quality};
  const reset = document.createElement('button');
  reset.type = 'button'; reset.textContent = text('reset');
  const sliders: HTMLInputElement[] = [];
  for (const [key, label, far] of sizeRows) {
    const row = document.createElement('label');
    const input = document.createElement('input');
    input.type = 'range'; input.min = '50'; input.max = '200'; input.step = '5';
    input.setAttribute('aria-label',text(label) + ' · ' + text('medium')); input.name = key;
    const [name, distant, mid, near] = Array.from({length:4}, () => document.createElement('span'));
    name.textContent = text(label);
    const render = () => {
      const n = input.valueAsNumber;
      distant.textContent = '≤' + n * far + '%';
      mid.textContent = n + '%'; near.textContent = n * 1.25 + '%';
      input.setAttribute('aria-valuetext', mid.textContent);
    };
    input.value = String(values[key]); render();
    input.oninput = render;
    input.onchange = () => {
      values[key] = input.valueAsNumber;
      apply({...values}); if (window.cmmOpenMap) localStorage.setItem('cmm.'+key, input.value);
    };
    sliders.push(input); row.append(name,distant,mid,near,input); panel.append(row);
  }
  reset.onclick = () => {
    sizeRows.forEach(([key],i) => {
      values[key] = 100; if (window.cmmOpenMap) localStorage.removeItem('cmm.'+key);
      sliders[i].value = '100'; sliders[i].dispatchEvent(new Event('input'));
    });
    apply({...values});
  };
  panel.append(reset);
  return panel;
}

const glyphs = {
  rail: 'M5 6Q5 3 12 3T19 6V16Q19 18 17 18H7Q5 18 5 16ZM5 12H19M12 6V12M8 18L5 21M16 18L19 21M8 15h.1M16 15h.1',
  park: 'M12 3L5 12H8L3 18H21L16 12H19ZM12 18V22',
  health: 'M9 3H15V9H21V15H15V21H9V15H3V9H9Z',
  school: 'M2 9L12 4L22 9L12 14ZM6 11V17Q12 21 18 17V11M22 9V16',
  shop: 'M5 8H19L21 21H3ZM9 10V6a3 3 0 016 0V10',
  plane: 'M10 10L3 14V16L10 14V18L8 20V21L12 20L16 21V20L14 18V14L21 16V14L14 10V5Q12 0 10 5Z',
  hotel: 'M3 19V5M3 16H21V19M7 10H10V13H7ZM13 16V9H18Q21 9 21 12V16',
  settings: 'M9.5 4L10 2.4H14L14.5 4L17 5.5L19 5L21 8.5L19.5 10V14L21 15.5L19 19L17 18.5L14.5 20L14 21.6H10L9.5 20L7 18.5L5 19L3 15.5L4.5 14V10L3 8.5L5 5L7 5.5ZM15.5 12a3.5 3.5 0 1 1-7 0a3.5 3.5 0 1 1 7 0',
  scale: 'M3 6V17H21V6M9 13V17M15 13V17',
} as const;

export function mapIcon(key: keyof typeof glyphs) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg','svg');
  svg.setAttribute('viewBox', '0 0 24 24'); svg.setAttribute('aria-hidden', 'true');
  svg.innerHTML = '<path fill="none" stroke="currentColor" stroke-width="1.95" stroke-linecap="round" stroke-linejoin="round" d="'+glyphs[key]+'"/>';
  return svg;
}

function button(label: string, icon: SVGSVGElement, action: () => void) {
  const b = document.createElement('button');
  b.type = 'button'; b.setAttribute('aria-label', label); b.onclick = action; b.append(icon);
  return b;
}

export type PreviewPanel = 'settings' | 'layers' | 'search' | 'navigation' | 'transit';
export function openPreviewPanel(root: HTMLElement, panel: PreviewPanel): void {
  root.dispatchEvent(new CustomEvent('previewpanelopen', {detail: panel}));
}

type TreeToggle = {
  available: () => boolean;
  enabled: () => boolean;
  toggle: () => void;
};

export function installMapControls(map: MapLibreMap, preview3d: Preview3D, fit: () => void,
  quality: PreviewQuality | undefined, apply: (value: PreviewQuality) => void, back: () => boolean, showGuide: () => void,
  trees: TreeToggle) {
  const root = document.querySelector<HTMLElement>('.preview-controls')!;
  const search = root.querySelector<HTMLElement>('.preview-search')!;
  const compass = document.createElement('button');
  compass.className = 'map-compass'; compass.type = 'button';
  compass.innerHTML = '<svg viewBox="0 0 32 32" aria-hidden="true"><path d="M16 1 22 16H10Z" fill="#e44442"/><path d="M16 31 10 16H22Z" fill="#687889"/><circle cx="16" cy="16" r="2.5" fill="white"/></svg>';
  compass.onclick = () => map.resetNorth();
  const orient = () => { compass.querySelector('svg')!.style.transform = 'rotate('+(-map.getBearing())+'deg)'; };
  map.on('rotate', orient); orient();
  root.append(compass);
  if (quality) {
    document.body.classList.add('map-browsing');
    root.append(document.querySelector('.preview-watermark')!);
  }

  const menu = document.createElement('section');
  const sizes = quality && sizeEditor(quality, apply);
  menu.className = 'map-menu'; menu.id = 'map-menu'; menu.hidden = true;
  const trigger = button('', mapIcon('settings'), () => open(menu.hidden ? menu : null));
  trigger.className = 'map-settings'; trigger.setAttribute('aria-controls',menu.id);
  const threeD = document.querySelector<HTMLButtonElement>('.preview-3d-toggle')!;
  const popup = document.createElement('section');
  popup.id = 'preview-3d-menu';
  threeD.after(popup);
  threeD.setAttribute('aria-controls', popup.id);
  threeD.onclick = () => open(popup.hidden ? popup : null);
  const open = (target: HTMLElement | null) => {
    menu.hidden = target !== menu;
    popup.hidden = target !== popup;
    if (sizes) sizes.hidden = true;
    trigger.setAttribute('aria-expanded', String(!menu.hidden));
    threeD.setAttribute('aria-expanded', String(!popup.hidden));
    if (target) {
      openPreviewPanel(root, 'settings');
      // 两个入口共用同一组视图卡片。
      target.prepend(views, treeRow);
      refreshTrees();
      views.hidden = threeD.disabled;
      for (const input of views.querySelectorAll('input')) {
        input.checked = input.value === preview3d.mode;
        input.parentElement!.hidden = input.value === 'terrain' && !preview3d.canShowTerrain;
      }
      scale.setAttribute('aria-pressed',String(document.body.classList.contains('with-scale')));
    }
  };
  const item = (key: string, icon: ControlIcon | 'scale', action: () => void) => {
    const b = button('', icon === 'scale' ? mapIcon('scale') : controlIcon(icon), () => { action(); open(null); });
    b.dataset.menuKey = key; menu.append(b); return b;
  };
  const views = optionCards('explore', ['flat', 'buildings', 'terrain'], preview3d.mode, mode => {
    // 先退出导航跟随，避免停止入场动画时取消新的镜头过渡。
    preview3d.onToggle(mode as ViewMode);
    preview3d.setMode(mode as ViewMode, true, CAMERA_TRANSITION_MS);
    open(null);
  });
  views.dataset.simulationLabel = 'view';
  views.onclick = event => {
    if (event.target instanceof HTMLInputElement && event.target.value === preview3d.mode) open(null);
  };
  const treeRow = document.createElement('label');
  treeRow.className = 'preview-layer-row map-trees';
  const treeLabel = document.createElement('span');
  const treeSwitch = document.createElement('input');
  treeSwitch.type = 'checkbox'; treeSwitch.setAttribute('role', 'switch');
  treeSwitch.className = 'preview-layer-switch';
  treeSwitch.onchange = () => trees.toggle();
  treeRow.append(mapIcon('park'), treeLabel, treeSwitch);
  const refreshTrees = () => {
    treeRow.hidden = threeD.disabled || !trees.available();
    treeSwitch.checked = trees.enabled();
  };
  if (window.cmmOpenMap) item('map_open', 'map', window.cmmOpenMap);
  item(quality ? 'map_home' : 'controls_fit', 'zoom-scan', fit);
  if (sizes) {
    const edit = button(text('sizes'), controlIcon('adjustments'), () => { sizes.hidden = false; });
    edit.append(text('sizes')); menu.append(edit, sizes);
  }
  const scale = item('map_scale', 'scale', () => document.body.classList.toggle('with-scale'));
  document.body.classList.toggle('with-scale', !quality);
  item('controls_zoomIn', 'zoom-in', () => map.zoomIn());
  item('controls_zoomOut', 'zoom-out', () => map.zoomOut());
  item('controls_help', 'help', showGuide);
  const translate = () => {
    treeLabel.textContent = text('trees3d');
    compass.setAttribute('aria-label', text('north'));
    trigger.setAttribute('aria-label', text('settings'));
    views.setAttribute('aria-label', i18n.t('simulation_view'));
    for (const caption of views.querySelectorAll<HTMLElement>('[data-simulation-key]')) {
      caption.textContent = i18n.t('simulation_' + caption.dataset.simulationKey);
    }
    for (const b of menu.querySelectorAll<HTMLButtonElement>('[data-menu-key]')) {
      const label = i18n.t(b.dataset.menuKey!);
      b.setAttribute('aria-label', label); b.replaceChildren(b.firstElementChild!, label);
    }
  };
  translate(); i18n.on('languageChanged', translate);
  search.parentElement!.append(trigger, menu); open(null);
  map.on('resize', () => {
    if (!popup.hidden && !threeD.getClientRects().length) open(null);
  });
  root.addEventListener('previewpanelopen', event => {
    if ((event as CustomEvent<PreviewPanel>).detail !== 'settings') open(null);
  });
  const closeMenu = () => {
    if (sizes && !sizes.hidden) sizes.hidden = true;
    else if (!menu.hidden || !popup.hidden) open(null);
    else return false;
    return true;
  };
  document.addEventListener('keydown', e => {
    const opener = popup.hidden ? trigger : threeD;
    if (e.key === 'Escape' && !e.defaultPrevented && closeMenu()) {
      e.preventDefault(); e.stopPropagation(); opener.focus();
    }
  });
  if (window.cmmOpenMap) window.cmmBack = () => {
    if (closeMenu()) return true;
    const notice = document.querySelector<HTMLButtonElement>('.preview-3d-notice:not([hidden]) .preview-3d-notice-close');
    if (!notice) return back();
    notice.click();
    return true;
  };
  // 系统侧滑返回会取消触摸，按下时就收起菜单会让一次返回关闭两层。
  document.addEventListener('pointerup', e => {
    const target = e.target as Node;
    if (!menu.hidden && !menu.contains(target) && !trigger.contains(target)) open(null);
    if (!popup.hidden && !popup.contains(target) && !threeD.contains(target)) open(null);
  }, true);
  return refreshTrees;
}
