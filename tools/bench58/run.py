"""Single-use Windows benchmark. Only the two pinned job checkouts are instrumented."""
from pathlib import Path
from statistics import median
import hashlib,json,os,platform,shutil,subprocess,sys,time,traceback
import psutil
from instrument import stage

root=Path.cwd()
tools=Path(__file__).resolve().parent
out=root/'bench-results'
out.mkdir(exist_ok=True)
py=sys.executable
versions=['main','pr58']
def client(v):return root/('ref-'+v)/'dev'/'CSLModernMapRenderer'
def log(*args):print(*args,flush=True)
def write(p,d):p.write_text(json.dumps(d,ensure_ascii=False,indent=2),encoding='utf-8')
def launch(label,cmd,env,limit):
    log('START',label)
    begin=time.perf_counter()
    peak=cpu=0
    clocks={}
    with (out/(label+'.log')).open('w',encoding='utf-8') as stream:
        p=psutil.Popen(cmd,env=env,stdout=stream,stderr=subprocess.STDOUT)
        while p.poll() is None:
            try: family=[p]+p.children(recursive=True)
            except psutil.Error:break
            rss=0
            for q in family:
                try:
                    usage=q.cpu_times()
                    clocks[q.pid]=usage.user+usage.system
                    rss+=q.memory_info().rss
                except psutil.Error:pass
            peak=max(peak,rss)
            if time.perf_counter()-begin>limit:
                subprocess.run(['taskkill','/PID',str(p.pid),'/T','/F'])
                break
            time.sleep(.2)
        code=p.wait(timeout=15)
    metrics=dict(exit=code,wall=round(time.perf_counter()-begin,3),cpu=round(sum(clocks.values()),2),peakSumRSSMiB=round(peak/2**20,1))
    write(out/(label+'.resources.json'),metrics)
    log('FINISH',label,metrics)
    if code:log((out/(label+'.log')).read_text(encoding='utf-8',errors='replace')[-1200:])
    return code
def build(v):
    w=client(v)/'winui'
    stage(w)
    subprocess.run(['dotnet','build',str(w/'CSLModernMapWinUI.csproj'),'-c','Release','--nologo','-v:q'],cwd=client(v).parents[1],check=True)
    return next((w/'bin/Release').rglob('CSLModernMapRenderer.exe'))
def windows(v,exe,mode,n,compiled=None):
    for auto in (True,False):
        label=f'ui-{mode}-{v}-{n}'+('' if auto else '-basic')
        folder=root/('user-'+label)
        folder.mkdir(exist_ok=True)
        write(folder/'preview-startup.json',dict(autoPreview=auto))
        file=out/(label+'.jsonl')
        env=dict(os.environ,CSLMM_USER_DATA_DIR=str(folder),CMM_BENCH_LOG=str(file),WEBVIEW2_USER_DATA_FOLDER=str(folder/'wv'))
        if compiled:env['CSLMM_ENGINE_EXE']=str(compiled)
        code=launch(label,[str(exe),str(root/f'Grid{n}.cmm')],env,450)
        if file.exists():
            lines=file.read_text(encoding='utf-8-sig').splitlines()
            for line in lines: log(label,line[:850])
            if any('"success":true' in line for line in lines):return
        trace=Path(os.environ['LOCALAPPDATA'])/'CSLModernMap/logs/winui-startup.log'
        if trace.exists():
            text=trace.read_text(encoding='utf-8',errors='replace')[-7500:]
            (out/(label+'.trace')).write_text(text,encoding='utf-8')
            log(text[-1250:])
    raise RuntimeError('no successful WinUI frames: '+v)
def compile_engine(v):
    c=client(v)
    subprocess.run([py,'build_nuitka.py','--mode','standalone','--skip-viewer'],cwd=c,check=True,timeout=2400)
    return next((c/'dist/nuitka').glob('*.dist/CSLModernMapEngine.exe'))
issues=[]
def attempt(fn,*args):
    try:return fn(*args)
    except Exception:
        reason=traceback.format_exc()
        log(reason)
        issues.append(reason)
        write(out/'issues.json',issues)
def main():
    log(platform.platform(),platform.processor(),psutil.cpu_count(),psutil.virtual_memory().total,sys.version)
    for v in versions:
        log(v,subprocess.check_output(['git','rev-parse','HEAD'],cwd='ref-'+v,text=True).strip())
    for n in (49,101):
        subprocess.run([py,str(tools/'grid.py'),str(n)],check=True)
    apps={v:attempt(build,v) for v in versions}
    for n in (49,101):
        for v in versions if n==49 else versions[::-1]:
            if apps[v]:attempt(windows,v,apps[v],'source',n)
    # Separate one-line repair in a third copy. Original engines stay unchanged.
    dst=client('fixed')
    shutil.copytree(root/'ref-pr58',root/'ref-fixed',ignore=shutil.ignore_patterns('.git','bin','obj','node_modules','dist','__pycache__'))
    poi=dst/'csmodernmap/layers/poi_icon_layer.py'
    old=poi.read_text('utf-8')
    needle='        box = (x + visible[0] - pad'
    assert old.count(needle)==1
    poi.write_text(old.replace(needle,'        visible = icon_img.getbbox() or (0, 0, icon_img.width, icon_img.height)\n'+needle),encoding='utf-8')
    orders=[['main','pr58','fixed'],['pr58','fixed','main'],['fixed','main','pr58']]
    for trial,order in enumerate(orders,1):
        for n in (49,101):
            for v in order:
                label=f'engine-{n}-{trial}-{v}'
                path=out/(label+'.json')
                code=attempt(launch,label,[py,str(tools/'engine.py'),v,str(n),str(trial),str(path)],dict(os.environ,CSLMM_USER_DATA_DIR=str(root/label)),750)
                if code or not path.exists():
                    issues.append('failed '+label)
                    continue
                d=json.loads(path.read_text('utf-8'))
                log('RESULT',label,d.get('parse'),d.get('base'),d.get('full'),d['openings'],
                    {k:(x.get('total'),x.get('sha'),x.get('error','').splitlines()[-1:]) for k,x in d['images'].items()})
                if d.get('preview_error') or d.get('profile_error') or not d['images']:issues.append('incomplete '+label)
                for k,x in d['images'].items():
                    if 'error' in x and not (v=='pr58' and k.endswith('-poi') and 'visible' in x['error']):
                        issues.append(label+' '+k+' '+x['error'][-200:])
    for v in versions:
        log('Nuitka',v,shutil.disk_usage(root))
        engine=attempt(compile_engine,v)
        if engine and apps[v]:attempt(windows,v,apps[v],'nuitka',49,engine)
    if issues:
        write(out/'issues.json',issues)
        raise RuntimeError('Partial results: check issues.json')
if __name__=='__main__':main()
