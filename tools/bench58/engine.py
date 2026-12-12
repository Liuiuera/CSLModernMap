"""Run each trial in its own process, using CMM's existing public test boundaries."""
import hashlib, io, json, os, sys, tempfile, time, traceback
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit
from urllib.request import url2pathname

version, grid, trial, dest = sys.argv[1:]
base = Path('ref-'+version, 'dev/CSLModernMapRenderer').resolve()
sys.path.insert(0, str(base))
from csmodernmap.cmm import load_document, DocumentSession
from csmodernmap.gui_render_worker import run_render_task
from csmodernmap.guir_backend import GuirBackend
from csmodernmap.preview_scene import PreviewSceneCompiler
from csmodernmap.ui_contracts import ContextMode
from csmodernmap.winui_engine import EngineServer
from csmodernmap.export import export_png
from PIL import Image

def run(tmp):
    result = dict(version=version, grid=grid, trial=trial, images={}, openings=[])
    def save():
        Path(dest).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    def timed(name, fn, *args, **kwargs):
        t = time.perf_counter()
        value = fn(*args, **kwargs)
        result[name] = round(1000*(time.perf_counter()-t), 3)
        return value
    path = Path(f'Grid{grid}.cmm').resolve()
    b = GuirBackend(SimpleNamespace(call_soon=lambda *_:1,call_later=lambda *_:1,cancel=lambda *_:None),settings_dir=tmp)
    server = EngineServer(io.StringIO(),io.StringIO(),b)
    doc = timed('parse',load_document,path)
    s = DocumentSession(doc)
    b.document,b.session,b.source_file=doc,s,str(path)
    b.layer_visibility.update(building=True,road=True,railway=True,label=True,poi=True)
    result['counts']={k:len(getattr(doc,k)) for k in ('networks','buildings','stops','transit_lines')}
    save()
    try:
        for i in range(6):
            params={'context':'normal','growthStage':None}
            if version=='main':params['profileTarget']='normal_png'
            t=time.perf_counter()
            server.dispatch('getExportProfile',params)
            mid=time.perf_counter()
            r=server.dispatch('getRangeProfile',{})
            end=time.perf_counter()
            raw=Path(url2pathname(urlsplit(r['previews']['world']).path)).read_bytes()
            result['overview']=hashlib.sha256(raw).hexdigest()
            result['openings'].append([round(1000*x,3) for x in (mid-t,end-mid,end-t)])
    except Exception:
        result['profile_error']=traceback.format_exc()
    save()
    bundles=[]
    try:
        style=b._preview_style()
        opts=b._preview_source_options()
        for phase in ('base','full'):
            bundles.append(timed(phase,PreviewSceneCompiler.compile_full,s,style,1,
                visibility=b.map_layer_visibility(),options={**opts,'phase':phase},previous=bundles[-1] if bundles else None))
        assert bundles[-1].manifest['completion']=='complete'
        result['sources']=sorted(bundles[-1].manifest['sources'])
    except Exception:
        result['preview_error']=traceback.format_exc()
    save()
    for size in ([4096,8192] if grid=='49' else [4096]):
        job,_,_=timed('snapshot'+str(size),server._capture_output_snapshot,ContextMode.NORMAL,'PNG',{'output':{'size':size}})
        job['final_png']=True
        for icons in ((True,) if version=="fixed" else (False,True)):
            key=str(size)+('-poi' if icons else '-noPoi')
            layers=[k for k in job['layers'] if icons or k!='poi']
            image=result['images'][key]={'aa':job['aa'],'layers':layers}
            try:
                start=time.perf_counter()
                o=run_render_task({**job,'layers':layers},session=s.for_background_render())
                rendered=time.perf_counter()
                filename=tmp/'map.png'
                export_png(o['image'],str(filename))
                end=time.perf_counter()
                image.update(render=round(1000*(rendered-start),2),encode=round(1000*(end-rendered),2),
                             total=round(1000*(end-start),2),sha=hashlib.sha256(filename.read_bytes()).hexdigest(),
                             stats={k:v for k,v in o['stats'].items() if isinstance(v,(int,float,bool))})
                assert o['image'].size==(size,size)
                o['image'].close()
                del o
            except Exception:
                image['error']=traceback.format_exc()
            save()
    for bundle in reversed(bundles):bundle.close()
    b.close()
    server._preview_files.cleanup()

if __name__=='__main__':
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp))
