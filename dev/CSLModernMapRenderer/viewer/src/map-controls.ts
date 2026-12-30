import {mapSwitch, type PreviewControls} from './preview-controls';
import type {Map as MapLibreMap} from 'maplibre-gl';
import {i18n} from './i18n';
import {appearances, appearancePreference, isIos, selectAppearance} from './ui-appearance';
import {optionCards} from './map-cards';
import {CAMERA_TRANSITION_MS, type Preview3D, type ViewMode} from './preview-3d';
import {controlIcon, type ControlIcon} from './control-icons';
import {previewQualityForPreset, previewQualityPreset, previewQualityPresets,
  readPreviewQuality, type PreviewQuality, type PreviewQualityPreset} from './preview-quality';
import {installIosMaps, type IosMapsController} from './ios-maps';

declare global {
  interface Window {
    cmmOpenMap?: () => void;
    cmmBack?: () => boolean;
    __cmmMapSizes?: MapSizes;
    __cmmIosReady?: (api: {setCity: (name: string) => void; enableHome: (open: () => void) => void}) => void;
    __cmmIosApi?: {setCity: (name: string) => void; enableHome: (open: () => void) => void};
  }
}

const text = (key: string) => i18n.t('map_' + key);

const sizeRows = [
  ['textPercent', 'text', .5], ['linePercent', 'lines', .75], ['iconPercent', 'icons', .5],
] as const;
type MapSizes = Partial<Record<typeof sizeRows[number][0], number | null>>;

export function savedSizes(base: PreviewQuality): PreviewQuality {
  if (window.__cmmMapSizes) return readPreviewQuality(window.__cmmMapSizes, base);
  if (!window.cmmOpenMap) return base;
  const overrides = Object.fromEntries(sizeRows.map(([id]) => [id, Number(localStorage.getItem('cmm.'+id) ?? base[id])]));
  return readPreviewQuality(overrides, base);
}

function saveSizes(changes: MapSizes) {
  if (window.__cmmMapSizes) {
    parent.postMessage({cmmMapSizes: changes}, '*');
  } else if (window.cmmOpenMap) {
    for (const [key, value] of Object.entries(changes)) {
      if (value === null) localStorage.removeItem('cmm.' + key);
      else localStorage.setItem('cmm.' + key, String(value));
    }
  }
}

function compassIcon(): SVGSVGElement {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.classList.add('preview-icon', 'map-compass-dial');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.innerHTML =
    '<path class="map-compass-north" d="M12 1.8 14.8 8.4 12 7.2 9.2 8.4Z"/>' +
    '<path class="map-compass-south" d="M12 22.2 14.4 17.6 12 18.6 9.6 17.6Z"/>' +
    '<text class="map-compass-n" x="12" y="15.1" text-anchor="middle">N</text>';
  return svg;
}

function sizeEditor(quality: PreviewQuality, apply: (value: Partial<PreviewQuality>) => void, back: () => void) {
  const panel = document.createElement('section');
  panel.className = 'map-sizes'; panel.hidden = true;
  const title = button(i18n.t('controls_back'), controlIcon('arrow-back-up'), back);
  title.className = 'map-submenu-back';
  const titleLabel = document.createElement('span');
  title.append(titleLabel);
  const header = document.createElement('div');
  const headerCells = (['content', 'far', 'medium', 'near'] as const).map(key => {
    const cell = document.createElement('span'); cell.dataset.sizeHeader = key; header.append(cell); return cell;
  });
  panel.append(title, header);
  const {textPercent, linePercent, iconPercent} = quality;
  const values = {textPercent, linePercent, iconPercent};
  const reset = document.createElement('button');
  reset.type = 'button'; reset.className = 'map-sizes-reset';
  const sliders: Array<{input: HTMLInputElement; name: HTMLElement; label: string}> = [];
  for (const [key, label, far] of sizeRows) {
    const row = document.createElement('label');
    const input = document.createElement('input');
    input.type = 'range'; input.min = '50'; input.max = '200'; input.step = '5';
    input.name = key;
    const [name, distant, mid, near] = Array.from({length: 4}, () => document.createElement('span'));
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
      apply({...values});
      saveSizes({[key]: values[key]});
    };
    sliders.push({input, name, label}); row.append(name, distant, mid, near, input); panel.append(row);
  }
  reset.onclick = () => {
    sizeRows.forEach(([key], i) => {
      values[key] = 100;
      sliders[i].input.value = '100'; sliders[i].input.dispatchEvent(new Event('input'));
    });
    apply({...values});
    saveSizes(Object.fromEntries(sizeRows.map(([key]) => [key, null])));
  };
  panel.append(reset);
  const translate = () => {
    title.setAttribute('aria-label', i18n.t('controls_back'));
    titleLabel.textContent = text('sizes');
    for (const cell of headerCells) cell.textContent = text(cell.dataset.sizeHeader!);
    for (const {input, name, label} of sliders) {
      name.textContent = text(label);
      input.setAttribute('aria-label', text(label) + ' · ' + text('medium'));
    }
    reset.textContent = text('reset');
  };
  translate();
  return {panel, translate};
}

function button(label: string, icon: SVGSVGElement, action: () => void) {
  const b = document.createElement('button');
  b.type = 'button'; b.setAttribute('aria-label', label); b.onclick = action; b.append(icon);
  return b;
}

const appearanceIcons: Record<'auto' | 'light' | 'dark', ControlIcon> = {
  auto: 'monitor',
  light: 'sun',
  dark: 'moon',
};

function appearanceCards(initial: string, change: (key: 'auto' | 'light' | 'dark') => void) {
  const cards = optionCards('appearance', appearances, initial, change);
  for (const label of cards.querySelectorAll('label')) {
    const input = label.querySelector<HTMLInputElement>('input')!;
    label.prepend(controlIcon(appearanceIcons[input.value as 'auto' | 'light' | 'dark']));
  }
  return cards;
}

function qualityControls(initial: PreviewQuality, apply: (value: Partial<PreviewQuality>) => void, back: () => void) {
  const section = document.createElement('section'); section.className = 'map-quality'; section.hidden = true;
  const backBtn = button(i18n.t('controls_back'), controlIcon('arrow-back-up'), back);
  backBtn.className = 'map-submenu-back';
  const backTitle = document.createElement('span');
  backBtn.append(backTitle);
  section.append(backBtn);

  const options = new Map<PreviewQualityPreset, {control: HTMLButtonElement; title: HTMLElement; desc: HTMLElement}>();
  let current = {...initial};
  const render = () => {
    const active = previewQualityPreset(current);
    for (const [preset, {control}] of options) control.setAttribute('aria-pressed', String(active === preset));
  };
  for (const preset of previewQualityPresets) {
    const control = document.createElement('button');
    control.type = 'button';
    control.className = 'map-quality-option';
    control.dataset.qualityPreset = preset;
    const textWrap = document.createElement('span');
    textWrap.className = 'map-quality-text';
    const title = document.createElement('strong');
    const desc = document.createElement('small');
    textWrap.append(title, desc);
    const check = controlIcon('check');
    check.classList.add('map-quality-check');
    control.append(textWrap, check);
    control.onclick = () => {
      current = previewQualityForPreset(preset);
      const {pixelScale, lineDetail, polygonDetail} = current;
      apply({pixelScale, lineDetail, polygonDetail});
      render();
    };
    options.set(preset, {control, title, desc});
    section.append(control);
  }
  const translate = () => {
    backBtn.setAttribute('aria-label', i18n.t('controls_back'));
    backTitle.textContent = text('quality');
    for (const [preset, {control, title, desc}] of options) {
      const label = text('quality_' + preset);
      title.textContent = label;
      desc.textContent = text('quality_' + preset + 'Help');
      control.setAttribute('aria-label', label);
    }
  };
  translate(); render();
  return {section, translate};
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

export function installMapControls(map: MapLibreMap, preview3d: Preview3D, controls: PreviewControls,
  quality: PreviewQuality | undefined, apply: (value: Partial<PreviewQuality>) => void, back: () => boolean,
  trees: TreeToggle) {
  const {actions} = controls;
  const root = document.querySelector<HTMLElement>('.preview-controls')!;
  const search = root.querySelector<HTMLElement>('.preview-search')!;
  const dial = compassIcon();
  const compass = button('', dial, () => map.resetNorth({duration: 300}));
  compass.className = 'map-compass map-toolbar-button';
  const orient = () => {
    const bearing = map.getBearing();
    dial.style.transform = `rotate(${-bearing}deg)`;
    compass.dataset.active = String(Math.abs(bearing) > .5);
  };
  map.on('rotate', orient); orient();
  root.append(compass);
  if (quality) {
    document.body.classList.add('map-browsing');
    root.append(document.querySelector('.preview-watermark')!);
  }

  const menu = document.createElement('section');
  menu.className = 'map-menu'; menu.id = 'map-menu';
  const supportsPopover = typeof menu.showPopover === 'function';
  if (supportsPopover) menu.popover = 'manual';
  else menu.hidden = true;
  const isMenuOpen = () => supportsPopover ? menu.matches(':popover-open') : !menu.hidden;
  const trigger = button('', controlIcon('settings'), () => open(!isMenuOpen()));
  trigger.className = 'map-settings'; trigger.setAttribute('aria-controls', menu.id);

  const positionMenu = () => {
    if (!isMenuOpen()) return;
    const anchor = trigger.closest<HTMLElement>('.ios-tools') ?? trigger;
    const rect = anchor.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const cs = getComputedStyle(document.documentElement);
    const padTop = Math.max(8, parseFloat(cs.getPropertyValue('--safe-top')) || 8);
    const padRight = Math.max(8, parseFloat(cs.getPropertyValue('--safe-right')) || 8);
    const padBottom = Math.max(8, parseFloat(cs.getPropertyValue('--safe-bottom')) || 8);
    const padLeft = Math.max(8, parseFloat(cs.getPropertyValue('--safe-left')) || 8);
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const gap = 8;
    const menuWidth = Math.min(vw - padLeft - padRight, Math.max(menu.offsetWidth || 0, 272));
    const desiredHeight = Math.min(440, Math.max(240, menu.scrollHeight || 300));
    const spaceBelow = vh - rect.bottom - gap - padBottom;
    const spaceAbove = rect.top - gap - padTop;
    const maxVertical = Math.max(spaceBelow, spaceAbove);
    const canPlaceLeft = rect.left - padLeft - gap >= menuWidth;
    const availFullHeight = vh - padTop - padBottom;

    menu.style.left = 'auto';
    if (maxVertical < desiredHeight && canPlaceLeft && availFullHeight > maxVertical + 48) {
      // Short landscape: open directly beside the Settings/tools bar instead of squashing vertically.
      const right = Math.max(padRight, vw - rect.left + gap);
      const top = Math.max(padTop, Math.min(rect.top, vh - padBottom - Math.min(desiredHeight, availFullHeight)));
      menu.dataset.placement = 'left';
      menu.style.right = `${Math.round(right)}px`;
      menu.style.top = `${Math.round(top)}px`;
      menu.style.bottom = 'auto';
      menu.style.maxHeight = `${Math.max(160, Math.floor(vh - top - padBottom))}px`;
      return;
    }

    const openUp = spaceBelow < desiredHeight && spaceAbove > spaceBelow;
    const maxRight = Math.max(padRight, vw - padLeft - menuWidth);
    const right = Math.max(padRight, Math.min(maxRight, vw - rect.right));
    menu.dataset.placement = openUp ? 'up' : 'down';
    menu.style.right = `${Math.round(right)}px`;
    if (openUp) {
      menu.style.top = 'auto';
      menu.style.bottom = `${Math.round(vh - rect.top + gap)}px`;
      menu.style.maxHeight = `${Math.max(140, Math.floor(spaceAbove))}px`;
    } else {
      menu.style.bottom = 'auto';
      menu.style.top = `${Math.round(rect.bottom + gap)}px`;
      menu.style.maxHeight = `${Math.max(140, Math.floor(spaceBelow))}px`;
    }
  };

  const open = (visible: boolean) => {
    if (sizes) sizes.panel.hidden = true;
    if (qualityMenu) qualityMenu.section.hidden = true;
    if (visible) {
      if (supportsPopover) {
        if (!menu.matches(':popover-open')) menu.showPopover();
      } else {
        menu.hidden = false;
      }
      trigger.setAttribute('aria-expanded', 'true');
      openPreviewPanel(root, 'settings');
      positionMenu();
      requestAnimationFrame(positionMenu);
    } else {
      if (supportsPopover) {
        if (menu.matches(':popover-open')) menu.hidePopover();
      } else {
        menu.hidden = true;
      }
      trigger.setAttribute('aria-expanded', 'false');
    }
  };

  const appearance = appearanceCards(appearancePreference(), selectAppearance);
  const appearanceTitle = document.createElement('h3');
  appearanceTitle.id = 'map-appearance-title';
  appearance.setAttribute('aria-labelledby', appearanceTitle.id);
  if (quality) menu.append(appearanceTitle, appearance);

  const sizes = quality && sizeEditor(quality, apply, () => {
    sizes!.panel.hidden = true;
    positionMenu();
  });
  const qualityMenu = quality && qualityControls(quality, apply, () => {
    qualityMenu!.section.hidden = true;
    positionMenu();
  });

  if (qualityMenu) {
    const entry = button(text('quality'), controlIcon('adjustments'), () => {
      if (sizes) sizes.panel.hidden = true;
      qualityMenu.section.hidden = false;
      positionMenu();
    });
    entry.dataset.menuKey = 'map_quality';
    entry.classList.add('map-menu-subentry');
    menu.append(entry);
  }
  if (sizes) {
    const entry = button(text('sizes'), controlIcon('typography'), () => {
      if (qualityMenu) qualityMenu.section.hidden = true;
      sizes.panel.hidden = false;
      positionMenu();
    });
    entry.dataset.menuKey = 'map_sizes';
    entry.classList.add('map-menu-subentry');
    menu.append(entry);
  }

  const scale = mapSwitch('scale', checked => document.body.classList.toggle('with-scale', checked));
  scale.input.checked = !quality;
  document.body.classList.toggle('with-scale', scale.input.checked);
  menu.append(scale.row);

  menu.append(actions.fit, actions.help.menu);
  if (qualityMenu) menu.append(qualityMenu.section);
  if (sizes) menu.append(sizes.panel);

  let cmmHomeEntry: HTMLButtonElement | undefined;
  let translated = false;
  const ensureCmmHome = (openHome: () => void) => {
    if (cmmHomeEntry) return;
    cmmHomeEntry = button('', controlIcon('menu'), () => { open(false); openHome(); });
    cmmHomeEntry.dataset.menuKey = 'map_cmmHome';
    cmmHomeEntry.classList.add('map-cmm-home');
    const anchor = qualityMenu?.section.parentElement === menu ? qualityMenu.section
      : sizes?.panel.parentElement === menu ? sizes.panel : null;
    menu.insertBefore(cmmHomeEntry, anchor);
    if (translated) translate();
  };

  const views = optionCards('explore', ['flat', 'buildings', 'terrain'], preview3d.mode, mode => {
    // 先退出导航跟随，避免停止入场动画时取消新的镜头过渡。
    preview3d.onToggle(mode as ViewMode);
    preview3d.setMode(mode as ViewMode, true, CAMERA_TRANSITION_MS);
  });
  views.dataset.simulationLabel = 'view';
  const {row: treeRow, label: treeLabel, input: treeSwitch} = mapSwitch('trees', trees.setEnabled);
  treeRow.classList.add('map-trees');
  controls.installViewOptions(menu, views, treeRow);
  const refreshViews = () => {
    views.hidden = !preview3d.canChooseView;
    for (const input of views.querySelectorAll('input')) {
      input.checked = input.value === preview3d.mode;
      input.parentElement!.hidden = input.value === 'terrain' && !preview3d.canShowTerrain;
    }
    treeRow.hidden = views.hidden || !trees.available();
    treeSwitch.checked = trees.enabled();
  };

  menu.addEventListener('click', e => {
    if ((e.target as Element).closest('[data-command]')) open(false);
  });

  const translate = () => {
    appearanceTitle.textContent = text('appearance');
    for (const caption of appearance.querySelectorAll<HTMLElement>('[data-simulation-key]')) {
      caption.textContent = text(caption.dataset.simulationKey!);
    }
    treeLabel.textContent = text('trees3d');
    compass.setAttribute('aria-label', text('north'));
    compass.title = text('north');
    trigger.setAttribute('aria-label', text('settings'));
    trigger.title = text('settings');
    scale.label.textContent = text('scale');
    views.setAttribute('aria-label', i18n.t('simulation_view'));
    for (const caption of views.querySelectorAll<HTMLElement>('[data-simulation-key]')) {
      caption.textContent = i18n.t('simulation_' + caption.dataset.simulationKey);
    }
    for (const b of menu.querySelectorAll<HTMLButtonElement>('[data-menu-key]')) {
      const label = i18n.t(b.dataset.menuKey!);
      b.setAttribute('aria-label', label);
      b.replaceChildren(b.firstElementChild!, label);
    }
    qualityMenu?.translate();
    sizes?.translate();
  };
  if (window.cmmOpenMap) ensureCmmHome(window.cmmOpenMap);
  translated = true;
  translate(); i18n.on('languageChanged', translate);
  search.parentElement!.append(trigger, menu); open(false);

  let iosController: IosMapsController | undefined;
  if (isIos && quality) {
    iosController = installIosMaps(root, compass, trigger, () => positionMenu());
    const api = {
      setCity: (name: string) => iosController!.setCity(name),
      enableHome: (openHome: () => void) => ensureCmmHome(openHome),
    };
    window.__cmmIosApi = api;
    window.__cmmIosReady?.(api);
  }

  window.addEventListener('resize', positionMenu);
  preview3d.onOptionsChanged = refreshViews;
  refreshViews();
  root.addEventListener('previewpanelopen', event => {
    const panel = (event as CustomEvent<PreviewPanel>).detail;
    if (panel !== 'settings') open(false);
  });
  const closeMenu = () => {
    if (sizes && !sizes.panel.hidden) { sizes.panel.hidden = true; positionMenu(); }
    else if (qualityMenu && !qualityMenu.section.hidden) { qualityMenu.section.hidden = true; positionMenu(); }
    else if (isMenuOpen()) open(false);
    else return false;
    return true;
  };
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && !e.defaultPrevented && closeMenu()) {
      e.preventDefault(); e.stopPropagation(); trigger.focus();
    }
  });
  if (window.cmmOpenMap || isIos) window.cmmBack = () => {
    if (closeMenu()) return true;
    const notice = document.querySelector<HTMLButtonElement>('.preview-3d-notice:not([hidden]) .preview-3d-notice-close');
    if (notice) { notice.click(); return true; }
    if (back()) return true;
    if (iosController?.collapseSearch()) return true;
    return false;
  };
  // 系统侧滑返回会取消触摸，按下时就收起菜单会让一次返回关闭两层。
  document.addEventListener('pointerup', e => {
    const target = e.target as Node;
    if (isMenuOpen() && !menu.contains(target) && !trigger.contains(target)) open(false);
  }, true);
  return refreshViews;
}
