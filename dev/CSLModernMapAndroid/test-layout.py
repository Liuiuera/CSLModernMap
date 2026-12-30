from playwright.sync_api import sync_playwright
from mmap import mmap, ACCESS_READ
import os
from pathlib import Path
import base64
import gzip
from urllib.parse import parse_qs, unquote, urlparse
base = Path(__file__).resolve().parent
out = base/'build/screenshots'
out.mkdir(parents=True, exist_ok=True)
index = base/'build/phone/assets'
if not os.environ.get('CMM_QUAN_HTML'):
    raise SystemExit('Set CMM_QUAN_HTML to a local 泉都 HTML export before running layout checks.')
with Path(os.environ['CMM_QUAN_HTML']).open('rb') as src:
    with mmap(src.fileno(), 0, access=ACCESS_READ) as html:
        marker = b'<script type="application/json" id="cmm-scene">'
        start = html.find(marker)
        assert start >= 0
        start += len(marker)
        end = html.find(b'</script>', start)
        assert end > start
        scene = bytes(html[start:end])
        chunks = {}
        chunk_open = b'<script type="application/octet-stream" data-cmm-chunk="'
        pos = end + len(b'</script>')
        while True:
            c_start = html.find(chunk_open, pos)
            if c_start < 0:
                break
            id_start = c_start + len(chunk_open)
            id_end = html.find(b'">', id_start)
            c_id = bytes(html[id_start:id_end]).decode('ascii')
            b_start = id_end + 2
            b_end = html.find(b'</script>', b_start)
            chunks[c_id] = bytes(html[b_start:b_end])
            pos = b_end + len(b'</script>')
def local(r):
    u=urlparse(r.request.url)
    k=u.path.lstrip('/')
    if u.netloc!='appassets.androidplatform.net': return r.abort()
    if k in ('current/scene.json', 'incoming/scene.json'): return r.fulfill(content_type='application/json',body=scene)
    if k.startswith(('current/chunks/', 'incoming/chunks/')):
        cid = unquote(k.split('/chunks/', 1)[1])
        if cid not in chunks: return r.abort()
        if cid.startswith('tile:'):
            query = parse_qs(u.query)
            offset, length = (int(query[key][0]) for key in ('offset', 'length'))
            return r.fulfill(content_type='text/plain', body=chunks[cid][offset:offset+length])
        raw = base64.b64decode(chunks[cid])
        if cid.startswith(('image:', 'paired-image:')):
            return r.fulfill(content_type='image/png', body=raw)
        return r.fulfill(content_type='application/json', body=gzip.decompress(raw))
    if k in ['index.html','preview-errors.js','boot.js','assets/phone.js','assets/phone.css','assets/maplibre-gl-csp-worker.js']: return r.fulfill(path=index/k)
    r.abort()
with sync_playwright() as tool:
    b=tool.chromium.launch(args=['--enable-unsafe-swiftshader'])
    p=b.new_page(viewport={'width':360,'height':720},is_mobile=True,has_touch=True,locale='zh-CN',device_scale_factor=1,service_workers='block')
    p.route('**/*',local)
    p.set_default_timeout(30000)
    p.on('console',lambda m:print(m.text[:120], flush=True) if m.text.startswith("CMM") or m.type=='error' else None)
    p.on('pageerror',lambda m:print(str(m)[:150], flush=True))
    errors=[]
    p.on('pageerror',lambda e:errors.append(str(e)[:150]))
    p.goto('https://appassets.androidplatform.net/index.html')
    tap=lambda s:p.locator(s).first.tap()
    def check(name,selectors,scroll_parent=None):
        p.wait_for_timeout(480)
        data=p.evaluate("""([s,sp])=>[...document.querySelectorAll(s)].filter(it=>it.getClientRects().length).map(it=>{
          if (sp) it.scrollIntoView({block:'center',inline:'nearest'});
          const r=it.getBoundingClientRect();return [it.ariaLabel||it.innerText.slice(0,14),r.left>=-1&&r.right<=innerWidth+1&&r.top>=-1&&r.bottom<=innerHeight+1&&it.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),Math.round(r.width),Math.round(it.scrollWidth)]})""",[selectors,scroll_parent])
        print(name,data,flush=True)
        p.screenshot(path=out/('width-'+name+'.png'))
        assert all(r[1] for r in data) and data
    p.wait_for_selector('.navigation-control>button', timeout=120000)
    for _ in range(240):
        if p.evaluate("window.__CSL_NATIVE_CAMERA__?.().limit != null"): break
        p.wait_for_timeout(250)
    else: raise AssertionError('Map camera did not lock')
    def camera_inside():
        camera = p.evaluate('window.__CSL_NATIVE_CAMERA__()')
        bounds, view = camera['limit'], camera['visible']
        print('viewport', p.viewport_size, 'zoom', round(camera['zoom'],3), 'bounds', view,flush=True)
        assert all(bounds[0][i]-1e-7 <= view[0][i] < view[1][i] <= bounds[1][i]+1e-7 for i in (0,1))
    camera_inside()
    tap('.map-settings')
    assert p.locator('[data-menu-key="map_cmmHome"]').is_visible()
    check('appearance','.map-menu input[name=appearance]')
    tap('.map-settings')
    tap('#preview-layers>button')
    modes = ['flat', 'buildings']
    if b'"preview3d":' in scene:
        modes.append('terrain')
    assert p.locator('#preview-layer-panel input[name=explore]:visible').evaluate_all(
        'inputs => inputs.map(i=>i.value)') == modes
    check('explore-views','#preview-layer-panel input[name=explore]')
    tap('.preview-layer-more')
    assert p.evaluate('window.cmmBack()') and p.locator('.preview-layer-more').is_visible()
    assert p.evaluate('window.cmmBack()')
    tap('.map-settings')
    tap('button[aria-label=内容缩放]')
    for w,h in [(320,620),(412,830),(753,393),(360,720)]:
        p.set_viewport_size({'width':w,'height':h})
        check(f'sizes-{w}', '.map-sizes input,.map-sizes button', scroll_parent='.map-menu' if h < 450 else None)
        camera_inside()
    assert p.evaluate('window.cmmBack() && window.cmmBack()')
    tap('.map-settings')
    tap('button[aria-label=回到初始视角]')
    p.wait_for_timeout(800)
    camera_inside()
    check('home','.map-settings,.map-compass,#preview-layers>button,.navigation-control>button:first-child')
    tap('[data-category=map_park]')
    p.wait_for_selector('.preview-search-option')
    assert p.evaluate('window.cmmBack()') and not p.locator('.preview-search-results').is_visible()
    tap('.navigation-control>button')
    for key,value in [('origin','泉都大学'),('destination','泉都动物园')]:
        p.locator('#navigation-'+key).fill(value)
        tap('#navigation-place-results [role=option]')
        p.wait_for_timeout(700)
    p.wait_for_selector('.navigation-simulate')
    controls='.navigation-heading-actions button,.navigation-modes button,.navigation-tools button,.navigation-pin'
    check('360car',controls+', .navigation-simulate')
    for w,h in [(753,393),(1280,800),(360,720)]:
        p.set_viewport_size({'width':w,'height':h})
        check(f'route-{w}',controls+', .navigation-simulate')
        assert p.locator('#navigation-origin').input_value()=='泉都大学'
        assert p.locator('#navigation-destination').input_value()=='泉都动物园'
        if w>=672:
            assert p.locator('.navigation-panel').bounding_box()['width']<w/2
    tap('.navigation-preferences-toggle')
    check('360pref',controls)
    tap('[data-mode=transit]')
    p.wait_for_selector('.navigation-choice')
    check('360bus',controls)
    p.set_viewport_size({'width':320,'height':620})
    tap('.navigation-fit')
    check('320bus',controls)
    tap('[data-mode=drivingMode]')
    p.wait_for_selector('.navigation-simulate')
    tap('.navigation-simulate')
    p.wait_for_timeout(1700)
    tap('.navigation-simulation-play')
    check('320sim','.map-exit,.navigation-simulation-play,.navigation-simulation-settings-toggle')
    camera_inside()
    tap('.navigation-simulation-settings-toggle')
    check('320opts','.map-dismiss,.navigation-simulation-settings-toggle,.map-cards input,.map-tuning input,.map-extras button')
    def card_settings():
        return p.evaluate("""() => {
          const root=document.querySelector('.navigation-simulation-settings');
          const values=Array.from(root.querySelectorAll('input[type=radio]:checked'),i=>i.value);
          return [values,root.scrollWidth-root.clientWidth,root.scrollHeight-root.clientHeight,root.querySelector('.map-speed output').value]
        }""")
    assert card_settings()[:2] == [['buildings','heading','standard'],0]
    assert p.locator('.navigation-simulation-options input[name=view]').evaluate_all(
        'inputs => inputs.map(i=>i.value)') == ['flat', 'tilt', 'buildings']
    for key,speed in [('slow',150),('fast',600),('fastest',1200),('standard',300)]:
        tap('input[name=speed][value='+key+']')
        assert card_settings()[-1]==str(speed)+' km/h'
    tap('input[value=custom]')
    custom=p.locator('.map-speed input')
    custom.fill('0')
    assert not custom.evaluate('el=>el.checkValidity()')
    custom.fill('85.5')
    assert custom.evaluate('el=>el.checkValidity()') and card_settings()[-1]=='85.5 km/h'
    tap('input[value=standard]')
    assert not custom.is_visible()
    tap('input[name=view][value=flat]')
    tap('input[value=north]')
    assert card_settings()[0]==['flat','north','standard']
    tap('input[name=view][value=tilt]')
    assert card_settings()[0]==['tilt','north','standard']
    tap('input[name=view][value=buildings]')
    tap('input[value=heading]')
    assert card_settings()[0]==['buildings','heading','standard']
    for w,h in [(347,683),(412,830),(753,393),(360,425)]:
        p.set_viewport_size({'width':w,'height':h})
        check(f'{w}x{h}', '.map-dismiss,.navigation-simulation-settings-toggle,.map-exit,.navigation-simulation-play')
        print('cards',card_settings(),flush=True)
        assert card_settings()[1]==0
        camera_inside()
        if w>=672:
            assert card_settings()[2] == 0
        assert p.evaluate("""() => {
          const [header,settings,footer]=['.navigation-simulation-instruction','.navigation-simulation-settings','.navigation-simulation-footer'].map(s=>document.querySelector(s).getBoundingClientRect());
          const separate=r=>r.bottom<=settings.top || settings.bottom<=r.top || r.right<=settings.left;
          return separate(header) && separate(footer) && footer.bottom <= innerHeight + 1 &&
            settings.top>=0 && settings.bottom<=innerHeight && settings.left>=0 && settings.right<=innerWidth;
        }""")
    p.set_viewport_size({'width':753,'height':393})
    tap('[data-simulation-key=overview]')
    assert card_settings()[0][0]=='flat'
    p.wait_for_timeout(700)
    check('landscape-overview','.navigation-pin,.navigation-simulation-settings-toggle,.map-exit')
    print('page errors',errors,flush=True)
    assert not errors
    b.close()
