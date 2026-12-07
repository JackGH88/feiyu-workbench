const {test}=require('node:test'), assert=require('node:assert/strict'), vm=require('node:vm'), fs=require('node:fs');
const flush=async()=>{for(let i=0;i<12;i++)await new Promise(setImmediate)};
function setup(initial=[], streaming=true) {
 let items=initial, identity='w', fail=false, refreshOK=true, tid=0;
 const notices=[], refreshes=[], timers=new Map(), events={}, windows={}, streams=[];
 const document={hidden:false,addEventListener:(n,f)=>events[n]=f};
 const window={dispatchEvent(){},addEventListener:(n,f)=>windows[n]=f,
   WorkbenchReturnFeedback:{notify:async(...a)=>notices.push(a)},
   refreshImportedScriptList:async id=>{refreshes.push(id);return refreshOK}};
 class EventSource {constructor(){this.listeners={};streams.push(this)}addEventListener(n,f){this.listeners[n]=f}close(){this.closed=true}}
 vm.runInNewContext(fs.readFileSync('static/script-import-notifications.js','utf8'),{
  window,document,CustomEvent:class{},EventSource:streaming ? EventSource : undefined,fetch:async()=>{if(fail)throw Error('offline');return {ok:true,json:async()=>({workbenchId:identity,items:structuredClone(items)})}},
  setTimeout:(f,ms)=>{timers.set(++tid,{f,ms});return tid},clearTimeout:id=>timers.delete(id)
 });
 return {notices,refreshes,document,events,windows,streams,set:v=>items=v,fail:v=>fail=v,identity:v=>identity=v,refreshOK:v=>refreshOK=v,
 poll:async()=>{const pair=[...timers].find(([,t])=>t.ms===3000);assert.ok(pair);timers.delete(pair[0]);pair[1].f();await flush()},
 sync:async()=>{streams.at(-1).listeners.change();await flush()},next:async()=>{const pair=[...timers].find(([,t])=>t.ms===2300);if(pair){timers.delete(pair[0]);pair[1].f();await flush()}}};
}
const item=(id,accountId='a',result='created')=>({id,accountId,result,title:'标题'+id,accountName:accountId});
test('silent baseline, immediate refresh, created/reused wording, retries dedup',async()=>{
 const t=setup([item('old')]);await flush();assert.equal(t.notices.length,0);
 t.set([item('old'),item('new')]);await t.sync();assert.equal(t.notices.length,1);
 assert.match(t.notices[0][1],/a ·《标题new》脚本已回传/);assert.equal(t.refreshes.at(-1),'a');
 await t.next();await t.sync();assert.equal(t.notices.length,1);
 t.set([item('old'),item('new'),item('reuse','b','reused')]);await t.sync();assert.match(t.notices[1][1],/已有相同脚本，已复用/);
});
test('hidden returns queue; failed refresh retries; disconnect retains baseline',async()=>{
 const t=setup();await flush();t.document.hidden=true;t.set([item('one')]);await t.sync();assert.equal(t.notices.length,0);
 t.document.hidden=false;t.refreshOK(false);t.events.visibilitychange();await flush();assert.equal(t.notices.length,1);
 const before=t.refreshes.length;t.refreshOK(true);await t.sync();assert.ok(t.refreshes.length>before);
 await t.next();t.fail(true);t.set([item('one'),item('two')]);await t.sync();assert.equal(t.notices.length,1);
 t.fail(false);t.streams[0].listeners.ready();await flush();assert.equal(t.notices.length,2);
});
test('new workbench resets history; bfcache reconnects the stream',async()=>{
 const t=setup();await flush();t.set([item('one')]);await t.sync();await t.next();
 t.identity('other');t.set([item('historic')]);await t.sync();assert.equal(t.notices.length,1);
 t.windows.pagehide();assert.equal(t.streams[0].closed,true);t.windows.pageshow();await flush();assert.equal(t.streams.length,2);
});
test('batch imports refresh each account once and queue every named notice',async()=>{
 const t=setup();await flush();t.set([item('one'),item('two'),item('three','b')]);
 await t.sync();assert.deepEqual(t.refreshes,['a','b']);assert.equal(t.notices.length,1);
 await t.next();await t.next();assert.equal(t.notices.length,3);
 await t.sync();assert.deepEqual(t.refreshes,['a','b']);
});

test('snapshot polling works when EventSource is unavailable',async()=>{
 const t=setup([],false);await flush();assert.equal(t.streams.length,0);
 t.set([item('fallback')]);await t.poll();assert.equal(t.notices.length,1);
 assert.deepEqual(t.refreshes,['a']);await t.next();await t.poll();assert.equal(t.notices.length,1);
});
test('updates use the same feedback with explicit updated wording',async()=>{
 const t=setup();await flush();t.set([item('updated','a','updated')]);await t.sync();
 assert.match(t.notices[0][1],/脚本已更新/);assert.equal(t.notices[0][2],true);
 await t.next();await t.sync();assert.equal(t.notices.length,1);
});
