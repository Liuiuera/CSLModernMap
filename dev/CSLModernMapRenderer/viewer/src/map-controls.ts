import {mapSwitch, type PreviewControls} from './preview-controls';
import type {Map as MapLibreMap} from 'maplibre-gl';
import {i18n} from './i18n';
import {optionCards} from './map-cards';
import {CAMERA_TRANSITION_MS, type Preview3D, type ViewMode} from './preview-3d';
import {controlIcon} from './control-icons';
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
  setEnabled: (enabled: boolean) => void;
};

export function installMapControls(map: MapLibreMap, preview3d: Preview3D, actions: PreviewControls['actions'],
  quality: PreviewQuality | undefined, apply: (value: PreviewQuality) => void, back: () => boolean,
  trees: TreeToggle) {
  const root = document.querySelector<HTMLElement>('.preview-controls')!;
  const search = root.querySelector<HTMLElement>('.preview-search')!;
  const needle = controlIcon('navigation');
  const diagonal = ['fluent', 'ionicons'].includes(document.documentElement.dataset.iconStyle ?? '');
  const compass = button('', needle, () => map.resetNorth());
  compass.className = 'map-compass map-toolbar-button';
  const orient = () => {
    needle.style.transform = `rotate(${-map.getBearing() - (diagonal ? 45 : 0)}deg)`;
    compass.dataset.active = String(map.getBearing() !== 0);
  };
  map.on('rotate', orient); orient();
  root.append(compass);
  if (quality) {
    document.body.classList.add('map-browsing');
    root.append(document.querySelector('.preview-watermark')!);
  }

  const menu = document.createElement('section');
  const sizes = quality && sizeEditor(quality, apply);
  menu.className = 'map-menu'; menu.id = 'map-menu'; menu.hidden = true;
  const trigger = button('', controlIcon('settings'), () => open(menu.hidden ? menu : null));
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
      placeViewOptions();
      refreshViews();
    }
  };
  const views = optionCards('explore', ['flat', 'buildings', 'terrain'], preview3d.mode, mode => {
    // 先退出导航跟随，避免停止入场动画时取消新的镜头过渡。
    preview3d.onToggle(mode as ViewMode);
    preview3d.setMode(mode as ViewMode, true, CAMERA_TRANSITION_MS);
    closeViewOptions();
  });
  views.dataset.simulationLabel = 'view';
  views.onclick = event => {
    if (event.target instanceof HTMLInputElement && event.target.value === preview3d.mode) closeViewOptions();
  };
  const {row: treeRow, label: treeLabel, input: treeSwitch} = mapSwitch('trees', trees.setEnabled);
  treeRow.classList.add('map-trees');
  const placeViewOptions = () => {
    const target = threeD.getClientRects().length ? popup : menu;
    if (views.parentElement !== target) target.prepend(views, treeRow);
  };
  const closeViewOptions = () => {
    const opener = popup.hidden ? trigger : threeD;
    open(null);
    opener.focus();
  };
  const refreshViews = () => {
    views.hidden = threeD.disabled;
    for (const input of views.querySelectorAll('input')) {
      input.checked = input.value === preview3d.mode;
      input.parentElement!.hidden = input.value === 'terrain' && !preview3d.canShowTerrain;
    }
    treeRow.hidden = threeD.disabled || !trees.available();
    treeSwitch.checked = trees.enabled();
  };
  if (window.cmmOpenMap) {
    const openMap = window.cmmOpenMap;
    const entry = button('', controlIcon('map'), () => { open(null); openMap(); });
    entry.dataset.menuKey = 'map_open';
    menu.append(entry);
  }
  // In the iOS host the original toolbar is already inside the menu.
  const ios = document.documentElement.hasAttribute('data-cmm-ios');
  menu.append(actions.fit);
  menu.addEventListener('click', e => {
    if ((e.target as Element).closest('[data-command]')) open(null);
  });
  if (sizes) {
    const edit = button(text('sizes'), controlIcon('adjustments'), () => { sizes.hidden = false; });
    edit.append(text('sizes')); menu.append(edit, sizes);
  }
  const scale = mapSwitch('scale', checked => document.body.classList.toggle('with-scale', checked));
  scale.input.checked = !quality;
  document.body.classList.toggle('with-scale', scale.input.checked);
  menu.append(scale.row);
  if (!ios) menu.append(actions.zoomIn.menu, actions.zoomOut.menu, actions.help.menu);
  const translate = () => {
    treeLabel.textContent = text('trees3d');
    compass.setAttribute('aria-label', text('north'));
    trigger.setAttribute('aria-label', text('settings'));
    scale.label.textContent = text('scale');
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
    if (!menu.hidden) placeViewOptions();
  });
  root.addEventListener('previewpanelopen', event => {
    const panel = (event as CustomEvent<PreviewPanel>).detail;
    if (panel !== 'settings') open(null);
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
  if (window.cmmOpenMap || document.documentElement.hasAttribute('data-cmm-ios')) window.cmmBack = () => {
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
  return refreshViews;
}
