const {test}=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const flush=async()=>{for(let i=0;i<8;i++)await new Promise(setImmediate)};
function setup(){
 let items=[],fail=false;const refreshes=[],notices=[],timers=new Map(),events={},windowEvents={};let tid=0;
 const document={hidden:false,addEventListener:(n,f)=>events[n]=f};
 const window={refreshImportedScriptList:async(id,items)=>{refreshes.push({id,items});return true},addEventListener:(n,f)=>windowEvents[n]=f,WorkbenchReturnFeedback:{notify:async(...args)=>notices.push(args)}};
 vm.runInNewContext(fs.readFileSync('static/writing-return-notifications.js','utf8'),{
  window,document,fetch:async()=>{if(fail)throw Error('offline');return {ok:true,json:async()=>({items:JSON.parse(JSON.stringify(items))})}},
  setTimeout:(f,ms)=>{timers.set(++tid,{f,ms});return tid},clearTimeout:id=>timers.delete(id)
 });
 return {refreshes,notices,document,events,window,windowEvents,set:(v)=>items=v,fail:(v)=>fail=v,
  poll:async()=>{windowEvents.focus();await flush()},next:async()=>{const t=[...timers].find(([,t])=>t.ms===2300);if(t){timers.delete(t[0]);t[1].f();await flush()}}};
}
const item=(scriptId,accountId='account-a',ids=['one'])=>({scriptId,accountId,title:'脚本'+scriptId,taskId:scriptId,status:'applied',appliedAt:'now',submissionIds:ids});
test('global returns across scripts/accounts, queued names, duplicate and repeated return',async()=>{
 const t=setup();await flush();
 t.window.activeScriptId='unrelated';t.set([item('甲'),item('乙','account-b')]);await t.poll();
 assert.equal(t.notices.length,1);assert.equal(t.notices[0][1],'✓《脚本甲》脚本已回传');
 await t.next();assert.equal(t.notices[1][1],'✓《脚本乙》脚本已回传');await t.next();
 await t.poll();assert.equal(t.notices.length,2);
 t.set([item('甲','account-a',['one','two']),item('乙','account-b')]);await t.poll();
 assert.equal(t.notices.length,3);assert.notEqual(t.notices[0][0],t.notices[2][0]);
});
test('background returns wait for visibility; network failure keeps baseline',async()=>{
 const t=setup();await flush();t.document.hidden=true;t.set([item('甲')]);await t.poll();
 assert.equal(t.notices.length,0);t.document.hidden=false;t.events.visibilitychange();await flush();
 assert.equal(t.notices.length,1);await t.next();
 t.fail(true);t.set([item('甲','account-a',['two'])]);await t.poll();assert.equal(t.notices.length,1);
 t.fail(false);await t.poll();assert.equal(t.notices.length,2);
});
test('initial history establishes silent baseline',async()=>{
 const t=setup();t.set([item('old')]);await flush();await t.poll();assert.equal(t.notices.length,0);
});

test('returns refresh owning lists and current content even without an active agent task',async()=>{
 const t=setup();await flush();t.set([item('new'),item('other','account-b')]);await t.poll();
 assert.deepEqual(t.refreshes.map(x=>x.id),['account-a','account-b']);
 assert.equal(t.refreshes[0].items[0].result,'updated');assert.equal(t.refreshes[0].items[0].scriptId,'new');
 await t.poll();assert.equal(t.refreshes.length,2);
});
test('shared server event triggers immediate sync without waiting for polling',async()=>{
 const t=setup();await flush();t.set([item('push')]);
 assert.equal(typeof t.windowEvents['workbench-scripts-changed'],'function');
 t.windowEvents['workbench-scripts-changed']();await flush();assert.equal(t.refreshes.length,1);
});
test('list failure is retried even after notification baseline advances',async()=>{
 const t=setup();await flush();t.window.refreshImportedScriptList=async()=>false;
 t.set([item('retry')]);await t.poll();
 t.window.refreshImportedScriptList=async(id,items)=>{t.refreshes.push({id,items});return true};
 await t.poll();assert.equal(t.refreshes.length,1);assert.equal(t.refreshes[0].items[0].scriptId,'retry');
});
