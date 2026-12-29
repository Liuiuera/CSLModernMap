// This module runs only inside the lab iframe, before the exported Viewer starts.
const query = new URLSearchParams(location.search);
const style = query.get('style');
const sample = query.get('sample');
const lab = parent.viewerLab;
const root = document.documentElement;
const status = document.querySelector('#status');
const report = (message) => lab.report(document, message);
const platform = {
  win: 'Win32', mac: 'MacIntel', iphone: 'iPhone', ipad: 'iPad',
  android: 'Android', app: 'Android', ios: 'iPhone',
}[style];
const touch = platform && !['win', 'mac'].includes(style);
const nativeMedia = window.matchMedia.bind(window);

function simulateBrowser() {
  if (platform) {
    Object.defineProperties(navigator, {
      platform: {value: platform},
      userAgentData: {value: {platform}},
      userAgent: {value: 'Mozilla/5.0 (' + platform + ') AppleWebKit/537.36'},
      maxTouchPoints: {value: touch ? 5 : 0},
    });
  }
  if (style === 'app') window.cmmOpenMap = () => lab.library();

  const system = parent.matchMedia('(prefers-color-scheme: dark)');
  const scheme = new EventTarget();
  scheme.media = system.media;
  window.labUpdate = () => {
    const {color, insets, city} = lab.preferences();
    const dark = color === 'system' ? system.matches : color === 'dark';
    if (scheme.matches !== dark) {
      scheme.matches = dark;
      scheme.dispatchEvent(new MediaQueryListEvent('change', {media: scheme.media, matches: dark}));
    }
    ['top', 'right', 'bottom', 'left'].forEach((side, i) =>
      root.style.setProperty('--lab-' + side, insets[i]));
    if (style === 'ios') lab.sendInsets(city, insets);
  };
  window.matchMedia = media => {
    if (/^\(prefers-color-scheme:\s*dark\)$/.test(media)) return scheme;
    if (platform && /^\(pointer:\s*coarse\)$/.test(media))
      return nativeMedia(touch ? '(min-width:0px)' : '(max-width:0px)');
    return nativeMedia(media);
  };
  window.labUpdate();
}

async function read(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error(await response.text());
  return response;
}

async function start() {
  simulateBrowser();
  if (style === 'ios') await import('/skin.js');
  [window.__CSL_SCENE__, window.__CSL_SCENE_WORKER_SRC__] = await Promise.all([
    sample === 'local' ? JSON.parse(lab.localScene) : read('/scene/' + sample).then(r => r.json()),
    read('/assets/maplibre-gl-csp-worker.js').then(r => r.text()),
  ]);
  if (!window.__CSL_SCENE__?.manifest || !window.__CSL_SCENE__.embedded)
    throw new Error('缺少离线地图数据，请选择 CMM 导出的 HTML 地图。');
  await import(document.querySelector('script[data-viewer]').dataset.viewer);
  const ready = new MutationObserver(() => {
    if (!document.querySelector('.map-settings')) return;
    ready.disconnect();
    report('');
  });
  if (document.querySelector('.map-settings')) report('');
  else ready.observe(document.body, {subtree: true, childList: true});
  new MutationObserver(() => lab.appearance(document)).observe(root, {
    attributes: true, attributeFilter: ['data-ui-appearance'],
  });
  document.addEventListener('change', () => lab.appearance(document));
}

new MutationObserver(() => {
  if (!status.hidden && status.textContent) report(status.textContent);
}).observe(status, {attributes: true, childList: true});
start().catch(error => report(error.message));
