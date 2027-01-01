'use strict';
const $ = selector => document.querySelector(selector);
const body = document.body;
let frame = $('iframe');
const apple = /iPhone|iPad|iPod/.test(navigator.userAgent) ||
  (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
const standalone = navigator.standalone === true || matchMedia('(display-mode: standalone)').matches;
const installing = location.pathname === '/install' && !standalone;
const catalogs = '{{phone-text}}';
const language = (navigator.languages || [navigator.language]).map(language => {
  const tag = language.toLowerCase();
  if (/^zh(?:-|$)/.test(tag)) return /(?:^|-)(?:hant|tw|hk|mo)(?:-|$)/.test(tag) ? 'zh-TW' : 'zh-CN';
  return Object.keys(catalogs).find(code => code.toLowerCase().split('-')[0] === tag.split('-')[0]);
}).find(Boolean) || 'en';
const messages = catalogs[language];
function t(key, values) {
  const text = messages[key];
  return values ? text.replace(/\{(\w+)\}/g, (_, name) => values[name]) : text;
}
document.documentElement.lang = language;
for (const element of document.querySelectorAll('[data-i18n]'))
  element.textContent = t(element.dataset.i18n);
for (const element of document.querySelectorAll('[data-i18n-aria-label]'))
  element.setAttribute('aria-label', t(element.dataset.i18nAriaLabel));
for (const element of document.querySelectorAll('[data-i18n-title]'))
  element.title = t(element.dataset.i18nTitle);
const notes = '{{release-notes}}';
const releaseNotes = notes[language.startsWith('zh') ? 'zh' : 'en'];
if (releaseNotes) {
  $('#aboutNotes').hidden = false;
  $('#aboutNotes p').textContent = releaseNotes;
}
const number = new Intl.NumberFormat(language);
const decimal = new Intl.NumberFormat(language, {minimumFractionDigits:1, maximumFractionDigits:1});
const mb = n => decimal.format(n / 1048576) + ' MB';
const timeFormat = new Intl.DateTimeFormat(language, {
  year:'numeric', month:'numeric', day:'numeric', hour:'2-digit', minute:'2-digit', hour12:false
});
function cityStats({population, buildings}) {
  const items = [];
  if (Number.isSafeInteger(population) && population >= 0) items.push(t('ios.phone.population', {count:number.format(population)}));
  if (Number.isSafeInteger(buildings) && buildings >= 0) items.push(t('ios.phone.buildings', {count:number.format(buildings)}));
  return items.join(' · ');
}

function cachedCityStats(metadata) {
  if (Array.isArray(metadata)) return cityStats({population:metadata[0], buildings:metadata[1]});
  // Older cache keys contain the counts formatted in Simplified Chinese.
  if (!metadata) return '';
  const legacy = /^(?:人口 ([\d,]+))?(?: · )?(?:建筑 ([\d,]+))?$/.exec(metadata);
  if (!legacy) return metadata;
  const [, population, buildings] = legacy.map(value => value?.replaceAll(',', ''));
  return cityStats({population:Number(population), buildings:Number(buildings)});
}
// Cancel browser zoom, leaving one-finger scrolling and the map's own
// touch handlers in the separate viewer document intact.
function lockPageZoom() {
  for (const type of ['gesturestart','gesturechange','touchmove']) {
    document.addEventListener(type, e => {
      if (e.cancelable && (!e.touches || e.touches.length > 1)) e.preventDefault();
    }, {passive:false});
  }
}
lockPageZoom();

async function info(outerSignal) {
  const controller = new AbortController();
  const abort = () => controller.abort();
  if (outerSignal) {
    if (outerSignal.aborted) throw new DOMException('Aborted', 'AbortError');
    outerSignal.addEventListener('abort', abort, {once:true});
  }
  const timer = setTimeout(abort, 4000);
  try {
    const response = await fetch('/info', {cache:'no-store', redirect:'error', signal:controller.signal});
    if (!response.ok) throw new Error(t('ios.phone.computer_error'));
    return await response.json();
  } finally {
    clearTimeout(timer);
    outerSignal?.removeEventListener('abort', abort);
  }
}

function welcome(manualAndroid = false) {
  $('#welcome').hidden = false;
  function platform(name) {
    for (const id of ['embedded','android','platform']) $('#' + id).hidden = name !== id;
  }
  function appleGuide() {
    history.replaceState(null, '', '/');
    // /install is never cached. Refresh the actual Home Screen URL while
    // the computer is reachable. Offline reuse still depends on the browser.
    fetch('/', {cache:'reload'}).catch(() => {});
    $('#welcome').hidden = true;
    $('main').hidden = false;
    $('#installation').showModal();
  }
  async function android() {
    platform('android');
    try {
      const {apkSize} = await info();
      if (!apkSize) {
        $('#version').textContent = t('ios.phone.apk_unavailable');
        return;
      }
      $('#version').textContent = t('ios.phone.apk_info', {size:mb(apkSize)});
      $('#apk').hidden = false;
      $('#apk').click();
    } catch { $('#version').textContent = t('ios.phone.apk_error'); }
  }
  $('#switchApple').onclick = $('#chooseApple').onclick = appleGuide;
  $('#chooseAndroid').onclick = android;
  if (manualAndroid) android();
  else if (/MicroMessenger|QQ\/|Weibo|DingTalk|AlipayClient|FBAN|Instagram|; wv\)/i.test(navigator.userAgent)) {
    platform('embedded');
    $('#url').value = location.href;
    $('#copyUrl').onclick = () => {
      $('#url').select();
      $('#copyUrl').textContent = document.execCommand('copy') ? t('ios.phone.copied') : t('ios.phone.copy_address_fallback');
    };
  } else if (apple) appleGuide();
  else if (/Android/i.test(navigator.userAgent)) android();
  else platform('platform');
}
$('main').hidden = installing;
startApp();
if (installing) welcome();

function startApp() {
for (const b of document.querySelectorAll('[data-open]')) {
  b.onclick = () => {
    document.getElementById(b.dataset.open).showModal();
  };
}
for (const b of document.querySelectorAll('.close')) b.onclick = () => b.closest('dialog').close();
if (!standalone) {
  $('#installApp').hidden = !apple;
  $('#switchAndroid').onclick = () => {
    $('#installation').close();
    $('main').hidden = true;
    welcome(true);
  };
  $('#installApp').onclick = () => $('#installation').showModal();
}

const skin = '{{viewer}}';
// This runs inside the opaque sandbox, ahead of any export script. Only emit
// fixed milestones and error categories. Never relay stack, URL or map text.
function monitorViewer(mapSizes) {
  window.__cmmMapSizes = mapSizes;
  const sent = new Set();
  const mark = code => {
    if (sent.has(code)) return;
    sent.add(code);
    parent.postMessage({cmmStage:code}, '*');
  };
  // Listen to the existing CMM presentation events when this is an ordinary
  // web document. Never override a real native message handler.
  try {
    const listener = {postMessage(event) {
      if (event?.type === 'sceneLoaded') {
        mark('applied');
        const perf = event.performance;
        if (perf?.completion === 'idle') mark('presented');
      }
      if (event?.type === 'scenePresentationReady') mark('presented');
      if (event?.type === 'renderError' && event.fatal) mark('viewerError');
    }};
    if (!window.webkit) window.webkit = {messageHandlers:{cslPreview:listener}};
    else if (window.webkit.messageHandlers && !window.webkit.messageHandlers.cslPreview)
      window.webkit.messageHandlers.cslPreview = listener;
  } catch {}
  // The compatibility loader passes the existing MapLibre instance. It is
  // never posted to the outer page. Listen only until a tile has been drawn.
  window.__cmmObserve = map => {
    // Files may contain an earlier Viewer. Suspend its browse-only limits
    // while routing so fitBounds can place edge routes above/beside the sheet.
    const panel = document.querySelector('.navigation-panel');
    if (panel) {
      let saved;
      const sync = () => {
        if (!panel.hidden && !saved) {
          // MapLibre exposes a setter but no getter for the rotation constraint.
          saved = {bounds:map.getMaxBounds(), update:map._camera?.transformCameraUpdate};
          if (saved.update) map.setTransformCameraUpdate(null);
          if (saved.bounds) map.setMaxBounds(null);
        } else if (panel.hidden && saved) {
          map.stop();
          if (saved.bounds) map.setMaxBounds(saved.bounds);
          if (saved.update) map.setTransformCameraUpdate(saved.update);
          saved = null;
        }
      };
      new MutationObserver(sync).observe(panel,{attributes:true,attributeFilter:['hidden']});
      sync();
    }
    const nativeScale = map.getPixelRatio() / devicePixelRatio;
    // A terrain image can precede all street geometry. Wait for a content
    // tile in that case. A terrain-only export can have empty vector tiles.
    const manifest = window.__CSL_CHUNK_SCENE__?.manifest ?? window.__CSL_SCENE__?.manifest;
    const geometry = [['road','roads'],['water','water'],['building','buildings']]
      .filter(([layer,key])=>manifest?.sources?.[key] && manifest.layers?.[layer] !== false
        && (key !== 'buildings' || map.getZoom() >= 12.2 || (!manifest.sources.roads && !manifest.sources.water)));
    let background = false;
    function tile(e) {
      if (e.tile?.state === 'loaded' && (e.tile.texture || Object.keys(e.tile.buckets || {}).length)) {
        if (e.sourceId === 'terrain-image' || e.sourceId === 'built-area' || e.sourceId === 'forest')
          background = true;
        else return paint();
      }
      if (background && geometry.every(([,key])=>{
        const source = manifest.vectorTiles && (key === 'roads' || key === 'buildings') ? 'city' : key;
        return map.getSource(source) && map.isSourceLoaded(source);
      })) paint();
    }
    function paint() {
      map.off('sourcedata',tile);
      map.once('render', () => requestAnimationFrame(() => mark('drawn')));
    }
    map.on('sourcedata',tile);
    mark('observing');
    addEventListener('message', async e => {
      if (e.source !== parent) return;
      if (typeof e.data?.cmmSmooth === 'boolean') {
        // Only change the public pixelScale field. Keep source tolerances,
        // layer visibility, icon, line and text sizes from the original.
        const pixelScale = e.data.cmmSmooth ? Math.min(.75,nativeScale) : nativeScale;
        await window.cslPreview.dispatch({type:'setPreviewQuality',quality:{pixelScale}});
      }
    });
  };
  addEventListener('error', e => {
    if (e.target !== window) {
      if (e.target instanceof HTMLScriptElement) mark('scriptFail');
      return;
    }
    mark('error');
  }, true);
  addEventListener('unhandledrejection', () => mark('rejection'));
  addEventListener('securitypolicyviolation', e => {
    const key = e.effectiveDirective?.split('-')[0];
    if (key === 'script' || key === 'worker') mark('csp-' + key);
  });
  document.addEventListener('webglcontextlost', () => mark('glLost'), true);
  document.addEventListener('webglcontextcreationerror', () => mark('glFail'), true);
  const canvas = HTMLCanvasElement.prototype;
  const get = canvas.getContext;
  canvas.getContext = function (...args) {
    if (!/^(experimental-)?webgl2?$/.test(args[0])) return Reflect.apply(get,this,args);
    canvas.getContext = get;
    try {
      const gl = Reflect.apply(get,this,args);
      if (!gl) mark('glFail');
      return gl;
    } catch (e) { mark('glFail'); throw e; }
  };
  if (!window.Worker) mark('noWorker');
  else window.Worker = new Proxy(window.Worker, {
    construct(target,args,newTarget) {
      try {
        const w = Reflect.construct(target,args,newTarget);
        w.addEventListener('error', () => mark('workerError'));
        w.addEventListener('message', () => mark('workerReply'), {once:true});
        return w;
      } catch (e) { mark('workerFail'); throw e; }
    }
  });
  document.addEventListener('DOMContentLoaded', () => {
    const status = document.getElementById('status');
    if (!status?.hasAttribute('data-load-failed')) mark('legacy');
    if (status) {
      const check = () => {
        if (!status.hidden && !status.hasAttribute('data-loading') && status.textContent.trim()) mark('viewerError');
      };
      new MutationObserver(check).observe(status,{childList:true,subtree:true,attributes:true,attributeFilter:['hidden','data-loading']});
      check();
    }
  });
}

// A trusted, tiny srcdoc bootstraps a *new* sandbox. WebKit can finish a
// sandboxed blob: navigation with an empty document and still fire load.
// Keep the export out of the parent's DOM and decode at most 1 MiB per step.
function streamViewer() {
  async function receive(event) {
    if (event.source !== parent || !event.data?.cmmFile) return;
    const {cmmFile:file, prefix, skin} = event.data;
    try {
      const data = file.buffer && new Uint8Array(file.buffer);
      const readBytes = async (start, end) => data
        ? data.subarray(start, end)
        : new Uint8Array(await file.slice(start, end).arrayBuffer());
      const ascii = str => Uint8Array.from(str, c => c.charCodeAt(0));
      const SCENE_OPEN = ascii('<script type="application/json" id="cmm-scene">');
      const SCRIPT_CLOSE = ascii('<\/script>');
      const CHUNK_OPEN = ascii('<script type="application/octet-stream" data-cmm-chunk="');
      const MODULE_OPEN = ascii('<script type="module">');
      const latin1 = new TextDecoder('latin1');
      const utf8 = new TextDecoder('utf-8', {fatal:true});

      function findBytes(buf, needle, from = 0) {
        const first = needle[0], limit = buf.length - needle.length;
        for (let i = buf.indexOf(first, from); i >= 0 && i <= limit; i = buf.indexOf(first, i + 1)) {
          let ok = true;
          for (let j = 1; j < needle.length; j++) {
            if (buf[i + j] !== needle[j]) { ok = false; break; }
          }
          if (ok) return i;
        }
        return -1;
      }

      // Scan file in 2 MiB windows without writing raw Base64 chunks into the DOM.
      const win = 2 * 1048576;
      async function locateMarker(needle, startPos) {
        let pos = startPos;
        const overlap = needle.length + 8;
        while (pos < file.size) {
          const endPos = Math.min(file.size, pos + win);
          const buf = await readBytes(pos, endPos);
          const hit = findBytes(buf, needle, 0);
          if (hit >= 0) return pos + hit;
          if (endPos >= file.size) break;
          pos = endPos - overlap;
        }
        return -1;
      }

      async function indexScene() {
        const sceneTagPos = await locateMarker(SCENE_OPEN, 0);
        if (sceneTagPos < 0) {
          const legacy = ascii('<script>window.__CSL_SCENE__=');
          if (await locateMarker(legacy, 0) < 0) throw new Error();
          return null;
        }
        const sceneJsonStart = sceneTagPos + SCENE_OPEN.length;
        const sceneClosePos = await locateMarker(SCRIPT_CLOSE, sceneJsonStart);
        if (sceneClosePos < 0) throw new Error();
        const sceneMetaText = utf8.decode(await readBytes(sceneJsonStart, sceneClosePos));
        const sceneMeta = JSON.parse(sceneMetaText);
        const afterScenePos = sceneClosePos + SCRIPT_CLOSE.length;

        // Index all data-cmm-chunk byte ranges using vectorized indexOf(0x3C '<').
        const chunkRanges = new Map();
        let cursor = afterScenePos;
        while (cursor < file.size) {
          const peek = await readBytes(cursor, Math.min(file.size, cursor + 256));
          let ws = 0;
          while (ws < peek.length && (peek[ws] === 10 || peek[ws] === 13 || peek[ws] === 32 || peek[ws] === 9)) ws++;
          cursor += ws;
          const head = await readBytes(cursor, Math.min(file.size, cursor + 256));
          if (findBytes(head, CHUNK_OPEN, 0) !== 0) break;
          const idStart = CHUNK_OPEN.length;
          const quoteIdx = head.indexOf(34, idStart); // '"'
          if (quoteIdx < 0 || head[quoteIdx + 1] !== 62) throw new Error(); // '">'
          const chunkId = latin1.decode(head.subarray(idStart, quoteIdx));
          const b64Start = cursor + quoteIdx + 2;
          // Base64 never contains '<' (0x3C), so the very first '<' is '<\/script>'.
          let scan = b64Start, b64End = -1;
          while (scan < file.size) {
            const endScan = Math.min(file.size, scan + win);
            const block = await readBytes(scan, endScan);
            const lt = block.indexOf(60);
            if (lt >= 0) { b64End = scan + lt; break; }
            scan = endScan;
            parent.postMessage({cmmBytes:scan},'*');
          }
          if (b64End <= b64Start || chunkRanges.has(chunkId) ||
              findBytes(await readBytes(b64End, b64End + SCRIPT_CLOSE.length), SCRIPT_CLOSE) !== 0) throw new Error();
          chunkRanges.set(chunkId, [b64Start, b64End]);
          cursor = b64End + SCRIPT_CLOSE.length;
        }

        const modulePos = await locateMarker(MODULE_OPEN, cursor);
        if (modulePos < 0) throw new Error();

        const transport = {
          async readJson(chunkId) {
            const range = chunkRanges.get(chunkId);
            if (!range) throw new Error('Missing chunk: ' + chunkId);
            const [start, end] = range;
            const step = 1048576; // divisible by 4 Base64 chars
            let pos = start;
            const raw = new ReadableStream({
              async pull(controller) {
                if (pos >= end) { controller.close(); return; }
                const next = Math.min(end, pos + step);
                const sliceBytes = await readBytes(pos, next);
                pos = next;
                const b64 = latin1.decode(sliceBytes);
                if (!b64) return;
                const bin = atob(b64);
                const out = new Uint8Array(bin.length);
                for (let i = 0; i < out.length; i++) out[i] = bin.charCodeAt(i);
                controller.enqueue(out);
              }
            });
            return new Response(raw.pipeThrough(new DecompressionStream('gzip'))).json();
          },
          async readImageUrl(chunkId, mime) {
            const range = chunkRanges.get(chunkId);
            if (!range) throw new Error('Missing image chunk: ' + chunkId);
            const b64 = latin1.decode(await readBytes(range[0], range[1]));
            return 'data:' + mime + ';base64,' + b64;
          },
          async readBase64Slice(chunkId, offset, length) {
            const range = chunkRanges.get(chunkId);
            if (!range || range[0] + offset + length > range[1]) throw new Error('Invalid tile range: ' + chunkId);
            return latin1.decode(await readBytes(range[0] + offset, range[0] + offset + length));
          }
        };
        return {sceneTagPos, modulePos, sceneMeta, transport};
      }

      const scene = await indexScene();
      document.open();
      document.write(prefix);
      const step = 1048576;
      if (scene) {
        window.__CSL_CHUNK_SCENE__ = scene.sceneMeta;
        window.__CSL_CHUNK_TRANSPORT__ = scene.transport;
        const {sceneTagPos} = scene;
        const decoder = new TextDecoder('utf-8', {fatal:true});
        let offset = 15;
        while (sceneTagPos - offset > step) {
          const bytes = await readBytes(offset, offset + step);
          document.write(decoder.decode(bytes, {stream:true}));
          offset += step;
        }
        document.write(decoder.decode(await readBytes(offset, sceneTagPos)));

      }
      const tailDecoder = new TextDecoder('utf-8', {fatal:true});
      let tOff = scene?.modulePos ?? 15;
      while (file.size - tOff > step + 8192) {
        const bytes = await readBytes(tOff, tOff + step);
        document.write(tailDecoder.decode(bytes, {stream:true}));
        tOff += step;
      }
      const end = tailDecoder.decode(await readBytes(tOff, file.size));
      const close = /(?:<\/body>\s*)?<\/html>\s*$/i.exec(end);
      if (!close) throw new Error();
      const tail = end.slice(0, close.index);
      document.write(tail);
      document.write(skin);
      document.write(close[0]);
      parent.postMessage({cmmBytes:file.size},'*');
      parent.postMessage({cmmStage:'parsed'},'*');
      document.close();
    } catch {
      parent.postMessage({cmmStage:'streamFail'},'*');
    }
  }
  addEventListener('message',receive);
  parent.postMessage('cmm-bootstrap','*');
}
const policy = `<meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline' blob:; style-src 'unsafe-inline'; font-src data:; worker-src blob: data:; connect-src data: blob:; img-src data: blob:; frame-src 'none'; object-src 'none'; form-action 'none'; base-uri 'none'">`;
const sandboxHead = (fn, args = '') => '<!doctype html>' + policy + '<script>(' + lockPageZoom + ')();(' + fn + ')(' + args + ')<\/script>';
const stages = new Set([
  'observing','drawn','legacy','parsed','applied','presented','workerReply','ready','slow',
  'streamFail','frameFail','error','scriptFail','rejection','glFail','glLost','noWorker',
  'workerFail','workerError','viewerError','csp-script','csp-worker'
]);
$('#smooth').onchange = () => frame.contentWindow.postMessage({cmmSmooth:$('#smooth').checked},'*');
let entries, pendingBlob, recoveryTimer, totalBytes;
let activeCacheKey = null;
function bytes(progress, label, n, total, title) {
  progress.max = total;
  progress.value = n;
  label.textContent = title + ' ' + mb(n) + ' / ' + mb(total);
}
const failures = new Set(['error','rejection','glFail','glLost','workerFail','workerError','noWorker',
  'viewerError','scriptFail','streamFail','frameFail','csp-script','csp-worker']);
function record(code) {
  if (!entries || !stages.has(code) || entries.has(code)) return;
  entries.add(code);
  const bad = failures.has(code);
  if (frame.dataset.dismissed !== 'true') {
    if (bad && !frame.dataset.issue) {
      frame.dataset.issue = 'true';
      clearTimeout(recoveryTimer);
      $('#stage').textContent = t('ios.phone.map_open_failed');
      $('#problem').textContent = t('ios.phone.map_retry');
      $('#progress').hidden = true;
      if ($('#home').hidden) $('#startup').hidden = false;
    } else if (!frame.dataset.issue) {
      if (code === 'slow') $('#problem').textContent = t('ios.phone.map_still_loading');
      if (code === 'parsed' || code === 'applied') {
        $('#stage').textContent = code === 'parsed' ? t('ios.phone.map_preparing') : t('ios.phone.map_finishing');
        $('#progress').removeAttribute('value');
      }
    }
  }
  if (code === 'observing') $('#mapQuality').hidden = false;
  const presented = entries.has('presented');
  const ready = entries.has('ready');
  const loaded = entries.has('legacy')
    ? presented || entries.has('drawn') || (ready && entries.has('workerReply'))
    : ready && presented;
  if (loaded && !frame.dataset.issue) {
    clearTimeout(recoveryTimer);
    $('#startup').hidden = true;
    frame.dataset.dismissed = 'true';
  }
}
function begin(file) {
  totalBytes = file.size;
  $('#stage').textContent = t('ios.phone.map_opening');
  $('#problem').textContent = '';
  $('#progress').hidden = false;
  $('#progress').removeAttribute('value');
  entries = new Set();
}
function syncViewer() {
  if (!frame.hidden && frame.dataset.ready === 'true') frame.contentWindow.postMessage({
    cmmTheme:true, city:frame.title,
    keyboard:keyboardInset(),
    insets:['Top','Right','Bottom','Left'].map(edge => getComputedStyle($('main'))['padding'+edge])
  }, '*');
}

function keyboardInset() {
  const vv = window.visualViewport;
  if (!vv || vv.scale !== 1) return 0;
  return Math.max(0, innerHeight - vv.height - vv.offsetTop);
}
function resize() {
  document.documentElement.style.setProperty('--keyboard',keyboardInset()+'px');
  syncViewer();
}
window.addEventListener('resize', resize);
window.visualViewport?.addEventListener('resize',resize);
window.visualViewport?.addEventListener('scroll',resize);
function showFiles() {
  $('#home').hidden = false;
  listMaps();
  discover();
  frame.inert = true;
  $('#session').hidden = $('#resume').hidden = frame.hidden;
  $('#session span').textContent = frame.title;
  $('#startup').hidden = true;
  if (history.state?.map) history.back();
}
function resume() {
  if (!pendingBlob && !history.state?.map) history.pushState({map:true},'');
  $('#home').hidden = true;
  frame.inert = false;
  $('#startup').hidden = frame.dataset.dismissed === 'true' && !frame.dataset.issue;
}
$('#resume').onclick = resume;
$('#recovery').onclick = showFiles;
window.addEventListener('popstate', () => {
  if ($('#home').hidden && !history.state?.map) {
    const dialog = $('dialog[open]');
    if (!dialog && frame.dataset.ready !== 'true') return showFiles();
    resume();
    if (dialog) dialog.close();
    else frame.contentWindow.postMessage('cmm-back','*');
  }
});
window.addEventListener('message', event => {
  if (event.source !== frame.contentWindow || frame.hidden || event.origin !== 'null') return;
  if (event.data === 'cmm-bootstrap' && pendingBlob) {
    const file = pendingBlob;
    pendingBlob = null;
    if ($('#home').hidden) resume();
    try {
      const prefix = sandboxHead(monitorViewer, JSON.stringify(mapSizes)) +
        '<style>#status[data-loading]{display:none}</style>';
      frame.contentWindow.postMessage({cmmFile:file, prefix, skin}, '*', file.buffer ? [file.buffer] : []);
    } catch { record('streamFail'); }
  } else if (event.data?.cmmMapSizes && frame.dataset.ready === 'true') {
    for (const key of mapSizeKeys) {
      const value = event.data.cmmMapSizes[key];
      if (value === null) {
        delete mapSizes[key];
        try { localStorage.removeItem('cmm.' + key); } catch {}
      } else if (isMapSize(value)) {
        mapSizes[key] = value;
        try { localStorage.setItem('cmm.' + key, value); } catch {}
      }
    }
  } else if (Number.isSafeInteger(event.data?.cmmBytes)) {
    if (!frame.dataset.issue && !entries.has('parsed') && event.data.cmmBytes > 0 && event.data.cmmBytes <= totalBytes) {
      $('#progress').max = totalBytes;
      $('#progress').value = event.data.cmmBytes;
    }
  } else if (typeof event.data?.cmmStage === 'string') {
    record(event.data.cmmStage);
  } else if (event.data === 'cmm-ready') {
    record('ready');
    frame.dataset.ready = 'true';
    syncViewer();
  } else if (event.data === 'cmm-library') showFiles();
});
function replaceFrame(loading = false) {
  // A fresh browsing context both destroys the old map and rejects late
  // messages from a previous file via the source check above.
  const next = document.createElement('iframe');
  next.setAttribute('sandbox','allow-scripts');
  next.title = t('ios.phone.map_title');
  next.hidden = true;
  // Start the initial navigation while detached. A subsequent change to
  // srcdoc can otherwise add a blank frame to joint session history.
  if (loading) next.srcdoc = sandboxHead(streamViewer);
  frame.replaceWith(next);
  frame = next;
  activeCacheKey = null;
  $('#mapQuality').hidden = true;
  $('#smooth').checked = false;
  pendingBlob = null;
  clearTimeout(recoveryTimer);
}
function unload() {
  $('#session').hidden = true;
  replaceFrame();
  body.classList.remove('viewing');
  $('#resume').hidden = $('#startup').hidden = true;
  listMaps();
  clearTimeout(recoveryTimer);
}
$('#release').onclick = unload;
$('#open').onclick = () => $('#picker').click();
$('#picker').onchange = event => {
  const file = event.target.files[0];
  event.target.value = '';
  if (!file) return;
  if (!file.size || !/\.html?$/i.test(file.name)) {
    $('#notice').textContent = t('ios.phone.invalid_map');
    return;
  }
  showMap(file);
};
function showMap(blob,cacheKey = null) {
  resetReceive();
  replaceFrame(true);
  activeCacheKey = cacheKey;
  begin(blob);
  pendingBlob = blob;
  frame.title = blob.name.replace(/\.html?$/i,'');
  frame.dataset.ready = 'false';
  frame.onerror = () => record('frameFail');
  frame.hidden = false;
  resume();
  body.classList.add('viewing');
  recoveryTimer = setTimeout(() => {
    record('slow');
  }, 10000);
}

const receiveStates = ['connect', 'transfer', 'received', 'failed'];
function showReceiveState(state) {
  for (const id of receiveStates) $('#' + id).hidden = id !== state;
  $('#homeActions').hidden = state !== 'connect';
  $('[data-open="settings"]').hidden = state !== 'connect';
  if (state !== 'connect') {
    $('#switchHostBox').hidden = true;
    $('#home').scrollTop = 0;
  }
}

async function download(signal) {
  const response = await fetch('/map', {method:'POST', redirect:'error', signal});
  if (!response.ok) throw new Error(t('ios.phone.download_error'));
  const size = Number(response.headers.get('Content-Length'));
  const city = decodeURIComponent(response.headers.get('X-CMM-City') || '');
  if (!city || !size) throw new Error(t('ios.phone.download_metadata'));
  const reader = response.body.getReader();
  // Compact network chunks into Blob segments so the JS heap does not retain
  // the whole export as typed arrays while creating the final Blob.
  const parts = [], segments = [];
  let buffered = 0;
  let lastPercent = -1, received = 0;
  $('#transfer progress').max = size;
  while (true) {
    const {done, value} = await reader.read();
    if (done) break;
    parts.push(value);
    buffered += value.byteLength;
    if (buffered >= 2 * 1024 * 1024) {
      segments.push(new Blob(parts));
      parts.length = buffered = 0;
    }
    received += value.length;
    $('#transfer progress').value = received;
    const percent = Math.floor(100 * received / size);
    if (percent !== lastPercent) {
      lastPercent = percent;
      $('#transferDetail').textContent = mb(received) + ' / ' + mb(size) + ' · ' + percent + '%';
    }
  }
  if (received !== size) throw new Error(t('ios.phone.download_incomplete'));
  const blob = new Blob([...segments, ...parts], {type:'text/html;charset=utf-8'});
  return new File([blob],city.replace(/[\\/\u0000-\u001f\u202a-\u202e\u2066-\u2069]/g,'_')+'.html',{type:'text/html'});
}
let receivedFile, receivedCacheKey = null;
const link = $('#download');
$('#temporary').onclick = () => {
  showMap(receivedFile, receivedCacheKey);
};
$('#shareFile').onclick = async () => {
  try { await navigator.share({files:[receivedFile]}); }
  catch (error) {
    if (error.name !== 'AbortError') $('#receivedNote').textContent = t('ios.phone.share_unavailable');
  }
};
link.onclick = () => { $('#receivedNote').textContent = t('ios.phone.download_hint'); };
let pending;
const code = $('#code');
const codeBox = $('#codeBox');
const digits = document.querySelectorAll('#digits span');
function setCode(value, error = '') {
  code.value = value;
  codeBox.classList.toggle('error', Boolean(error));
  $('#codeError').textContent = error;
  digits.forEach((slot, i) => {
    slot.textContent = value[i] || '—';
    slot.classList.toggle('filled', i < value.length);
    slot.classList.toggle('active', !error && (i === value.length || (value.length === 6 && i === 5)));
  });
}
setCode('');
const autoFind = $('#autoFind');
const autoOpen = $('#autoOpen');
const autoCache = $('#autoCache');
const mapSizeKeys = ['textPercent', 'linePercent', 'iconPercent'];
const isMapSize = value => Number.isInteger(value) && value >= 50 && value <= 200;
const mapSizes = {};
try {
  for (const key of mapSizeKeys) {
    const value = Number(localStorage.getItem('cmm.' + key));
    if (isMapSize(value)) mapSizes[key] = value;
  }
} catch {}
for (const toggle of [autoFind, autoOpen, autoCache]) {
  try {
    const saved = localStorage.getItem(toggle.id);
    if (saved !== null) toggle.checked = saved === 'true';
  } catch {}
  toggle.onchange = () => {
    try { localStorage.setItem(toggle.id, toggle.checked); } catch {}
    if (toggle === autoFind) discover();
  };
}
// Keep the map payload out of the startup path. Keys alone populate the list.
function mapCache(mode, action) {
  return new Promise((resolve, reject) => {
    const connection = indexedDB.open('cmm-maps', 1);
    connection.onupgradeneeded = () => connection.result.createObjectStore('maps');
    connection.onerror = () => reject(connection.error);
    connection.onsuccess = () => {
      const db = connection.result;
      try {
        const tx = db.transaction('maps', mode);
        const request = action(tx.objectStore('maps'));
        tx.oncomplete = () => resolve(request.result);
        tx.onabort = () => reject(tx.error);
      } catch (error) {
        reject(error);
      } finally {
        db.close();
      }
    };
  });
}

let removeAction = null;
$('#confirmRemoveBtn').onclick = async () => {
  const action = removeAction;
  removeAction = null;
  $('#confirmRemove').close();
  if (action) await action();
};
$('#confirmRemove').onclose = () => { removeAction = null; };
function promptRemove(city, action) {
  removeAction = action;
  $('#removeMessage').textContent = t('ios.phone.remove_confirm', {city});
  $('#confirmRemove').showModal();
}

const mapIconTemplate = document.createElement('template');
mapIconTemplate.innerHTML = '{{icon.map}}';

async function listMaps() {
  const list = $('#maps');
  try {
    const keys = await mapCache('readonly', store => store.getAllKeys());
    list.replaceChildren();
    for (const key of keys.reverse()) {
      const [time, name, size, metadata] = key;
      const stats = cachedCityStats(metadata);
      const keyId = JSON.stringify(key);
      const city = name.replace(/\.html$/i, '');
      const row = document.createElement('div');
      row.className = 'row';
      const open = document.createElement('button');
      open.className = 'map-open';
      const icon = mapIconTemplate.content.firstElementChild.cloneNode(true);
      const infoBox = document.createElement('span');
      infoBox.className = 'map-info';
      const heading = document.createElement('span');
      heading.className = 'map-heading';
      const title = document.createElement('strong');
      title.textContent = city;
      heading.append(title);
      if (!frame.hidden && activeCacheKey === keyId) {
        const pill = document.createElement('span');
        pill.className = 'active-pill';
        pill.textContent = t('ios.phone.map_current');
        heading.append(pill);
      }
      infoBox.append(heading);
      if (stats) {
        const counts = document.createElement('small');
        counts.className = 'map-stats';
        counts.textContent = stats;
        infoBox.append(counts);
      }
      const detail = document.createElement('small');
      detail.className = 'map-meta';
      detail.textContent = timeFormat.format(new Date(time)) + ' · ' + mb(size);
      infoBox.append(detail);
      open.append(icon, infoBox);
      open.onclick = async () => {
        open.disabled = true;
        try {
          const bytes = await mapCache('readonly', store => store.get(key));
          if (!bytes || bytes.byteLength !== size) throw new Error();
          if ($('#connect').hidden || $('#home').hidden) return;
          showMap({name, size, buffer:bytes}, keyId);
        } catch {
          $('#notice').textContent = t('ios.phone.cache_read_error');
        } finally {
          open.disabled = false;
        }
      };
      const remove = document.createElement('button');
      remove.className = 'map-remove';
      remove.textContent = t('ios.phone.remove');
      remove.onclick = () => promptRemove(city, async () => {
        try {
          await mapCache('readwrite', store => store.delete(key));
          row.remove();
          const count = list.children.length;
          $('#cached').hidden = !count;
          $('#mapCount').textContent = count ? t('ios.phone.map_count', {count:number.format(count)}) : '';
        } catch {
          $('#notice').textContent = t('ios.phone.cache_remove_error');
        }
      });
      row.append(open, remove);
      list.append(row);
    }
    $('#cached').hidden = !keys.length;
    $('#mapCount').textContent = keys.length ? t('ios.phone.map_count', {count:number.format(keys.length)}) : '';
  } catch {
    $('#notice').textContent = t('ios.phone.cache_list_error');
  }
}

$('#manual').onclick = $('#addressButton').onclick = () => {
  $('#settings').close();
  $('#ipError').textContent = '';
  $('#address').showModal();
  $('#ip').focus();
};
function privateAddress(ip) {
  return /^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)/.test(ip) &&
    ip.split('.').length === 4 && ip.split('.').every(x => /^(0|[1-9]\d{0,2})$/.test(x) && +x <= 255);
}
$('#visit').onclick = () => {
  const endpoint = /^(?:http:\/\/)?([\d.]+)(?::([0-9]{1,5}))?(?:\/install|\/)?$/.exec($('#ip').value.trim());
  const port = Number(endpoint?.[2] || 6868);
  if (!endpoint || !privateAddress(endpoint[1]) || port < 1 || port > 65535) {
    $('#ipError').textContent = t('ios.phone.invalid_address');
    return;
  }
  const origin = 'http://' + endpoint[1] + ':' + port;
  const checking = !$('#cancelUpdate').hidden;
  if (origin === location.origin) {
    $('#address').close();
    if (checking) code.focus();
    else discover(true);
    return;
  }
  const expected = code.value;
  const entry = addressFromCode(expected) === endpoint[1]
    ? '#' + (checking ? 'update' : 'receive') + '=' + expected
    : checking ? '#pair-update' : '';
  location.assign(origin + '/' + entry);
};
$('#ip').onkeydown = e => { if (e.key === 'Enter') $('#visit').click(); };
// Five base-31 characters index 10/8, 172.16/12 and 192.168/16 in order.
// Compare the whole code, including the share digit, against /info.
function addressFromCode(value) {
  if (value.length !== 6 || !/[2-9]$/.test(value)) return null;
  const alphabet = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789';
  let n = 0;
  for (const letter of value.slice(0,5)) {
    const digit = alphabet.indexOf(letter);
    if (digit < 0) return null;
    n = n * alphabet.length + digit;
  }
  if (n >= 0x1110000) return null;
  const prefix = n < 0x1000000 ? '10.' + (n >> 16)
    : n < 0x1100000 ? '172.' + (16 + ((n >> 16) & 15)) : '192.168';
  return [prefix,(n >> 8) & 255,n & 255].join('.');
}
const switchHostBox = $('#switchHostBox');
const switchHost = $('#switchHost');
let refreshTimer, current, pairedCode, attempt = 0;
const installed = $('#aboutVersion').textContent.slice(1);
function updateMode(enabled) {
  $('#connect').classList.toggle('checking', enabled);
  $('#connect h1').textContent = enabled ? t('ios.about.updates') : t('ios.phone.receive_map');
  $('#connect > p').textContent = enabled ? t('ios.about.pair') : t('ios.phone.receive_hint');
  $('#cancelUpdate').hidden = !enabled;
  $('#homeActions').hidden = $('[data-open="settings"]').hidden = enabled;
}
function promptForCode(message = '') {
  pairedCode = null;
  resetReceive();
  updateMode(true);
  setCode('', message);
  code.focus();
}
$('#checkUpdate').onclick = () => {
  $('#about').close();
  $('#settings').close();
  if (pairedCode) connect(pairedCode, true);
  else promptForCode();
};
$('#cancelUpdate').onclick = resetReceive;

function showUpdate(peer, requested) {
  const version = peer.iosVersion;
  const valid = typeof version === 'string' && /^\d+(\.\d+)+$/.test(version);
  const newer = valid && version.replace(/(\.0)+$/, '').localeCompare(
    installed.replace(/(\.0)+$/, ''), 'en', {numeric:true}) > 0;
  if (!requested && !newer) return;
  $('#updateStatus').textContent = !valid ? t('ios.about.unavailable') : newer
    ? t('ios.about.available') + ' · v' + installed + ' → v' + version
    : t('ios.about.latest') + ' · v' + installed;
  $('#reloadApp').hidden = !newer;
  $('#update').showModal();
}
$('#reloadApp').onclick = async () => {
  try {
    const response = await fetch('/', {cache:'reload', redirect:'error'});
    if (!response.ok) throw new Error();
    await response.text();
    location.reload();
  } catch { $('#updateStatus').textContent = t('ios.phone.connect_error'); }
};
async function discover(manual = false) {
  clearTimeout(refreshTimer);
  $('#nearby').hidden = !autoFind.checked;
  if (!autoFind.checked || $('#connect').hidden || document.hidden || $('main').hidden || $('#home').hidden) return;
  const computer = $('#computer');
  if (manual) {
    current = null;
    computer.hidden = true;
    $('#discovery').textContent = t('ios.phone.finding_computer');
  } else if (!current && !$('#discovery').textContent) {
    $('#discovery').textContent = t('ios.phone.finding_computer');
  }
  try {
    current = await info();
    computer.hidden = !current.code;
    $('#computer strong').textContent = current.computer;
    $('#computer small').textContent = [current.city + ' · ' + mb(current.size), cityStats(current)].filter(Boolean).join('\n');
    $('#discovery').textContent = current.code ? '' : t('ios.phone.computer_preparing');
  } catch {
    current = null;
    computer.hidden = true;
    $('#discovery').textContent = t('ios.phone.computer_missing');
  }
  clearTimeout(refreshTimer);
  refreshTimer = setTimeout(() => discover(false), current?.code ? 6000 : 2000);
}
$('#refresh').onclick = () => discover(true);
document.addEventListener('visibilitychange', () => discover(false));
$('#installation').addEventListener('close', () => discover(false));
$('#computer').onclick = () => connect(current?.code);
code.oninput = () => {
  const cleaned = code.value.replace(/[^a-z0-9]/gi, '').toUpperCase().slice(0, 6);
  setCode(cleaned);
  switchHostBox.hidden = true;
  attempt++;
  if (cleaned.length !== 6) return;
  const expected = cleaned;
  const host = addressFromCode(expected);
  if (!host) {
    setCode(expected, t('ios.phone.check_code'));
    code.select();
  } else if (host === location.hostname || location.hostname === '127.0.0.1') {
    connect(expected, !$('#cancelUpdate').hidden);
  } else {
    // A different origin replaces this page. Let the user check the destination
    // before leaving the offline viewer, without waiting for the old host.
    code.blur();
    $('#switchHostHint').textContent = t('ios.phone.switch_hint', {host});
    switchHost.textContent = t('ios.phone.connect_host', {host});
    const action = $('#cancelUpdate').hidden ? 'receive' : 'update';
    switchHost.onclick = () => location.assign('http://' + host + ':6868/#' + action + '=' + expected);
    switchHostBox.hidden = false;
  }
};

function showFailure(reason, retryAction) {
  $('#failedReason').textContent = reason;
  $('#retry').onclick = retryAction;
  showReceiveState('failed');
}

async function connect(expected, checkOnly = false) {
  const id = ++attempt;
  pending?.abort();
  const controller = pending = new AbortController();
  code.blur();
  showReceiveState('transfer');
  $('#transfer h1').textContent = checkOnly ? t('ios.about.checking') : t('ios.phone.connecting');
  $('#cancel').textContent = checkOnly ? t('ios.phone.cancel') : t('ios.phone.cancel_receive');
  $('#transfer progress').removeAttribute('value');
  $('#transferDetail').textContent = '';
  $('#cancel').hidden = false;
  try {
    const peer = await info(controller.signal);
    if (id !== attempt || controller.signal.aborted) return;
    if (!peer.code || peer.code !== expected) {
      if (pending === controller) pending = null;
      if (checkOnly) return promptForCode(peer.code ? t('ios.phone.code_mismatch') : t('ios.phone.computer_wait'));
      showFailure(
        peer.code ? t('ios.phone.code_mismatch') : t('ios.phone.computer_wait'),
        () => connect(expected)
      );
      return;
    }
    pairedCode = peer.code;
    if (checkOnly) {
      pending = null;
      resetReceive();
      showUpdate(peer, true);
      return;
    }
    await receive(peer, controller, id);
  } catch (error) {
    if (id !== attempt || controller.signal.aborted) return;
    if (pending === controller) pending = null;
    if (checkOnly) return promptForCode(t('ios.phone.connect_error'));
    showFailure(t('ios.phone.connect_error'), () => connect(expected));
  }
}

function resetReceive() {
  ++attempt;
  pending?.abort();
  pending = null;
  if (link.hasAttribute('href')) URL.revokeObjectURL(link.href);
  link.removeAttribute('href');
  receivedFile = null;
  receivedCacheKey = null;
  switchHostBox.hidden = true;
  showReceiveState('connect');
  updateMode(false);
  setCode('');
  $('#transferDetail').textContent = $('#receivedNote').textContent = $('#failedReason').textContent = $('#notice').textContent = '';
  discover(false);
}
$('#again').onclick = $('#cancel').onclick = $('#failedBack').onclick = resetReceive;

async function receive(peer, controller, id) {
  $('#transfer h1').textContent = t('ios.phone.receiving_city', {city:peer.city});
  $('#transfer progress').removeAttribute('value');
  $('#transferDetail').textContent = '';
  try {
    const file = await download(controller.signal);
    if (id !== attempt || controller.signal.aborted) return;
    const stats = cityStats(peer);
    let saved = false;
    let cacheFailed = false;
    let savedKey = null;
    if (autoCache.checked) {
      $('#transfer h1').textContent = t('ios.phone.saving_map');
      $('#transfer progress').removeAttribute('value');
      $('#transferDetail').textContent = '';
      $('#cancel').hidden = true;
      try {
        // WebKit can reject Blob/File values in IndexedDB.
        const bytes = await file.arrayBuffer();
        const counts = [peer.population, peer.buildings].map(value =>
          Number.isSafeInteger(value) && value >= 0 ? value : -1);
        const key = [file.lastModified, file.name, file.size, counts];
        await mapCache('readwrite', store => store.put(bytes, key));
        saved = true;
        savedKey = JSON.stringify(key);
        listMaps();
      } catch {
        cacheFailed = true;
      } finally {
        $('#cancel').hidden = false;
      }
      if (id !== attempt || controller.signal.aborted) return;
    }
    receivedFile = file;
    receivedCacheKey = savedKey;
    link.href = URL.createObjectURL(file.slice(0, file.size, 'application/octet-stream'));
    link.download = file.name;
    $('#received h1').textContent = peer.city;
    const receipt = saved ? t('ios.phone.receipt_saved', {size:mb(file.size)}) : t('ios.phone.receipt_received', {size:mb(file.size)});
    $('#size').textContent = [stats, receipt].filter(Boolean).join('\n');
    $('#receivedNote').textContent = cacheFailed ? t('ios.phone.save_failed') : saved ? t('ios.phone.cache_hint') : '';
    $('#shareFile').hidden = true;
    try { $('#shareFile').hidden = !(navigator.share && navigator.canShare?.({files:[file]})); } catch {}
    showReceiveState('received');
    if (autoOpen.checked && !cacheFailed) showMap(file, savedKey);
    showUpdate(peer, false);
  } catch (error) {
    if (id !== attempt || controller.signal.aborted) return;
    showFailure(
      error instanceof TypeError ? t('ios.phone.connection_lost') : error.message,
      () => connect(peer.code)
    );
  } finally {
    if (pending === controller) pending = null;
  }
}
if (!installing || apple) listMaps();
const entry = /^#(receive|update)=([A-Z0-9]{6})$/.exec(location.hash);
if (entry && !installing && addressFromCode(entry[2]) === location.hostname) {
  history.replaceState(null, '', '/');
  setCode(entry[2]);
  connect(code.value, entry[1] === 'update');
} else if (!installing && location.hash === '#pair-update') {
  history.replaceState(null, '', '/');
  promptForCode();
} else discover(false);
}
