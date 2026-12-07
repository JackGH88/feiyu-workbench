const {test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const source=fs.readFileSync('static/app.js','utf8');
const body=source.slice(source.indexOf('async function selectScript('),source.indexOf('\nasync function pollTask('));
const tick=()=>new Promise(r=>setImmediate(r));
const deferred=()=>{let resolve;const promise=new Promise(r=>resolve=r);return {promise,resolve}};
function setup(prepare){
 // The extracted selector also pauses the optional material-state poller.
 const c={scriptSwitchSequence:0,window:{WorkbenchPlugins:{prepareScriptContext:prepare}},activeAccountId:'a',activeScriptId:'old',activeScript:{id:'old'},publishNavigationSnapshot:null,publishAssets:{},pendingScriptId:null,scripts:[],hasPendingPublishDrafts:()=>false,fetch:async url=>({json:async()=>({script:{id:url.split('/')[3],accountId:'a',source:'blank'}})}),readJson:r=>r.json(),loadTitleStateForScript:async()=>{}};
 for(const name of ['resetDeleteScriptControl','resetWritingStateForScript','resetPublishContext','resetRewriteDraftSaveSession','loadCoverStateForScript','saveWorkspaceActiveSelection','renderPublishAutomation','configureBlankEditor','resetEditorScrollPositions','renderRewriteDraft','setDemoTaskState','renderScriptList','renderPublishAssets','renderPublishDraft','renderDeleteScriptControl'])c[name]=()=>{};
 c.materialStateSync=null;
 vm.createContext(c);vm.runInContext(body,c);return c;
}
test('plugin preparation runs in parallel and never delays panel commit',async()=>{
 const d=deferred(),seen=[],c=setup(next=>{seen.push(next.scriptId);return d.promise});
 const p=c.selectScript('new');await tick();assert.deepEqual(seen,['new']);
 assert.equal(c.activeScriptId,'new');assert.equal(c.pendingScriptId,null);d.resolve();await p;
});
test('A-B-A and changed-account responses never commit an older selection',async()=>{
 const c=setup(async()=>{}),requests=[];
 c.fetch=url=>{const d=deferred();requests.push({id:url.split('/')[3],...d});return d.promise;};
 const p=c.selectScript('one');const q=c.selectScript('two');const r=c.selectScript('one');await tick();
 const reply=(i,title)=>requests[i].resolve({json:async()=>({script:{id:requests[i].id,accountId:'a',source:'blank',title}})});
 reply(0,'stale');await p;assert.equal(c.activeScriptId,'old');reply(2,'latest');await r;reply(1,'middle');await q;assert.equal(c.activeScript.title,'latest');
 const x=c.selectScript('three');await tick();c.activeAccountId='b';reply(3,'wrong account');await x;assert.equal(c.activeScript.title,'latest');
});
test('host without preparation hook retains existing script navigation',async()=>{const c=setup(undefined);await c.selectScript('new');assert.equal(c.activeScriptId,'new');});

const host=fs.readFileSync('static/plugin-host.js','utf8');
test('host prepares visible or remembered stages, ignores inactive unrelated stages and handles failures',async()=>{
 const calls=[],c={stageSelections:new Map([['key','remembered']]),stageSelectionKey:()=> 'key',isAvailable:id=>id!=='disabled',stages:new Map(),localStorage:{getItem:()=>null}};
 for(const id of ['visible','remembered','other','legacy','disabled'])c.stages.set(id,{pluginId:id,panel:{hidden:id!=='visible'},prepareContext:id==='legacy'?undefined:next=>{calls.push([id,next.scriptId]);if(id==='visible')throw Error('offline')}});
 vm.createContext(c);vm.runInContext(host.slice(host.indexOf('  async function prepareScriptContext('),host.indexOf('  function showStage(')),c);await c.prepareScriptContext({scriptId:'new'});assert.deepEqual(calls,[['remembered','new']]);
});
test('remembered plugin preview opens before panel-state without committing context',async()=>{
 const calls=[],entry={pluginId:'heygen',panel:{hidden:true},button:{hidden:false,classList:{toggle(){},add(){},remove(){}}},previewContext:()=>calls.push('preview'),prepareContext:()=>calls.push('prepare')};
 const c={stageSelections:new Map([['key','heygen']]),stageSelectionKey:()=> 'key',isAvailable:()=>true,stages:new Map([['heygen',entry]]),localStorage:{getItem:()=>null},hostStageSections:()=>[],document:{querySelectorAll:()=>[]},window:{WorkbenchScriptNavigation:{previewPlugin:()=>calls.push('host-preview')}}};
 vm.createContext(c);vm.runInContext(host.slice(host.indexOf('  async function prepareScriptContext('),host.indexOf('  function showStage(')),c);
 const pending=c.prepareScriptContext({scriptId:'new'});
 assert.equal(entry.panel.hidden,false);assert.deepEqual(calls.slice(0,2),['host-preview','preview']);await pending;
});
