"""WKWebView: production poller and app wiring, mocked read-only task states."""
from pathlib import Path
import subprocess
import sys
import tempfile

root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2]
source = (root/'static/app.js').read_text()
start = source.index('function visibleMaterialContext()')
wiring = source[start:source.index('window.WorkbenchScriptContext =', start)]
js = '''
let materialStateSync=null, pendingScriptId='', activeAccountId='a', activeScriptId='one', createViewActive=false;
const workspaceContent=document.createElement('section'),taskWorkspace=document.createElement('section');
const titleStage=document.createElement('section'),coverStage=document.createElement('section');
for(const panel of [workspaceContent,taskWorkspace,titleStage,coverStage]) document.body.append(panel);
titleStage.hidden=true;coverStage.hidden=true;
const documentIsHidden=()=>false;
let coverEditVersion=0,coverSavedVersion=0,coverStateReadVersion=0,coverGenerationRequestSequence=0;
let coverDemo={generationVersion:0},coverManualTitleContext='',coverSubmittingRequests=new Map();
let titleMutationVersion=0,titleMutationKind='',titleStateRequestVersion=0;
let titleStateLoading=false,titleStateLoadError='',coverStateLoading=false,coverStateLoadError='';
const clearTitleGenerationPoll=()=>{},stopCoverGenerationPolling=()=>{};
const renderTitleState=()=>{},renderCoverGenerateControl=()=>{},renderCoverTitleGenerateControl=()=>{};
let response={state:{items:[]},generation:{status:'idle'}}, applied=null, reads=0;
const readJson=async r=>r;
const fetch=async (url,options)=>{if(options.method)throw Error('unexpected write');reads++;return structuredClone(response)};
const applyTitleState=state=>{applied={state}},applyTitleSource=()=>{},applyTitleGeneration=g=>{applied.generation=g};
const applyCoverStatePayload=(payload)=>{applied=payload};
const timers=new Map();let timerId=0;
const originalFactory=window.createMaterialStateSync;
window.createMaterialStateSync=options=>originalFactory({...options,
 setTimer:(fn,ms)=>{const id=++timerId;timers.set(id,fn);return id},clearTimer:id=>timers.delete(id)});
''' + wiring + '''
const check=(value,message)=>{if(!value)throw Error(message)};
const settle=()=>new Promise(r=>setTimeout(r,0));
async function step(){check(timers.size===1,'single timer');const [id,fn]=timers.entries().next().value;timers.delete(id);fn();await settle()}
(async()=>{
 check(reads===0,'workflow panel does not poll');
 titleStage.hidden=false;await settle();check(reads===1,'enter title immediately reads');
 response={state:{items:[]},generation:{status:'running'}};await step();check(applied.generation.status==='running','running title');
 response={state:{items:['new title']},generation:{status:'success'}};await step();check(applied.state.items[0]==='new title','completed title');
 titleStage.hidden=true;coverStage.hidden=false;await settle();check(applied.generation.status==='success','enter cover refreshes');
 response={state:{results:[{aspect:'3:4',status:'success'},{aspect:'4:3',status:'running'}]},generation:{status:'running'}};
 await step();check(applied.state.results.length===2 && applied.generation.status==='running','partial cover');
 response.generation.status='failed';await step();check(applied.generation.status==='failed','failed task');
 response.generation.status='success';await step();check(applied.generation.status==='success','completed cover');
 coverStage.hidden=true;await settle();check(timers.size===0,'leave cancels');
 const before=reads;coverStage.hidden=false;await settle();check(reads===before+1,'reenter immediately reads');
 window.testResult={ok:true,reads};
})().catch(e=>window.testResult={ok:false,error:e.stack});
'''
swift = '''import AppKit
import WebKit
let app=NSApplication.shared;app.setActivationPolicy(.accessory)
let web=WKWebView(frame:NSRect(x:0,y:0,width:900,height:600))
let window=NSWindow(contentRect:web.frame,styleMask:[.titled],backing:.buffered,defer:false);window.contentView=web;window.makeKeyAndOrderFront(nil)
let url=URL(fileURLWithPath:CommandLine.arguments[1]);web.loadFileURL(url,allowingReadAccessTo:url.deletingLastPathComponent())
Timer.scheduledTimer(withTimeInterval:0.1,repeats:true){_ in web.evaluateJavaScript("window.testResult || null"){v,e in if let result=v as? [String:Any] {print(String(data:try! JSONSerialization.data(withJSONObject:result),encoding:.utf8)!);exit(result["ok"] as? Bool == true ? 0 : 1)}}}
DispatchQueue.main.asyncAfter(deadline:.now()+20){exit(2)};app.run()
'''
with tempfile.TemporaryDirectory() as tmp:
    p=Path(tmp)
    (p/'sync.js').write_bytes((root/'static/material-state-sync.js').read_bytes())
    (p/'test.js').write_text(js)
    (p/'test.html').write_text('<body><script src="sync.js"></script><script src="test.js"></script></body>')
    (p/'main.swift').write_text(swift)
    subprocess.run(['xcrun','swiftc',str(p/'main.swift'),'-o',str(p/'test')],check=True)
    subprocess.run([str(p/'test'),str(p/'test.html')],check=True,timeout=25)
print('PASS: WKWebView material sync initialization and task transitions')
