(() => {
  parent.postMessage({cmmStage: 'skin'}, '*');
  const root = document.documentElement;
  root.dataset.cmmIos = '';
  root.dataset.interfaceStyle = 'ios';
  root.dataset.iconStyle = 'ionicons';
  const openLibrary = () => parent.postMessage('cmm-library', '*');
  window.cmmOpenMap = openLibrary;

  let city = '';
  let iosApi;
  const bind = api => {
    iosApi = api;
    api.enableHome(openLibrary);
    if (city) api.setCity(city);
    parent.postMessage({cmmStage: 'mount'}, '*');
    parent.postMessage('cmm-ready', '*');
  };
  window.__cmmIosReady = bind;
  if (window.__cmmIosApi) bind(window.__cmmIosApi);

  addEventListener('message', e => {
    if (e.source !== parent) return;
    if (e.data?.cmmTheme) {
      city = e.data.city || '';
      iosApi?.setCity(city);
      root.setAttribute('data-solid', '');
      root.toggleAttribute('data-keyboard', e.data.keyboard > 0);
      root.style.setProperty('--keyboard', e.data.keyboard + 'px');
      const sides = ['top', 'right', 'bottom', 'left'];
      e.data.insets?.forEach((n, i) => {
        root.style.setProperty('--safe' + i, n);
        root.style.setProperty('--host-safe-' + sides[i], n);
      });
      return;
    }
    if (e.data === 'cmm-back') {
      const dialog = document.querySelector('dialog[open]');
      if (dialog) { dialog.close(); return; }
      if (window.cmmBack?.()) return;
      openLibrary();
    }
  });
})();
