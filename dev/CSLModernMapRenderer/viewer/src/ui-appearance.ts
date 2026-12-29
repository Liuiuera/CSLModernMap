// 同步预览器的界面外观设置。
// 此模块不依赖地图数据，也不修改场景或主题。
const query = new URLSearchParams(location.search);
const host = query.get('desktopUi');
const desktop = (host === '1' || host === 'winui') && !(globalThis as any).__CSL_SCENE__;

export function setUiAppearance(appearance: unknown): void {
  if (!desktop) return;
  document.documentElement.dataset.uiAppearance = appearance === 'dark' ? 'dark' : 'light';
}

const platform = (navigator as Navigator & {userAgentData?: {platform: string}}).userAgentData?.platform
  || navigator.platform;
// Android browsers without User-Agent Client Hints may report a Linux platform.
const android = /^android$/i.test(platform) || /\bAndroid\b/i.test(navigator.userAgent);
const ios = document.documentElement.hasAttribute('data-cmm-ios') || /iPhone|iPad|iPod/.test(navigator.userAgent)
  || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
document.documentElement.dataset.iconStyle = ios ? 'ionicons' : android ? 'material'
  : /^mac/i.test(platform) ? 'tabler' : 'fluent';
const interfaceStyle = android ? 'android'
  : ios || /^mac/i.test(platform) ? 'macos' : 'winui';
document.documentElement.dataset.interfaceStyle ??= interfaceStyle;
if (desktop) setUiAppearance(query.get('uiAppearance'));
else {
  const scheme = matchMedia('(prefers-color-scheme: dark)');
  const syncScheme = () => { document.documentElement.dataset.uiAppearance = scheme.matches ? 'dark' : 'light'; };
  syncScheme();
  scheme.addEventListener('change', syncScheme);
}
