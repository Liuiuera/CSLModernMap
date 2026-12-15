import type {Map as MapLibreMap} from 'maplibre-gl';
import type {Preview3D} from './preview-3d';
import {controlIcon, type ControlIcon} from './control-icons';
import {readPreviewQuality, type PreviewQuality} from './preview-quality';

declare global { interface Window { cmmBack: () => boolean } }

const sizeRows = [
  ['textPercent', '文字', .5], ['linePercent', '线条', .75], ['iconPercent', '图标', .5],
] as const;

export function savedSizes(base: PreviewQuality): PreviewQuality {
  const overrides = Object.fromEntries(sizeRows.map(([id]) => [id, Number(localStorage.getItem('cmm.'+id) ?? base[id])]));
  return readPreviewQuality(overrides, base);
}

function sizeEditor(quality: PreviewQuality, apply: (value: PreviewQuality) => void) {
  const panel = document.createElement('section');
  panel.className = 'phone-sizes'; panel.hidden = true;
  const title = button('返回地图设置', controlIcon('arrow-back-up'), () => { panel.hidden = true; });
  title.append('内容缩放');
  const header = document.createElement('div');
  header.innerHTML = '<span>内容</span><span>远景</span><span>中景</span><span>近景</span>';
  panel.append(title, header);
  const values = {...quality};
  const reset = document.createElement('button');
  reset.type = 'button'; reset.textContent = '恢复默认';
  const sliders: HTMLInputElement[] = [];
  for (const [key, label, far] of sizeRows) {
    const row = document.createElement('label');
    const input = document.createElement('input');
    input.type = 'range'; input.min = '50'; input.max = '200'; input.step = '5';
    input.setAttribute('aria-label',label + '中景比例'); input.name = key;
    const [name, distant, mid, near] = Array.from({length:4}, () => document.createElement('span'));
    name.textContent = label;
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
      apply({...values}); localStorage.setItem('cmm.'+key, input.value);
    };
    sliders.push(input); row.append(name,distant,mid,near,input); panel.append(row);
  }
  reset.onclick = () => {
    sizeRows.forEach(([key],i) => {
      values[key] = 100; localStorage.removeItem('cmm.'+key);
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

export function phoneIcon(key: keyof typeof glyphs) {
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

// 顶部输入或指引与底部面板之间是地图可用区域。
export function routePadding(map: MapLibreMap, header: HTMLElement, footer: HTMLElement) {
  const frame = map.getContainer().getBoundingClientRect();
  const top = header.getBoundingClientRect().bottom, bottom = footer.getBoundingClientRect().top;
  if (bottom <= top) return null;
  const margin = Math.min((bottom - top) / 4, 48);
  return {top: top - frame.top + margin, bottom: frame.bottom - bottom + margin, left: 48, right: 48};
}

export function installPhoneControls(map: MapLibreMap, view: Preview3D, fit: () => void,
  quality: PreviewQuality, apply: (value: PreviewQuality) => void, back: () => boolean) {
  const root = document.querySelector<HTMLElement>('.preview-controls')!;
  const search = root.querySelector<HTMLElement>('.preview-search')!;
  const compass = document.createElement('button');
  compass.className = 'phone-compass'; compass.type = 'button'; compass.setAttribute('aria-label','恢复正北');
  compass.innerHTML = '<svg viewBox="0 0 32 32" aria-hidden="true"><path d="M16 1 22 16H10Z" fill="#e44442"/><path d="M16 31 10 16H22Z" fill="#687889"/><circle cx="16" cy="16" r="2.5" fill="white"/></svg>';
  compass.onclick = () => map.resetNorth();
  const orient = () => { compass.querySelector('svg')!.style.transform = 'rotate('+(-map.getBearing())+'deg)'; };
  map.on('rotate', orient); orient();
  root.append(compass, document.querySelector('.preview-watermark')!);

  const menu = document.createElement('section');
  const sizes = sizeEditor(quality, apply);
  menu.className = 'phone-menu'; menu.id = 'phone-menu'; menu.hidden = true;
  const trigger = button('地图设置', phoneIcon('settings'), () => open(menu.hidden));
  trigger.className = 'phone-settings'; trigger.setAttribute('aria-controls',menu.id);
  const open = (show: boolean) => {
    menu.hidden = !show;
    sizes.hidden = true;
    trigger.setAttribute('aria-expanded',String(show));
    if (show) {
      scene.setAttribute('aria-pressed', String(view.enabled));
      scale.setAttribute('aria-pressed',String(document.body.classList.contains('with-scale')));
    }
  };
  const item = (title: string, icon: ControlIcon | 'scale', action: () => void) => {
    const b = button(title, icon === 'scale' ? phoneIcon('scale') : controlIcon(icon), () => { action(); open(false); });
    b.append(title); menu.append(b); return b;
  };
  item('打开地图', 'map', () => location.assign('https://appassets.androidplatform.net/import'));
  item('回到初始视角', 'zoom-scan', fit);
  const sizeButton = button('内容缩放',controlIcon('adjustments'), () => { sizes.hidden = false; });
  sizeButton.append('内容缩放'); menu.append(sizeButton,sizes);
  const scene = item('3D 视图','3d-cube-sphere', () => view.setEnabled(!view.enabled, true, 400));
  const scale = item('比例尺', 'scale', () => document.body.classList.toggle('with-scale'));
  item('放大', 'zoom-in', () => map.zoomIn());
  item('缩小', 'zoom-out', () => map.zoomOut());
  search.parentElement!.append(trigger, menu); open(false);
  window.cmmBack = () => {
    if (!sizes.hidden) sizes.hidden = true;
    else if (!menu.hidden) open(false);
    else {
      const notice = document.querySelector<HTMLButtonElement>('.preview-3d-notice:not([hidden]) .preview-3d-notice-close');
      if (!notice) return back();
      notice.click();
    }
    return true;
  };
  // 系统侧滑返回会取消触摸，按下时就收起菜单会让一次返回关闭两层。
  document.addEventListener('pointerup', e => {
    if (!menu.hidden && !menu.contains(e.target as Node) && !trigger.contains(e.target as Node)) open(false);
  }, true);
}
