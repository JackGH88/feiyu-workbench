const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const code = fs.readFileSync('static/material-state-sync.js','utf8');
const tick = () => new Promise(resolve => setImmediate(resolve));
function setup(read = async () => ({status:'idle'})) {
  const box={window:{},AbortController,setTimeout,clearTimeout};vm.runInNewContext(code,box);
  let owner={accountId:'a',scriptId:'one',stage:'title'}, next=0;
  const timers=new Map(),applied=[],statuses=[],calls=[];
  const sync=box.window.createMaterialStateSync({context:()=>owner,
    read:(o,signal)=>{calls.push({o,signal});return read(o,signal)},
    apply:(o,p)=>applied.push([o,p]),status:(o,s)=>statuses.push([o,s]),
    setTimer:(f,ms)=>{const id=++next;timers.set(id,{f,ms});return id},clearTimer:id=>timers.delete(id)});
  return {sync,timers,applied,statuses,calls,setOwner:v=>owner=v,
    run:async()=>{const [id,t]=timers.entries().next().value;timers.delete(id);t.f();await tick()}};
}
test('enter immediately, idle discovers later start and completion using one timer',async()=>{
 let state='idle';const h=setup(async()=>({status:state}));h.sync.sync();await tick();
 assert.equal(h.calls.length,1);assert.equal(h.statuses[0][1].loading,true);
 h.sync.sync();assert.equal(h.timers.size,1);
 state='running';await h.run();assert.equal(h.applied.at(-1)[1].status,'running');
 state='success';await h.run();assert.equal(h.applied.at(-1)[1].status,'success');assert.equal(h.timers.size,1);
});
test('switching context aborts and ignores late responses, including same script on another account',async()=>{
 const waits=[];const h=setup(()=>new Promise(resolve=>waits.push(resolve)));
 h.sync.sync();h.setOwner({accountId:'b',scriptId:'one',stage:'cover'});h.sync.sync();
 assert.equal(h.calls[0].signal.aborted,true);waits[0]({old:true});await tick();assert.equal(h.applied.length,0);
 waits[1]({current:true});await tick();assert.equal(h.applied.length,1);assert.equal(h.timers.size,1);
});
test('leaving or hiding cancels polling; reentry immediately reads again',async()=>{
 const h=setup();h.sync.sync();await tick();h.setOwner(null);h.sync.sync();assert.equal(h.timers.size,0);
 h.setOwner({accountId:'a',scriptId:'one',stage:'title'});h.sync.sync();await tick();assert.equal(h.calls.length,2);
});
test('error retains results and backs off, successful read resets interval',async()=>{
 let fail=false;const h=setup(async()=>{if(fail)throw Error('offline');return {state:'existing'}});
 h.sync.sync();await tick();fail=true;await h.run();assert.equal(h.applied.length,1);
 assert.equal([...h.timers.values()][0].ms,3000);assert.match(h.statuses.at(-1)[1].error,/同步失败/);
 fail=false;await h.run();assert.equal([...h.timers.values()][0].ms,1500);
});
test('in-flight requests never overlap on repeated renders',async()=>{
 let resolve;const h=setup(()=>new Promise(r=>resolve=r));h.sync.sync();h.sync.sync();h.sync.sync();
 assert.equal(h.calls.length,1);assert.equal(h.timers.size,0);resolve({});await tick();assert.equal(h.timers.size,1);
});
// Exercise the actual cover response merger with a hand-edited draft.
const source=fs.readFileSync('static/app.js','utf8');
function extract(name,end){return source.slice(source.indexOf('function '+name),source.indexOf(end,source.indexOf('function '+name)))}
test('cover merge retains manual inputs while applying partial results and progress; reads do not save',()=>{
 let replacements=0,writes=0;
 const box={activeScriptId:'one',coverDemo:{generationVersion:1,prompt:'manual draft',ratio:'both',uploadedImages:[],results:[]},coverGeneration:null,
  applyCoverState:()=>replacements++,applyCoverGeneration:g=>box.coverGeneration=g,
  renderCoverGenerateControl(){},resumeCoverTitleGenerationPolling(){},renderCoverResults(){},resumeCoverGenerationPolling(){},cacheCoverStateLocally(){},showToast(){},scheduleCoverStateSync:()=>writes++};
 vm.createContext(box);vm.runInContext(extract('applyCoverStatePayload','async function fetchCoverStateFromServer'),box);
 box.applyCoverStatePayload({state:{prompt:'server',results:[{aspect:'3:4',status:'success',imageUrl:'/image'}]},generation:{status:'running'}},'one',1,{preserveInputs:true});
 assert.equal(replacements,0);assert.equal(box.coverDemo.prompt,'manual draft');assert.equal(box.coverDemo.results.length,1);assert.equal(box.coverGeneration.status,'running');
 box.applyCoverStatePayload({state:{}},'one',1);assert.equal(writes,0);
});

test('integration discards stale title mutations and protects cover edits before/after save',async()=>{
 let options;
 const box={window:{createMaterialStateSync:o=>{options=o;return {sync(){}}}},document:{addEventListener(){}},
  materialStateSync:null,visibleMaterialContext(){},clearTitleGenerationPoll(){},stopCoverGenerationPolling(){},
  activeAccountId:'a',activeScriptId:'one',coverEditVersion:1,coverSavedVersion:1,coverStateReadVersion:0,
  coverDemo:{generationVersion:1},coverSubmittingRequests:new Map(),coverGenerationRequestSequence:0,coverManualTitleContext:'',titleMutationVersion:0,titleMutationKind:'',titleStateRequestVersion:1,
  readJson:async r=>r,fetch:async()=>({state:{prompt:'new'},generation:{status:'running'}}),
  applyCoverStatePayload:(...args)=>box.coverApplied=args,applyTitleState:()=>box.titleApplied=true,
  applyTitleSource(){},applyTitleGeneration(){},renderTitleState(){},renderCoverGenerateControl(){},renderCoverTitleGenerateControl(){}};
 const start=source.indexOf('if (window.createMaterialStateSync) {');
 vm.createContext(box);vm.runInContext(source.slice(start,source.indexOf('window.WorkbenchScriptContext =',start)),box);
 const owner={stage:'cover',scriptId:'one',accountId:'a'};
 let result=await options.read(owner,new AbortController().signal);
 box.coverEditVersion=2;options.apply(owner,result);assert.equal(box.coverApplied[3].preserveInputs,true);
 // A save finishes while an older GET is in flight: still reject its old input snapshot.
 box.coverSavedVersion=2;options.apply(owner,result);assert.equal(box.coverApplied[3].preserveInputs,true);
 result=await options.read(owner,new AbortController().signal);options.apply(owner,result);assert.equal(box.coverApplied[3].preserveInputs,false);
 const accepted=box.coverApplied;box.coverGenerationRequestSequence++;options.apply(owner,result);assert.equal(box.coverApplied,accepted, 'older GET cannot erase optimistic submission');
 const title={...owner,stage:'title'};result=await options.read(title,new AbortController().signal);
 box.titleMutationVersion++;options.apply(title,result);assert.equal(box.titleApplied,undefined);
});

test('cover controls show syncing, prompt running and ratio progress without enabling duplicate generation',()=>{
 const box={coverDemo:{ratio:'both',pendingJobs:[]},coverGeneration:null,coverStateLoading:true,
 coverStateLoadError:'',coverPromptGenerationError:'',coverGenerateButton:{},coverGenerationStatus:{},coverTitleGenerateButton:{},
 coverTitleGenerationInFlight:false,coverTitleGenerationPhase:'title',coverGenerationItems:()=>[],coverGenerationItemJobId:()=>''};
 vm.createContext(box);vm.runInContext(extract('renderCoverGenerateControl','async function pollCoverTitleJob'),box);
 box.renderCoverGenerateControl();box.renderCoverTitleGenerateControl();
 assert.equal(box.coverGenerateButton.disabled,true);assert.match(box.coverGenerationStatus.textContent,/同步/);
 box.coverStateLoading=false;box.coverTitleGenerationInFlight=true;box.renderCoverTitleGenerateControl();
 assert.equal(box.coverTitleGenerateButton.disabled,true);assert.match(box.coverTitleGenerateButton.textContent,/正在生成提示词/);
 box.coverDemo.pendingJobs=[{aspect:'3:4'},{aspect:'4:3'}];box.coverGenerationItems=()=>[{status:'submitted',aspect:'3:4',jobId:'j'},{status:'pending',aspect:'4:3',jobId:'j'}];box.coverGenerationItemJobId=x=>x.jobId;
 box.renderCoverGenerateControl();assert.equal(box.coverGenerateButton.disabled,true);assert.match(box.coverGenerationStatus.textContent,/正在生成 2 张封面/);
});

test('fresh panel payload skips duplicate loading/read but keeps background updates',async()=>{
 const h=setup();
 h.setOwner({accountId:'a',scriptId:'one',stage:'cover'});
 h.sync.seed({accountId:'a',scriptId:'one',stage:'cover'});h.sync.sync();
 assert.equal(h.calls.length,0);
 assert.equal(h.statuses.some(([,s])=>s.loading),false);
 assert.equal(h.timers.size,1);
 await h.run();assert.equal(h.calls.length,1);assert.equal(h.applied.length,1);
 assert.equal(h.statuses.some(([,s])=>s.loading),false);
 h.sync.sync(true);await tick();assert.equal(h.calls.length,2);
});
test('fresh payload never skips loading a different account or script',async()=>{
 const h=setup();h.sync.seed({accountId:'other',scriptId:'one',stage:'title'});
 h.sync.sync();await tick();assert.equal(h.calls.length,1);assert.equal(h.statuses[0][1].loading,true);
});
