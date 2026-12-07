const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
function setup(status='opened'){
 const events=new Map();let assistant='WorkBuddy', dialog;
 const els=new Map(), timers=new Map();let next=0, stage, definition, requests=0;
 const element=key=>{if(!els.has(key))els.set(key,{hidden:true,style:{},dataset:{},classList:{add(){},toggle(){}},value:'',textContent:'',pause(){},load(){},removeAttribute(){},replaceChildren(){},setAttribute(){},append(){}});return els.get(key);};
 element('#ae-loadError');
 const panel={classList:{add(){}},querySelector:element,querySelectorAll:()=>[]};
 const context={accountId:'a',scriptId:'one'};
 const data=()=>({source:{name:'test',size:1},draft:{skillId:'preset',agentId:'workbuddy'},skills:[],tasks:status?[{id:'t',status}]:[],results:[]});
 let reply=async()=>data(), listener=null;
 const emit=async event=>{listener?.(event);for(let i=0;i<15;i++)await Promise.resolve();};
 const sandbox={window:{WorkbenchScriptContext:()=>context,WritingAssistants:{label:()=>assistant+' 生成',open:options=>{dialog=options;},closeScope(){},isConfigured:()=>true},addEventListener:(name,fn)=>events.set(name,fn),WorkbenchPlugins:{registerPlugin:d=>definition=d}},document:{addEventListener(){},hidden:false,createElement:()=>element('option')},ResizeObserver:class{observe(){}},setTimeout:(fn,ms)=>{timers.set(++next,{fn,ms});return next;},clearTimeout:id=>timers.delete(id),setInterval:(fn,ms)=>{timers.set(++next,{fn,ms});return next;},clearInterval:id=>timers.delete(id)};
 vm.runInNewContext(fs.readFileSync('plugin_sources/ai-edit/frontend/ai-edit.js','utf8'),sandbox);
 definition.mount({watchChanges:callback=>{listener=callback;return ()=>{listener=null;};},registerStageTab:s=>stage=s,api:{pluginFetch:async(id,method,path,body,accountId)=>{if(path==='/environment')return {};requests++;return reply(method,path,body,accountId);}},toast(){}});stage.mount(panel);
 const tick=async()=>{const [id,timer]=[...timers][0];timers.delete(id);await timer.fn();for(let i=0;i<8;i++)await Promise.resolve();};
 return {dialog:()=>dialog,selectAssistant:name=>{assistant=name;events.get('writing-assistant-change')?.();},emit,stage,context,els,timers,tick,data,setReply:f=>reply=f,count:()=>requests,delay:()=>[...timers.values()][0]?.ms};
}
const fail=()=>Promise.reject(Object.assign(new Error('无法连接本地服务'),{code:'network'}));
test('transient failures stay silent, third failure warns, recovery clears and resets',async()=>{
 const h=setup();await h.stage.show();h.setReply(fail);
 await h.tick();assert.equal(h.els.get('#ae-loadError').hidden,true);
 await h.tick();assert.equal(h.els.get('#ae-loadError').hidden,true);
 await h.tick();assert.equal(h.els.get('#ae-loadError').hidden,false);assert.match(h.els.get('#ae-loadError').textContent,/恢复后将自动更新/);
 h.setReply(async()=>h.data());await h.tick();assert.equal(h.els.get('#ae-loadError').hidden,true);assert.equal(h.delay(),30000);
 h.setReply(fail);await h.tick();assert.equal(h.els.get('#ae-loadError').hidden,true);
});
test('completed and idle tasks stop polling; disconnected active tasks use fallback',async()=>{
 for(const status of ['completed','cancelled',null,'opened']){const h=setup(status);await h.stage.show();assert.equal(h.delay(),status==='opened'?30000:undefined);h.stage.hide();assert.equal(h.timers.size,0);}
});
test('initial failure retries silently and recovers full form',async()=>{
 const h=setup();h.setReply(fail);await h.stage.show();assert.equal(h.els.get('#ae-loadError').hidden,true);assert.equal(h.delay(),2000);
 h.setReply(async()=>h.data());await h.tick();assert.equal(h.els.get('#ae-fileLabel').textContent,'test');
});
test('late response after switching scripts cannot show errors or schedule polling',async()=>{
 const h=setup();let reject;h.setReply(()=>new Promise((_,r)=>reject=r));const loading=h.stage.show();for(let i=0;i<8;i++)await Promise.resolve();h.stage.hide();h.context.scriptId='two';reject(Object.assign(new Error('old'),{code:'network'}));await loading;assert.equal(h.timers.size,0);assert.equal(h.els.get('#ae-loadError').hidden,true);
});
test('real API errors remain visible immediately',async()=>{
 const h=setup();await h.stage.show();h.setReply(()=>Promise.reject(Object.assign(new Error('脚本不存在'),{code:'not_found'})));await h.tick();assert.equal(h.els.get('#ae-loadError').textContent,'脚本不存在');assert.equal(h.els.get('#ae-loadError').hidden,false);
});
test('slow requests do not overlap and hiding prevents rescheduling',async()=>{
 const h=setup();await h.stage.show();let resolve;h.setReply(()=>new Promise(r=>resolve=r));const polling=h.tick();await Promise.resolve();assert.equal(h.timers.size,0);h.stage.hide();resolve(h.data());await polling;assert.equal(h.timers.size,0);
});

test('connected stream stops polling; matching push refreshes without overwriting input',async()=>{
 const h=setup();await h.stage.show();await h.emit({type:'connected'});assert.equal(h.timers.size,0);
 h.els.get('#ae-requirements').value='editing';const before=h.count();
 await h.emit({type:'change',scriptId:'other'});assert.equal(h.count(),before);
 await h.emit({type:'change',scriptId:'one'});assert.equal(h.count(),before+1);assert.equal(h.els.get('#ae-requirements').value,'editing');assert.equal(h.timers.size,0);
 await h.emit({type:'disconnected'});assert.equal(h.delay(),30000);
 await h.emit({type:'connected'});assert.equal(h.timers.size,0);
});
test('repeated stream errors do not postpone fallback and transient loss stays silent',async()=>{
 const h=setup();await h.stage.show();await h.emit({type:'connected'});await h.emit({type:'disconnected'});
 const first=[...h.timers.keys()];assert.equal(h.els.get('#ae-loadError').hidden,true);
 await h.emit({type:'disconnected'});assert.deepEqual([...h.timers.keys()],first);
 await h.emit({type:'connected'});assert.equal(h.timers.size,0);assert.equal(h.els.get('#ae-loadError').hidden,true);
});
test('completed task gets delayed disconnect warning without polling, reconnect clears it',async()=>{
 const h=setup('completed');await h.stage.show();await h.emit({type:'connected'});await h.emit({type:'disconnected'});
 assert.equal(h.delay(),15000);await h.tick();assert.equal(h.els.get('#ae-loadError').hidden,false);assert.equal(h.timers.size,0);
 await h.emit({type:'connected'});assert.equal(h.els.get('#ae-loadError').hidden,true);assert.equal(h.timers.size,0);
});

test('main button opens original conversation and blocks duplicate clicks',async()=>{
 const h=setup();await h.stage.show();const button=h.els.get('#ae-submit');assert.equal(button.textContent,'返回 WorkBuddy');
 let finish,calls=0;h.setReply((method,path,body)=>{calls++;assert.equal(path,'/tasks/t/open-agent');return new Promise(r=>finish=r);});
 const request=button.onclick();assert.equal(button.disabled,true);await button.onclick();assert.equal(calls,1);
 finish({opened:true});await request;assert.equal(button.disabled,false);
});

test('assistant mismatch follows selection and stays cleared after refresh and reopen',async()=>{
 const h=setup('launch_failed');
 h.setReply(async()=>({...h.data(),tasks:[{id:'t',status:'launch_failed',agentId:'workbuddy',assistantName:'WorkBuddy',error:'此任务原来使用 WorkBuddy，当前选中的是 Codex。'}]}));
 await h.stage.show();const message=()=>h.els.get('#ae-taskStatus').textContent;
 assert.equal(message(),'');h.els.get('#ae-configure').onclick();
 const data=h.data();h.setReply(async(method,path,body)=>method==='PUT'?{...data.draft,...body}:{...data,tasks:[{id:'t',status:'launch_failed',agentId:'workbuddy',assistantName:'WorkBuddy',error:'此任务使用另一助手，请切回原助手重试或重新生成。'}]});
 await h.dialog().onSave('codex');assert.match(message(),/原来使用 WorkBuddy，当前选中的是 Codex/);
 await h.dialog().onSave('workbuddy');assert.equal(message(),'');await h.tick();assert.equal(message(),'');
 h.stage.hide();await h.stage.show();assert.equal(message(),'');
 h.setReply(async()=>({...h.data(),tasks:[{id:'t',status:'launch_failed',error:'助手启动失败'}]}));
 await h.tick();h.selectAssistant('Codex');assert.equal(message(),'助手启动失败');
});

test('script choice ignores global changes and only updates after successful scoped save',async()=>{
 const h=setup(null);await h.stage.show();h.selectAssistant('Codex');
 assert.equal(h.els.get('#ae-submit').textContent,'WorkBuddy 剪辑');
 h.els.get('#ae-configure').onclick();const dialog=h.dialog();assert.equal(dialog.agentId,'workbuddy');
 h.setReply(async(method,path,body,account)=>{assert.equal(method,'PUT');assert.equal(path,'/scripts/one/draft');assert.equal(account,'a');return {...h.data().draft,...body};});
 await dialog.onSave('codex');assert.equal(h.els.get('#ae-submit').textContent,'Codex 剪辑');
 h.setReply(fail);await assert.rejects(()=>dialog.onSave('workbuddy'));assert.equal(h.els.get('#ae-submit').textContent,'Codex 剪辑');
});
test('late scoped save cannot change another script or account',async()=>{
 const h=setup(null);await h.stage.show();h.els.get('#ae-configure').onclick();const dialog=h.dialog();
 let finish;h.setReply(()=>new Promise(r=>finish=r));const saving=dialog.onSave('codex');
 h.stage.hide();h.context.scriptId='two';h.context.accountId='b';h.setReply(async()=>h.data());await h.stage.show();
 finish({agentId:'codex'});await saving;
 assert.equal(h.els.get('#ae-submit').textContent,'WorkBuddy 剪辑');assert.equal(dialog.isCurrent(),false);
 const count=h.count();await assert.rejects(()=>dialog.onSave('codex'));assert.equal(h.count(),count);
});

test('main button supports missing recovery and completed original conversation',async()=>{
 const h=setup();await h.stage.show();const b=h.els.get('#ae-submit');
 h.setReply(async(method,path)=>{assert.equal(path,'/tasks/t/open-agent');return {canRefill:true};});
 await b.onclick();assert.equal(b.textContent,'重新填入指令');
 h.setReply(async(method,path)=>{assert.equal(path,'/tasks/t/refill-agent');return {refilled:true};});
 await b.onclick();assert.equal(b.textContent,'返回 WorkBuddy');
 const done=setup('completed');await done.stage.show();assert.equal(done.els.get('#ae-submit').textContent,'再次剪辑');
 done.setReply(async(method,path)=>{assert.equal(path,'/tasks/t/open-agent');return {opened:true};});await done.els.get('#ae-submit').onclick();
 assert.ok(!fs.readFileSync('plugin_sources/ai-edit/frontend/template.js','utf8').includes('ae-openAgent'));
});
test('changed source starts a new edit while unchanged source keeps original assistant',async()=>{
 const h=setup();h.setReply(async()=>({...h.data(),source:{id:'new',name:'new',size:1},tasks:[{id:'old',sourceId:'old',status:'opened',agentId:'codex'}]}));
 await h.stage.show();assert.equal(h.els.get('#ae-submit').textContent,'WorkBuddy 剪辑');
 let posted=false;h.setReply(async(method,path)=>{if(method==='POST'){assert.equal(path,'/scripts/one/tasks');posted=true;return {opened:true};}return h.data();});
 await h.els.get('#ae-submit').onclick();assert.ok(posted);
});
