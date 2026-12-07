const {test}=require('node:test');const assert=require('node:assert/strict');const vm=require('node:vm');const fs=require('node:fs');
function setup(){
 class Element{
  constructor(){this.listeners={};this.children=[];this.value='';this.open=false;this.classList={add(){}};this.hidden=false;}
  addEventListener(n,f){this.listeners[n]=f;} append(...els){this.children.push(...els);} replaceChildren(){this.children=[];} remove(){} focus(){} setAttribute(){} showModal(){this.open=true;} close(){this.open=false;this.listeners.close?.();}
  querySelector(s){return elements.get(s)||null;} querySelectorAll(){return [];} async click(){return this.listeners.click?.({target:this});}
 }
 const elements=new Map();for(const s of ['[data-assistant-rows]','[data-assistant-save]','[data-assistant-path]','[data-assistant-choose]','[data-assistant-test]','[data-assistant-path-area]','[data-assistant-manual]','.assistant-tools','[data-assistant-refresh]'])elements.set(s,new Element());
 const dialog=new Element(), calls=[],notices=[];const status={selected:'workbuddy',platform:'darwin',items:['codex','workbuddy'].map(id=>({id,name:id,installed:true,skillStatus:'installed'}))};
 let respond=async()=>status;
 const window={showToast:(...args)=>notices.push(args),dispatchEvent(){}};
 vm.runInNewContext(fs.readFileSync('static/writing-assistants.js','utf8'),{window,document:{getElementById:()=>dialog,createElement:()=>new Element(),querySelectorAll:()=>[]},CustomEvent:class{},fetch:async(url,options)=>{calls.push({url,options});return {ok:true,json:()=>respond(url,options)};}});
 const drain=async()=>{for(let i=0;i<15;i++)await Promise.resolve();};
 const choose=id=>{const row=elements.get('[data-assistant-rows]').children.find(row=>row.children[0].children[0].value===id);row.children[0].children[0].listeners.change();};
 return {api:window.WritingAssistants,dialog,calls,notices,drain,choose,status,setReply:fn=>respond=fn,save:()=>elements.get('[data-assistant-save]').click()};
}
test('script modal saves explicit choice without changing global default',async()=>{
 const h=setup();await h.drain();let saved;
 await h.api.open({agentId:'codex',isCurrent:()=>true,onSave:async id=>saved=id});await h.save();
 assert.equal(saved,'codex');const request=h.calls.find(c=>c.url.endsWith('/configure'));
 assert.equal(JSON.parse(request.options.body).selectDefault,false);assert.equal(h.api.label(),'WorkBuddy 生成');assert.equal(h.dialog.open,false);
});
test('failed script persistence keeps modal open and does not report success',async()=>{
 const h=setup();await h.drain();await h.api.open({agentId:'codex',isCurrent:()=>true,onSave:async()=>{throw new Error('保存失败');}});await h.save();
 assert.equal(h.dialog.open,true);assert.equal(h.notices.at(-1)[0],'保存失败');
});
test('late configuration response cannot save or close a different script dialog',async()=>{
 const h=setup();await h.drain();let current=true,resolve,oldSaved=false;
 const scope={agentId:'codex',isCurrent:()=>current,onSave:async()=>oldSaved=true};await h.api.open(scope);
 h.setReply((url)=>url.endsWith('/configure')?new Promise(r=>resolve=r):h.status);const pending=h.save();await h.drain();
 current=false;h.api.closeScope(scope);await h.api.open({agentId:'workbuddy',isCurrent:()=>true,onSave:async()=>{}});
 resolve(h.status);await pending;assert.equal(oldSaved,false);assert.equal(h.dialog.open,true);
});
test('global configuration still changes default without scoped persistence',async()=>{
 const h=setup();await h.drain();await h.api.open();h.choose('codex');h.setReply(async()=>({...h.status,selected:'codex'}));await h.save();assert.equal(h.api.label(),'Codex 生成');
});
test('queued close event from previous dialog does not reset a newly opened scope',async()=>{
 const h=setup();await h.drain();let saved;
 const old={agentId:'codex',isCurrent:()=>true,onSave:async()=>{}};
 await h.api.open(old);h.api.closeScope(old);
 await h.api.open({agentId:'workbuddy',isCurrent:()=>true,onSave:async agent=>saved=agent});
 h.dialog.listeners.close();await h.save();assert.equal(saved,'workbuddy');
});
test('rewrite configuration callback fires only after successful global save',async()=>{
 const h=setup();await h.drain();let configured='';
 await h.api.open({onConfigured:agent=>configured=agent});
 assert.equal(configured,'');h.choose('codex');
 h.setReply(async()=>({...h.status,selected:'codex'}));await h.save();
 assert.equal(configured,'codex');assert.equal(h.api.selected(),'codex');
 const request=h.calls.find(c=>c.url.endsWith('/configure'));
 assert.equal(JSON.parse(request.options.body).selectDefault,true);
});
test('cancelled rewrite configuration does not invoke continuation',async()=>{
 const h=setup();await h.drain();let configured=false;
 await h.api.open({onConfigured:()=>configured=true});h.dialog.close();
 assert.equal(configured,false);
});
