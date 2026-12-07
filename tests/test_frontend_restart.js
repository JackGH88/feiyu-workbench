import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
function setup(data = new Map()) {
  const nodes = [], timers = [];
  let resume, now = 1000000;
  let jobFields = {}, pluginGets = 0;
  let confirmed = true, forcePosts = 0;
  let owner = 'a', phase = '', instance = 'old', posts = 0, reloads = 0, version = '2', error = '';
  const node = tag => { const n = {tag,children:[],hidden:false,open:false,setAttribute(){},appendChild(x){this.children.push(x);return x;},append(...x){this.children.push(...x);},addEventListener(){},showModal(){this.open=true;},close(){this.open=false;}};nodes.push(n);return n; };
  const storage = {getItem:k=>data.get(k),setItem:(k,v)=>data.set(k,v),removeItem:k=>data.delete(k)};
  const sandbox = {confirm:()=>confirmed,console,AbortController,Date:{now:()=>now},Set,JSON,encodeURIComponent,
    document:{readyState:'loading',createElement:node,body:node('body'),addEventListener(event,fn){resume=fn;}},
    sessionStorage:storage,localStorage:storage,setTimeout:(fn,delay)=>{timers.push({fn,delay,due:now+delay,cleared:false});return timers.length;},clearTimeout(id){if(timers[id-1]) timers[id-1].cleared=true;},
    WorkbenchScriptContext:()=>({accountId:owner}),location:{reload(){reloads++;}},
    async fetch(url, opts) {
      let result;
      if (url.endsWith('/status')) result={operationToken:'token',instanceId:instance,job:phase ? {id:'job',phase,message:phase,error,instanceId:'old',...jobFields} : {}};
      else if (url.endsWith('/start')) {posts++;assert.deepEqual(JSON.parse(opts.body),{force:true,confirmed:true});phase='starting';result={id:'job',phase};}
      else if (url.endsWith('/force')) {forcePosts++;assert.deepEqual(JSON.parse(opts.body),{jobId:'job',confirmed:true});phase='starting';result={id:'job',phase};}
      else if (url.endsWith('/cancel')) {phase='cancelled';result={};}
      else {pluginGets++;result={plugins:[{id:'demo',pendingVersion:phase==='complete'?null:'2',activeVersion:version}]};}
      return {ok:true,json:async()=>result};
    },
  };
  sandbox.window=sandbox;
  vm.runInNewContext(fs.readFileSync('static/restart.js','utf8'),sandbox);
  return {sandbox,nodes,data,timers,
    set jobFields(v){jobFields=v;}, get pluginGets(){return pluginGets;},
    async advance(ms){
      const end=now+ms;
      while(true){
        const next=timers.filter(t=>!t.cleared && t.due<=end).sort((a,b)=>a.due-b.due)[0];
        if(!next) break;
        now=next.due;next.cleared=true;next.fn();await flush();
      }
      now=end;await flush();
    },resume:()=>resume(),get forcePosts(){return forcePosts;},set confirmed(v){confirmed=v;},get posts(){return posts;},get reloads(){return reloads;},set phase(v){phase=v;},set instance(v){instance=v;},set version(v){version=v;},set owner(v){owner=v;},set error(v){error=v;}};
}
const flush = async()=>{for(let i=0;i<25;i++) await Promise.resolve();};
{
 const t=setup();await t.sandbox.WorkbenchRestart.start();await flush();
 assert.equal(t.posts,1);
 assert.equal(t.nodes.find(n=>n.textContent==='取消重启').hidden,true);
 await t.sandbox.WorkbenchRestart.start();await flush();assert.equal(t.posts,1,'duplicate clicks only poll');

}
{
 const t=setup();await t.sandbox.WorkbenchRestart.start();await flush();
 t.phase='complete';t.instance='new';await t.sandbox.WorkbenchRestart.start();await flush();
 assert.equal(t.reloads,1,'reload only after new instance and target version verified');
 assert.equal(t.data.get('workspaceModule.v1'),'plugins');
}
{
 const t=setup();await t.sandbox.WorkbenchRestart.start();await flush();
 t.phase='complete';await t.sandbox.WorkbenchRestart.start();await flush();
 assert.equal(t.reloads,0,'old process must never count as successful restart');
 t.instance='new';t.version='1';await t.sandbox.WorkbenchRestart.start();await flush();
 assert.equal(t.reloads,0,'old plugin version must not count as activated');
 assert.ok(t.nodes.some(n=>n.textContent?.includes('插件未全部生效')));
}
{
 const t=setup();await t.sandbox.WorkbenchRestart.start();await flush();
 t.phase='complete';t.instance='new';t.owner='b';await t.sandbox.WorkbenchRestart.start();await flush();
 assert.equal(t.reloads,0,'account switch does not restore previous workspace');
 assert.equal(t.data.has('workbenchRestart.v1'),false);
}
{
 const t=setup();await t.sandbox.WorkbenchRestart.start();await flush();
 t.phase='failed';t.error='服务未启动';await t.sandbox.WorkbenchRestart.start();await flush();
 assert.ok(t.nodes.some(n=>n.textContent?.includes('服务未启动')));
 assert.equal(t.nodes.find(n=>n.textContent==='重试重启').hidden,false);
}
console.log('restart UI: direct force, duplicate, instance/version verification, account switch and failure passed');

{
 const t=setup();t.confirmed=false;await t.sandbox.WorkbenchRestart.start();await flush();
 assert.equal(t.posts,0,'cancel confirmation must not start restart');
}
{
 const t=setup();let bridgeCalls=0;
 const fetch=t.sandbox.fetch;
 t.sandbox.fetch=async(url,opts)=>{
   const response=await fetch(url,opts);const data=await response.json();
   if(url.endsWith('/status')) Object.assign(data,{transport:'desktop',desktopInstance:'native'});
   return {ok:true,json:async()=>data};
 };
 t.sandbox.webkit={messageHandlers:{workbenchRestart:{async postMessage(body){
   bridgeCalls++;assert.equal(body.jobId,'job');assert.equal(body.desktopInstance,'native');
   assert.ok(t.data.has('workbenchRestart.v1'),'receipt saved before app closes');
 }}}};
 await t.sandbox.WorkbenchRestart.start();await flush();assert.equal(bridgeCalls,1);
 await t.sandbox.WorkbenchRestart.start();await flush();assert.equal(bridgeCalls,1);
}
{
 const t=setup();const fetch=t.sandbox.fetch;
 t.sandbox.fetch=async(url,opts)=>{
   const response=await fetch(url,opts);const data=await response.json();
   if(url.endsWith('/status')) data.transport='desktop';
   return {ok:true,json:async()=>data};
 };
 await t.sandbox.WorkbenchRestart.start();await flush();assert.equal(t.posts,0);
 assert.ok(t.nodes.some(n=>n.textContent?.includes('应用内强制重启')));
}
console.log('direct force: confirmation, native bridge, durable receipt and browser fallback passed');

{
 const first=setup();await first.sandbox.WorkbenchRestart.start();await flush();
 const second=setup(first.data);second.phase='complete';second.instance='new';
 second.resume();await flush();assert.equal(second.posts,0);
 assert.equal(second.reloads,1,'a fresh app window verifies the durable receipt');
}
{
 const t=setup();t.sandbox.prepareWorkbenchUpdate=()=>new Promise(()=>{});
 const start=t.sandbox.WorkbenchRestart.start();await flush();
 t.timers.find(t=>t.delay===15000).fn();await start;await flush();
 assert.equal(t.posts,0);assert.ok(t.nodes.some(n=>n.textContent?.includes('保存超时')));
}
console.log('fresh-window recovery and bounded save check passed');

// Unsaved forms need an explicit, cancellable escape from the retry loop.
{
 const t=setup();let discarded=false;
 t.sandbox.prepareWorkbenchUpdate=async(options)=>{
   if (!options?.discardUnsaved) throw Object.assign(new Error('还有未保存的创作草稿'),{code:'UNSAVED_WORKBENCH_FORMS'});
   discarded=true;
 };
 await t.sandbox.WorkbenchRestart.start();await flush();
 assert.equal(t.posts,0);
 const discard=t.nodes.find(n=>n.textContent==='仍然强制重启');
 assert.ok(discard && !discard.hidden,'unsaved forms expose a separate force action');
 t.confirmed=false;await discard.onclick();await flush();
 assert.equal(discarded,false);assert.equal(t.posts,0,'declining must preserve all drafts');
 t.confirmed=true;await discard.onclick();await flush();
 assert.equal(discarded,true);assert.equal(t.posts,1,'confirmed discard reaches restart');
}
{
 const t=setup();t.sandbox.prepareWorkbenchUpdate=async()=>{throw new Error('内容保存失败');};
 await t.sandbox.WorkbenchRestart.start();await flush();
 assert.equal(t.posts,0);
 assert.ok(!t.nodes.some(n=>n.textContent==='仍然强制重启' && !n.hidden),'save failures cannot be silently bypassed');
}
console.log('unsaved form force confirmation and cancellation passed');

// A disconnected service keeps the same indicator alive until timeout or completion.
{
 const t=setup();await t.sandbox.WorkbenchRestart.start();await flush();
 const spinner=t.nodes.find(n=>n.className==='pm-spinner pm-restart-spinner');
 assert.equal(spinner.hidden,false);
 const fetch=t.sandbox.fetch;
 t.sandbox.fetch=async()=>{throw new Error('offline');};
 await t.sandbox.WorkbenchRestart.start();await flush();
 assert.equal(spinner.hidden,false,'connection recovery remains busy');
 assert.ok(t.nodes.some(n=>n.textContent?.includes('连接暂时断开')));
 assert.equal(t.nodes.filter(n=>n.className==='pm-spinner pm-restart-spinner').length,1,'polling must preserve the indicator node');
 t.sandbox.Date={now:()=>Date.now()+200000};
 await t.sandbox.WorkbenchRestart.start();await flush();
 assert.equal(spinner.hidden,true,'timeout stops the indicator');
 t.nodes.find(n=>n.textContent==='重新检查连接').onclick();await flush();
 assert.equal(spinner.hidden,false,'retry restores the indicator');
 t.sandbox.fetch=fetch;t.phase='complete';t.instance='new';
 await t.sandbox.WorkbenchRestart.start();await flush();
 const resumed=setup(t.data);resumed.phase='complete';resumed.instance='new';resumed.resume();
 const recoveredSpinner=resumed.nodes.find(n=>n.className==='pm-spinner pm-restart-spinner');
 assert.equal(recoveredSpinner.hidden,false,'fresh windows show the indicator immediately');
 await flush();assert.equal(recoveredSpinner.hidden,true,'verified success stops the indicator');
}
for (const phase of ['failed','cancelled']) {
 const t=setup();await t.sandbox.WorkbenchRestart.start();await flush();
 t.phase=phase;await t.sandbox.WorkbenchRestart.start();await flush();
 assert.equal(t.nodes.find(n=>n.className==='pm-spinner pm-restart-spinner').hidden,true,phase+' stops the indicator');
}
{
 const t=setup();t.sandbox.prepareWorkbenchUpdate=()=>new Promise(()=>{});
 const pending=t.sandbox.WorkbenchRestart.start();await flush();
 const spinner=t.nodes.find(n=>n.className==='pm-spinner pm-restart-spinner');
 assert.equal(spinner.hidden,false,'save checks show progress');
 t.timers.find(t=>t.delay===15000).fn();await pending;await flush();
 assert.equal(spinner.hidden,true,'save failure stops progress');
}
console.log('restart indicator: checks, disconnection, stable node, timeout, retry, resume and terminal states passed');

const progressNode = t => t.nodes.find(n=>n.className==='pm-save-note pm-restart-progress');
for (const [stage,label] of [['stopping','正在停止服务'],['starting','正在启动服务'],['verifying_plugins','正在确认插件']]) {
 const t=setup();await t.sandbox.WorkbenchRestart.start();await flush();
 t.jobFields={stage,startedAt:990,stageStartedAt:997,message:'后台阶段说明'};
 await t.sandbox.WorkbenchRestart.start();await flush();
 assert.equal(progressNode(t).textContent,label+' · 已用时 10 秒 · 当前阶段 3 秒');
 const fetch=t.sandbox.fetch;
 let aborted=0;
 t.sandbox.fetch=(url,opts)=>new Promise((resolve,reject)=>{
   opts.signal.addEventListener('abort',()=>{aborted++;reject(new Error('timeout'));});
 });
 await t.advance(4000);
 assert.equal(progressNode(t).textContent,label+' · 已用时 14 秒 · 当前阶段 7 秒','clock ticks during unresolved fetch');
 assert.equal(aborted,0);
 await t.advance(2000);assert.equal(aborted,1,'hung request is aborted after 5 seconds');
 assert.ok(progressNode(t).textContent.startsWith(label));
 assert.ok(t.nodes.some(n=>n.textContent?.includes('后台阶段说明 · 连接暂时断开')));
 assert.equal(t.reloads,0);
 const recovered=setup(t.data);recovered.sandbox.fetch=async()=>{throw new Error('offline');};
 recovered.resume();await flush();
 assert.ok(progressNode(recovered).textContent.startsWith(label),'stored phase shown while offline');
 await recovered.advance(2000);
 assert.ok(progressNode(recovered).textContent.includes('已用时 12 秒'),'stored backend start time survives recovery');
 t.sandbox.fetch=fetch;
}
for (const [phase,label] of [['waiting','等待任务结束'],['restarting','正在停止服务'],['starting','正在启动服务'],['verifying','正在确认插件']]) {
 const t=setup();await t.sandbox.WorkbenchRestart.start();await flush();
 t.phase=phase;await t.sandbox.WorkbenchRestart.start();await flush();
 assert.ok(progressNode(t).textContent.startsWith(label),'legacy phase mapping');
}
{
 const t=setup();await t.sandbox.WorkbenchRestart.start();await flush();
 t.jobFields={stage:'stopping',startedAt:980,stageStartedAt:995,stageTimes:{stopRequestedAt:994}};
 await t.sandbox.WorkbenchRestart.start();await flush();
 assert.ok(progressNode(t).textContent.includes('已用时 20 秒 · 当前阶段 5 秒'));
 t.jobFields={stage:'starting',startedAt:980,stageStartedAt:1000};
 await t.sandbox.WorkbenchRestart.start();await flush();
 assert.ok(progressNode(t).textContent.includes('已用时 20 秒 · 当前阶段 0 秒'));
 t.phase='complete';t.instance='new';
 const fetch=t.sandbox.fetch;let finish;
 t.sandbox.fetch=(url,opts)=>url.startsWith('/api/plugins')?new Promise(resolve=>{finish=()=>resolve({ok:true,json:async()=>({plugins:[{id:'demo',activeVersion:'2'}]})});}):fetch(url,opts);
 t.jobFields={};await t.sandbox.WorkbenchRestart.start();await flush();
 assert.ok(progressNode(t).textContent.startsWith('正在确认插件'));
 assert.equal(t.reloads,0,'complete alone cannot report success');
 await t.advance(2000);assert.equal(t.reloads,0);
 finish();await flush();assert.equal(t.reloads,1,'only plugin verification permits reload');
}
{
 const t=setup();await t.sandbox.WorkbenchRestart.start();await flush();
 t.phase='failed';t.jobFields={message:''};await t.sandbox.WorkbenchRestart.start();await flush();
 assert.ok(t.nodes.some(n=>n.textContent?.includes('重启失败。 请重试重启')));
 const stopped=progressNode(t).textContent;
 await t.advance(3000);assert.equal(progressNode(t).textContent,stopped,'terminal state stops clock');
 assert.equal(t.data.has('workbenchRestart.v1'),false);
}
console.log('restart phases: backend timestamps, independent clock, bounded hung fetch, offline recovery, legacy mapping, verification gate and actionable fallback passed');

// Old receipts have no progress cache; new backend fields remain additive.
{
 const data=new Map([['workbenchRestart.v1',JSON.stringify({id:'job',accountId:'a',instanceId:'old',targets:[{id:'demo',version:'2'}]})]]);
 const t=setup(data);t.sandbox.fetch=async()=>{throw new Error('offline');};
 t.resume();await flush();await t.advance(2000);
 assert.ok(progressNode(t).textContent.includes('已用时 2 秒'));
 assert.equal(t.posts,0,'legacy receipt recovery never resends restart');
}
// Native complete may retain its stopping stage; plugin verification still owns success.
{
 const t=setup();const fetch=t.sandbox.fetch;let bridgeCalls=0;
 t.sandbox.fetch=async(url,opts)=>{
   const response=await fetch(url,opts);const body=await response.json();
   if(url.endsWith('/status')) Object.assign(body,{transport:'desktop',desktopInstance:'native'});
   return {ok:true,json:async()=>body};
 };
 t.sandbox.webkit={messageHandlers:{workbenchRestart:{async postMessage(body){
   bridgeCalls++;assert.deepEqual(JSON.parse(JSON.stringify(body)),{jobId:'job',instanceId:'old',desktopInstance:'native',token:'token'});
 }}}};
 t.jobFields={stage:'stopping',startedAt:990,stageStartedAt:995,stageTimes:{stopRequestedAt:995}};
 await t.sandbox.WorkbenchRestart.start();await flush();
 assert.ok(progressNode(t).textContent.startsWith('正在停止服务'));
 t.phase='complete';t.instance='new';
 await t.sandbox.WorkbenchRestart.start();await flush();
 assert.equal(t.pluginGets,2,'native complete still GETs workspace plugins');
 assert.equal(t.reloads,1);assert.equal(bridgeCalls,1);
 const recovered=setup(t.data);recovered.phase='complete';recovered.instance='new';
 recovered.jobFields={stage:'stopping',stageStartedAt:995};recovered.resume();await flush();
 assert.equal(recovered.pluginGets,1);assert.equal(recovered.reloads,0);
 assert.ok(recovered.nodes.some(n=>n.textContent==='重启成功'));
 assert.equal(recovered.posts,0);
}
console.log('legacy uncached receipt and native stage-to-verified-success passed');
