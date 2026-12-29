const $ = id => document.getElementById(id);
const all = selector => [...document.querySelectorAll(selector)];
const viewer = $('viewer');
const canvas = $('canvas');
const preset = $('preset');
const sample = $('sample');
const zoom = $('zoom');
const safe = $('safe');
const params = new URLSearchParams(location.hash.slice(1));
const narrow = matchMedia('(max-width:760px)');
const system = matchMedia('(prefers-color-scheme: dark)');
const sizes = {
  '手机': ['320x568','360x640','360x780','375x667','375x812','390x844','393x852','402x874','412x915','414x896','430x932','440x956'],
  '折叠屏': ['280x653','344x882','600x800','717x512','720x720','884x1104'],
  '平板': ['600x960','744x1133','768x1024','800x1280','820x1180','834x1194','912x1368','1024x1366'],
  '桌面': ['1024x768','1280x720','1280x800','1366x768','1440x900','1536x864','1600x900','1920x1080','1920x1200','2560x1440','3840x2160'],
  '超宽屏': ['2560x1080','3440x1440','3840x1080','5120x1440'],
  '布局临界值': ['359x640','360x641','374x750','375x750','559x390','560x390','589x390','590x390','671x390','672x390','673x390',
    '739x900','740x900','767x900','768x900','769x900','900x479','900x480','900x481'],
};
const screens = Object.values(sizes).flat();
for (const [name, list] of Object.entries(sizes)) {
  const group = document.createElement('optgroup');
  group.label = name;
  for (const key of list) group.append(new Option(key.replace('x',' × '), key));
  preset.append(group);
}
const ratios = ['1:1','5:4','4:3','3:2','16:10','5:3','16:9','17:9','2:1','18.5:9','19:9','19.5:9','20:9','21:9','32:9'];
for (const key of [...ratios, ...ratios.slice(1).map(s => s.split(':').reverse().join(':'))])
  $('ratio').add(new Option(key.replace(':', ' ∶ '), key));

const styles = new Map(all('[data-style]').map(b => [b.dataset.style, b.textContent]));
styles.set('native', '当前浏览器');
$('native').dataset.style = 'native';
let style = styles.has(params.get('style')) ? params.get('style') : 'win';
let color = ['light','dark'].includes(params.get('color')) ? params.get('color') : 'system';
for (const field of [sample, zoom, safe]) {
  const value = params.get(field.id);
  if ([...field.options].some(o => o.value === value)) field.value = value;
}
let w, h, scale, drag, toastTimer;
const valid = n => Number.isInteger(n) && n >= 120 && n <= 8192;
const gcd = (a,b) => b ? gcd(b, a % b) : a;
function toast(text) {
  clearTimeout(toastTimer);
  $('toast').textContent = text;
  $('toast').hidden = false;
  toastTimer = setTimeout(() => $('toast').hidden = true, 3500);
}
function save() {
  const state = new URLSearchParams({w, h, style, color, safe:safe.value, zoom:zoom.value});
  if (sample.value !== 'local') state.set('sample', sample.value);
  history.replaceState(null, '', '#' + state);
}
function layout() {
  if (!w || !h) return;
  const fit = Math.min((canvas.clientWidth - 48) / w, (canvas.clientHeight - 48) / h, 1);
  scale = drag?.scale ?? (zoom.value === 'fit' ? Math.max(.01, fit) : Number(zoom.value));
  $('device').style.width = w * scale + 'px';
  $('device').style.height = h * scale + 'px';
  viewer.style.transform = 'scale(' + scale + ')';
  $('size').textContent = w + ' × ' + h;
  const orientation = w === h ? '方形' : w > h ? '横屏' : '竖屏';
  const unit = gcd(w,h);
  const ratio = Math.max(w,h)/unit <= 100 ? w/unit + ' ∶ ' + h/unit : (w/h).toFixed(3) + ' ∶ 1';
  $('meta').textContent = orientation + '　' + ratio + '　·　' + styles.get(style);
  $('zoomLabel').textContent = Math.round(scale * 100) + '%';
  const actual = viewer.contentDocument?.documentElement.dataset.iconStyle;
  $('info').textContent = styles.get(style) + (actual ? '  /  ' + actual : '') + '　·　' + sample.selectedOptions[0].textContent.split(' · ')[0];
}
function dimensions(width, height) {
  if (!valid(width) || !valid(height)) {
    toast('宽高须为 120 至 8192 之间的整数');
    $('w').value = w;
    $('h').value = h;
    return;
  }
  w = width;
  h = height;
  $('w').value = viewer.width = w;
  $('h').value = viewer.height = h;
  const key = w + 'x' + h;
  preset.value = screens.includes(key) ? key : '';
  $('ratio').value = ratios.flatMap(x => [x, x.split(':').reverse().join(':')]).find(x => {
    const [a,b] = x.split(':').map(Number);
    return Math.abs(w*b - h*a) < Math.max(a,b) * .5;
  }) || '';
  layout();
  viewer.contentWindow.labUpdate?.();
  if (!drag) save();
}
function selectSize(key) {
  if (key) dimensions(...key.split('x').map(Number));
  else $('w').select();
}
function step(delta) {
  const index = screens.indexOf(preset.value);
  const start = index < 0 ? (delta > 0 ? -1 : 0) : index;
  selectSize(screens[(start + delta + screens.length) % screens.length]);
}
function ratio(a, b) {
  if (!(a > 0 && b > 0)) return toast('请输入两个正数');
  const short = Math.min(w,h,Math.floor(8192 * Math.min(a,b) / Math.max(a,b)));
  const long = Math.round(short * Math.max(a,b) / Math.min(a,b));
  if (a >= b) dimensions(long, short);
  else dimensions(short, long);
}
$('define').onclick = () => $('custom').hidden = !$('custom').hidden;
$('apply').onclick = () => ratio(+$('rx').value, +$('ry').value);
$('ratio').onchange = e => {
  if (e.target.value) ratio(...e.target.value.split(':').map(Number));
};
preset.onchange = () => selectSize(preset.value);
$('prev').onclick = () => step(-1);
$('next').onclick = () => step(1);
$('rotate').onclick = () => dimensions(h,w);
$('w').onchange = $('h').onchange = () => dimensions(+$('w').value, +$('h').value);
zoom.onchange = () => { layout(); save(); };
new ResizeObserver(layout).observe(canvas);

const grip = $('grip');
grip.onpointerdown = e => {
  if (e.button !== 0) return;
  grip.setPointerCapture(e.pointerId);
  drag = {x:e.clientX, y:e.clientY, w, h, scale,
    dx:w*scale+48 < canvas.clientWidth ? 2 : 1, dy:h*scale+48 < canvas.clientHeight ? 2 : 1};
};
grip.onpointermove = e => {
  if (!drag) return;
  const clamp = n => Math.min(8192, Math.max(120, Math.round(n)));
  dimensions(clamp(drag.w + (e.clientX-drag.x)*drag.dx/drag.scale),
    clamp(drag.h + (e.clientY-drag.y)*drag.dy/drag.scale));
};
grip.onlostpointercapture = () => { drag = null; layout(); save(); };

function highlight() {
  for (const b of all('[data-style]')) b.setAttribute('aria-pressed', b.dataset.style === style);
  for (const b of all('[data-color]')) b.setAttribute('aria-pressed', b.dataset.color === color);
}
function preferences() {
  const portrait = h >= w;
  const edges = {
    none:[0,0,0,0], notch:portrait ? [47,0,34,0] : [0,47,21,47],
    island:portrait ? [59,0,34,0] : [0,59,21,59],
    bars:[24,0,24,0], pad:[24,0,20,0],
  };
  return {color, insets:edges[safe.value].map(n => n+'px'), city:sample.selectedOptions[0].textContent.split(' · ')[0]};
}
function sendInsets(city, insets) {
  viewer.contentWindow.postMessage({cmmTheme:true, city, keyboard:0, insets}, location.origin);
}
function appearance(doc) {
  if (doc !== viewer.contentDocument) return;
  const choice = doc.querySelector('input[name="appearance"]:checked')?.value;
  const mode = doc.documentElement.dataset.uiAppearance === 'dark' ? '深色' : '浅色';
  $('appearance').textContent = (choice === 'auto' ? '跟随浏览器' : '地图手动指定') + ' · 界面为' + mode +
    (sample.value === 'single' ? '。单主题仅切换界面。' : '。');
  $('follow').disabled = !choice || choice === 'auto';
}
function update() {
  highlight();
  viewer.contentWindow.labUpdate?.();
  save();
}
safe.onchange = update;
system.addEventListener('change', update);
for (const b of all('[data-color]')) b.onclick = () => { color = b.dataset.color; update(); };
$('follow').onclick = () => viewer.contentDocument.querySelector('input[name="appearance"][value="auto"]')?.click();

function report(doc, message) {
  if (doc !== viewer.contentDocument) return;
  const ready = message === '';
  $('notice').hidden = ready;
  $('notice').textContent = message;
  $('state').textContent = ready ? '可交互' : '加载失败';
  $('state').dataset.ok = ready;
  for (const b of all('[data-panel]')) b.disabled = !ready;
  if (ready) appearance(doc);
  layout();
}
function load() {
  highlight();
  save();
  $('notice').hidden = false;
  $('notice').textContent = '正在加载地图…';
  $('state').textContent = '加载中';
  $('state').dataset.ok = 'false';
  $('appearance').textContent = '在地图设置中选择跟随浏览器，可测试颜色变化。';
  $('follow').disabled = true;
  for (const b of all('[data-panel]')) b.disabled = true;
  viewer.contentWindow.location.replace('/frame?' + new URLSearchParams({style, sample:sample.value}));
  layout();
}
viewer.onload = () => {
  const doc = viewer.contentDocument;
  if (doc.URL !== 'about:blank' && !doc.querySelector('script[data-viewer]'))
    report(doc, doc.body.innerText || '预览页面加载失败，请检查 Viewer 文件。');
};
for (const b of all('[data-style]')) b.onclick = () => {
  if (style === b.dataset.style) return;
  style = b.dataset.style;
  load();
};
$('refresh').onclick = sample.onchange = load;
const library = () => {
  sidebar(true);
  sample.focus();
  toast('请在测试台选择地图样本，或打开本地 HTML。');
};
window.viewerLab = {preferences, sendInsets, appearance, report, library};
window.addEventListener('message', e => {
  if (e.origin !== location.origin || e.source !== viewer.contentWindow) return;
  if (e.data === 'cmm-ready') viewer.contentWindow.labUpdate?.();
  if (e.data === 'cmm-library') library();
  if (e.data === 'cmm-receive') toast('这里只模拟地图界面，不连接接收服务。');
});
$('open').onclick = () => $('file').click();
$('file').onchange = async e => {
  const file = e.target.files[0];
  if (!file) return;
  e.target.value = '';
  try {
    const html = await file.text();
    const marker = '<script>window.__CSL_SCENE__=';
    const start = html.indexOf(marker);
    const end = html.indexOf(';</script>', start + marker.length);
    if (start < 0 || end < 0) throw new Error('未找到 CMM 离线地图数据');
    window.viewerLab.localScene = html.slice(start + marker.length, end);
    sample.querySelector('[value="local"]')?.remove();
    sample.add(new Option(file.name, 'local'));
    sample.value = 'local';
    load();
  } catch (error) { toast(error.message); }
};

for (const b of all('[data-panel]')) b.onclick = () => {
  if (narrow.matches) sidebar(false);
  const doc = viewer.contentDocument;
  const settings = b.dataset.panel === 'settings';
  const toggle = doc.querySelector(settings ? '.map-settings' : '[aria-controls="preview-layer-panel"]');
  if (!toggle) return toast('当前界面没有此入口');
  if (toggle.getAttribute('aria-expanded') !== 'true') toggle.click();
  if (!settings) {
    const more = b.dataset.panel === 'more';
    const back = doc.querySelector('.preview-layer-back');
    if (back && more === back.hidden) (more ? doc.querySelector('.preview-layer-more') : back)?.click();
  }
};
function sidebar(open) {
  document.body.classList.toggle('wide', !open);
  $('sidebar').setAttribute('aria-expanded', open);
}
$('sidebar').onclick = () => sidebar(document.body.classList.contains('wide'));
narrow.onchange = () => sidebar(!narrow.matches);
$('fullscreen').hidden = !document.fullscreenEnabled;
$('fullscreen').onclick = async () => {
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await document.documentElement.requestFullscreen();
  } catch (error) { toast(error.message); }
};
$('copy').onclick = async () => {
  try {
    await navigator.clipboard.writeText(location.href);
    toast(sample.value === 'local' ? '已复制配置，本地文件需重新打开。' : '已复制尺寸、风格、浏览器颜色与样本链接。');
  } catch { toast('请从地址栏复制配置链接。'); }
};
sidebar(!narrow.matches);
const width = +params.get('w'), height = +params.get('h');
if (valid(width) && valid(height)) dimensions(width, height);
else dimensions(1280,800);
load();
