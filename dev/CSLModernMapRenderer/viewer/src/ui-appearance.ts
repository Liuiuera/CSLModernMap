// 同步预览器的界面外观设置。
// 此模块不依赖地图数据，也不修改场景或主题。
const query = new URLSearchParams(location.search);
const desktop = query.get('desktopUi') === '1' && !(globalThis as any).__CSL_SCENE__;

export function setUiAppearance(appearance: unknown): void {
  if (!desktop || (globalThis as any).__CSL_SCENE__) return;
  document.documentElement.dataset.uiAppearance = appearance === 'dark' ? 'dark' : 'light';
}

export type InterfaceStyle = 'macos' | 'winui';
const styleKey = 'cslmodernmap-interface-style';
// 桌面预览服务每次启动的端口可能不同，回环主机的 Cookie 可跨端口保留选择。
const loopbackPreview = desktop && ['127.0.0.1', 'localhost'].includes(location.hostname);

function platformStyle(): InterfaceStyle {
  const platform = (navigator as Navigator & {userAgentData?: {platform: string}}).userAgentData?.platform
    || navigator.platform;
  return /^(mac|iphone|ipad|ipod)/i.test(platform) ? 'macos' : 'winui';
}

function readStyle(): InterfaceStyle {
  try {
    const saved = loopbackPreview
      ? document.cookie.split('; ').find(item => item.startsWith(styleKey + '='))?.slice(styleKey.length + 1)
      : localStorage.getItem(styleKey);
    if (saved === 'macos' || saved === 'winui') return saved;
  } catch (error) {
    if (!(error instanceof DOMException && error.name === 'SecurityError')) throw error;
  }
  return platformStyle();
}

export function selectInterfaceStyle(style: InterfaceStyle): void {
  document.documentElement.dataset.interfaceStyle = style;
  try {
    if (loopbackPreview) document.cookie = `${styleKey}=${style}; Path=/; Max-Age=31536000; SameSite=Strict`;
    else localStorage.setItem(styleKey, style);
  } catch (error) {
    // 禁止存储的离线浏览会话仍可即时切换外观。
    if (!(error instanceof DOMException && ['SecurityError', 'QuotaExceededError'].includes(error.name))) throw error;
  }
}

document.documentElement.dataset.interfaceStyle = readStyle();
if (desktop) setUiAppearance(query.get('uiAppearance'));
else {
  const scheme = matchMedia('(prefers-color-scheme: dark)');
  const syncScheme = () => { document.documentElement.dataset.uiAppearance = scheme.matches ? 'dark' : 'light'; };
  syncScheme();
  scheme.addEventListener('change', syncScheme);
}
