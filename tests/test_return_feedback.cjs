const {test}=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
function tab(store=new Map(),locks={request:async(k,f)=>f()}){
 const events={},toasts=[],tones=[];
 const document={hidden:false,hasFocus:()=>true,addEventListener:(n,f)=>events[n]=f};
 const parameter={setValueAtTime(){},linearRampToValueAtTime(){},exponentialRampToValueAtTime(){}};
 class Audio {state='running';currentTime=0;createOscillator(){return {frequency:{setValueAtTime:v=>tones.push(v)},connect(){},disconnect(){},start(){},stop(){queueMicrotask(()=>this.onended?.())}}}createGain(){return {gain:parameter,connect(){},disconnect(){}}}}
 const window={AudioContext:Audio,showToast:(...args)=>toasts.push(args)};
 vm.runInNewContext(fs.readFileSync('static/return-feedback.js','utf8'),{window,document,setTimeout,clearTimeout,navigator:{locks},localStorage:{getItem:k=>store.get(k),setItem:(k,v)=>store.set(k,v)}});
 return {api:window.WorkbenchReturnFeedback,window,document,events,toasts,tones};
}
test('same chime, duplicate and cross-tab/reload claims',async()=>{
 const store=new Map(),a=tab(store),b=tab(store);a.events.pointerdown({isTrusted:true});b.events.keydown({isTrusted:true});
 await Promise.all([a.api.notify('r','success',true),b.api.notify('r','success',true)]);
 assert.equal(a.toasts.length+b.toasts.length,1);assert.deepEqual(a.tones,[]);
 await tab(store).api.notify('r','success',true);assert.equal(store.size,1);
});
test('hidden events consumed, no replay; failure and locked audio retain text',async()=>{
 const t=tab();t.document.hidden=true;await t.api.notify('hidden','x',true);t.document.hidden=false;
 await t.api.notify('hidden','x',true);assert.equal(t.toasts.length,0);
 await t.api.notify('locked','x',true);assert.equal(t.toasts.length,1);assert.equal(t.tones.length,0);
 t.events.pointerdown({isTrusted:true});await t.api.notify('failure','failed',false);assert.equal(t.tones.length,0);assert.equal(t.toasts[1][1],'error');
 await t.api.notify('stale','x',true,()=>false);assert.equal(t.toasts.length,2);
});
test('account switch while waiting for tab lock suppresses delivery',async()=>{
 let fn;const t=tab(new Map(),{request:async(k,f)=>{fn=f}});let active=true;
 await t.api.notify('late','x',true,()=>active);active=false;fn();assert.equal(t.toasts.length,0);
});

test('legacy text delivery does not also sound; background native playback works',async()=>{
 const t=tab();let native=0;
 t.window.currentScriptId='script-b';
 t.window.webkit={messageHandlers:{workbenchReturnSound:{postMessage:async body=>{assert.equal(body.type,'return-success');native++;return true}}}};
 await t.api.notify('return:script-a:task-1','A 脚本回传成功',true,()=>true);
 await t.api.notify('return:script-a:task-1','A 脚本回传成功',true,()=>true);
 assert.equal(native,0);assert.equal(t.toasts.length,1);assert.equal(t.tones.length,0);
 t.document.hidden=true;assert.equal(await t.api.play(),true);assert.equal(native,1);
 await t.api.notify('failure','失败',false);assert.equal(native,1);
});
test('native bridge failure falls back to unlocked browser audio',async()=>{
 const t=tab();t.events.pointerdown({isTrusted:true});
 t.window.webkit={messageHandlers:{workbenchReturnSound:{postMessage:async()=>{throw Error('unavailable')}}}};
 await t.api.play();assert.deepEqual(t.tones,[880,1174.66]);
});
test('account change during native failure does not play fallback',async()=>{
 const t=tab();t.events.pointerdown({isTrusted:true});let current=true;
 t.window.webkit={messageHandlers:{workbenchReturnSound:{postMessage:async()=>{current=false;return false}}}};
 await t.api.play(()=>current);assert.equal(t.tones.length,0);
});

test('locked audio reports failure, unlocked background audio reports successful playback',async()=>{
 const t=tab();assert.equal(await t.api.play(),false);t.events.pointerdown({isTrusted:true});t.document.hidden=true;
 assert.equal(await t.api.play(),true);assert.deepEqual(t.tones,[880,1174.66]);
});

test('browser playback is acknowledged only after the final tone ends',async()=>{
 const t=tab();const endings=[];let resolved=false;
 const parameter={setValueAtTime(){},linearRampToValueAtTime(){},exponentialRampToValueAtTime(){}};
 t.window.AudioContext=class {state='running';currentTime=0;createOscillator(){const node={frequency:parameter,connect(){},disconnect(){},start(){},stop(){endings.push(()=>node.onended())}};return node}createGain(){return {gain:parameter,connect(){},disconnect(){}}}};
 t.events.pointerdown({isTrusted:true});const playing=t.api.play().then(v=>{resolved=v});
 await Promise.resolve();assert.equal(resolved,false);endings[0]();await Promise.resolve();assert.equal(resolved,false);
 endings[1]();await playing;assert.equal(resolved,true);
});
