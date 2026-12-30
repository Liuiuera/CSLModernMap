// 同步预览器的界面外观设置。
// 此模块不依赖地图数据，也不修改场景或主题。
const query = new URLSearchParams(location.search);
const host = query.get('desktopUi');
export function isOfflineEmbedded(): boolean {
  const g = globalThis as any;
  return Boolean(
    g.__CSL_SCENE__ ||
    g.__CSL_CHUNK_SCENE__ ||
    (typeof document !== 'undefined' && document.getElementById('cmm-scene'))
  );
}

const offlineEmbedded = isOfflineEmbedded();
const desktop = (host === '1' || host === 'winui') && !offlineEmbedded;

export function setUiAppearance(appearance: unknown): void {
  if (!desktop) return;
  document.documentElement.dataset.uiAppearance = appearance === 'dark' ? 'dark' : 'light';
}

const platform = (navigator as Navigator & {userAgentData?: {platform: string}}).userAgentData?.platform
  || navigator.platform;
// Android browsers without User-Agent Client Hints may report a Linux platform.
export const isAndroid = /^android$/i.test(platform) || /\bAndroid\b/i.test(navigator.userAgent);
export const isIos = document.documentElement.hasAttribute('data-cmm-ios') || /iPhone|iPad|iPod/.test(navigator.userAgent)
  || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
document.documentElement.dataset.iconStyle = isIos ? 'ionicons' : isAndroid ? 'material'
  : /^mac/i.test(platform) ? 'tabler' : 'fluent';
const interfaceStyle = isIos ? 'ios' : isAndroid ? 'android'
  : /^mac/i.test(platform) ? 'macos' : 'winui';
if (isIos) document.documentElement.dataset.interfaceStyle = 'ios';
else document.documentElement.dataset.interfaceStyle ??= interfaceStyle;
export const appearances = ['auto', 'light', 'dark'] as const;
type Appearance = typeof appearances[number];
const storageKey = 'cmm.appearance';
const scheme = matchMedia('(prefers-color-scheme: dark)');
let preference: Appearance = 'auto';
let onChange: (() => void) | undefined;

export const appearancePreference = () => preference;
export const prefersDark = () => preference === 'auto' ? scheme.matches : preference === 'dark';
function syncAppearance(): void {
  document.documentElement.dataset.uiAppearance = prefersDark() ? 'dark' : 'light';
  onChange?.();
}

export function selectAppearance(value: Appearance): void {
  preference = value;
  try { localStorage.setItem(storageKey, value); } catch { /* Private file viewers may block storage. */ }
  syncAppearance();
}

export function observeMapAppearance(sync: () => void): void {
  onChange = sync;
  sync();
}

if (desktop) setUiAppearance(query.get('uiAppearance'));
else {
  if (offlineEmbedded) {
    try {
      const saved = localStorage.getItem(storageKey);
      if (saved === 'light' || saved === 'dark') preference = saved;
    } catch { /* Use the browser preference for this session. */ }
  }
  syncAppearance();
  scheme.addEventListener('change', () => { if (preference === 'auto') syncAppearance(); });
}
