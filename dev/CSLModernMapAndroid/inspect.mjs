import {execFileSync} from 'node:child_process';
const device = process.env.ANDROID_SERIAL ? ['-s', process.env.ANDROID_SERIAL] : ['-e'];
const adb = (...args) => execFileSync('adb.exe', [...device, ...args], {encoding: 'utf8'}).trim();
if (adb('shell', 'getprop', 'ro.kernel.qemu') !== '1') throw Error('Expected an Android emulator');
const pid=adb("shell","pidof","dev.cslmodernmap.maptest");
const port=adb("forward","tcp:0","localabstract:webview_devtools_remote_"+pid);
let ws;
try{
 const list=await (await fetch("http://127.0.0.1:"+port+"/json/list")).json();
 const page=list.find(x=>x.url==="https://appassets.androidplatform.net/index.html");
 if(!page) throw Error("No test map WebView");
 ws=new WebSocket(page.webSocketDebuggerUrl);
 await new Promise((ok,fail)=>{ws.onopen=ok;ws.onerror=fail;});
 let id=0;
 function call(method,params){return new Promise((ok,fail)=>{
   const timer=setTimeout(()=>fail(Error("timeout: "+method)),5000);
   ws.onmessage=e=>{let msg=JSON.parse(e.data);if(msg.id!==id)return;clearTimeout(timer);if(msg.error) fail(Error(msg.error.message));else ok(msg.result)};
   ws.send(JSON.stringify({id:++id,method,params}));
 })}
 async function view(expression){
    const r=await call("Runtime.evaluate",{expression,returnByValue:true});
    if(r.exceptionDetails)throw Error(r.exceptionDetails.text);
    return r.result.value;
 }
 const [action,txt]=process.argv.slice(2);
 if(action==='cards'){
    try {
      for(const [width,height] of [[320,620],[347,683],[412,830],[360,425],[753,393]]){
        await call('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile:true});
        await new Promise(r=>setTimeout(r,700));
        const result=await view(`(()=>{
          const get=s=>document.querySelector(s), box=s=>get(s).getBoundingClientRect();
          const panel=get('.navigation-simulation-settings'), b=panel.getBoundingClientRect();
          const separate=r=>r.right<=b.left || r.bottom<=b.top || b.bottom<=r.top;
          const visible=[...panel.querySelectorAll('input:not(:disabled),button')].every(it=>{
            const r=it.getBoundingClientRect();
            return it.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
          });
          return {width:innerWidth,height:innerHeight,visible,overflow:panel.scrollWidth-panel.clientWidth,
            scroll:panel.scrollHeight-panel.clientHeight,separate:separate(box('.navigation-simulation-instruction'))&&separate(box('.navigation-simulation-footer'))};
        })()`);
        console.log(result);
        if(result.width!==width||result.height!==height||result.overflow||!result.separate) throw Error('Card placement');
        if(!result.visible){
          const reachable=await view(`(()=>{
            const panel=document.querySelector('.navigation-simulation-settings');
            const ok=[...panel.querySelectorAll('input:not(:disabled),button')].every(it=>{
              it.scrollIntoView({block:'center'});
              const r=it.getBoundingClientRect();
              return it.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
            });
            panel.scrollTop=0;
            return ok;
          })()`);
          console.log('Reachable by scrolling', reachable);
          if(!reachable||height!==425) throw Error('Cannot reach card');
        }
      }
    } finally {await call('Emulation.clearDeviceMetricsOverride',{})}
 }
 if(action==='camera') console.log(await view("JSON.stringify(window.__CSL_NATIVE_CAMERA__?.())"));
 if(action==='intro'){
    const start=Date.now();
    let prior;
    while(Date.now()-start<25000){
       const c=await view("window.__CSL_NATIVE_CAMERA__?.()");
       if(c && (!prior || c.zoom!==prior.zoom || !!c.limit!==!!prior.limit)) {
          console.log(Date.now()-start, c.zoom.toFixed(4),c.moving?'moving':'still',c.limit?'bounded':'opening');
          prior=c;
       }
       if(c?.limit&&!c.moving) break;
       await new Promise(r=>setTimeout(r,90));
    }
    if (!prior?.limit) throw Error('Map did not settle');
 }
 if(action==='state') console.log(await view(`(() => {
  const visible=s=>!!document.querySelector(s)?.getClientRects().length;
  const state={sizes:'.phone-sizes',menu:'.phone-menu',layers:'#preview-layer-panel',search:'.preview-search-results',station:'.preview-transit-details',
    navSettings:'.navigation-simulation-settings',simulate:'.navigation-simulation-footer',places:'.navigation-place-results',prefs:'.navigation-driving-preferences',
    busPrefs:'.navigation-transit-options',itinerary:'.navigation-transit-details',steps:'.navigation-steps[open]',plan:'.navigation-panel',
    drive:'.navigation-simulate',transit:'.navigation-choice',map:'.navigation-control > button:first-child'};
  return Object.keys(state).filter(k=>visible(state[k])).join(' ');
 })()`));
 if (action==='tap'||action==='rect') {
   const shape=JSON.parse(page.description);
   const points=await view('Array.from(document.querySelectorAll('+JSON.stringify(txt)+')).filter(x=>x.getClientRects().length).map(x=>{const r=x.getBoundingClientRect();return {name:x.ariaLabel||x.textContent.slice(0,24),x:r.x,y:r.y,w:r.width,h:r.height,enabled:!x.disabled,top:x.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))}})');
   if(action==='tap'){
     const p=points[0];
     if(!p?.enabled||!p.top)throw Error("Unavailable: "+txt+" "+JSON.stringify(p));
     const dpr=await view("devicePixelRatio");
     adb("shell","input","tap",String(Math.round(shape.screenX+(p.x+p.w/2)*dpr)),String(Math.round(shape.screenY+(p.y+p.h/2)*dpr)));
   } else console.log(JSON.stringify(points));
 }
 if(action==='type'){
   const field=await view("document.activeElement.tagName");
   if(field!=='INPUT')throw Error('No active field: '+field);
   await call('Input.insertText',{text:txt});
   await new Promise(r=>setTimeout(r,500));
 }
 if(!action) console.log(await view('JSON.stringify({size:[innerWidth,innerHeight],focus:document.activeElement.id||document.activeElement.tagName,error:document.querySelector("#status").textContent,fields:Array.from(document.querySelectorAll("input")).filter(x=>x.getClientRects().length).map(x=>[x.id,x.value]),body:document.body.innerText.slice(0,550)})'));
} finally {ws?.close(); adb("forward","--remove","tcp:"+port)}
