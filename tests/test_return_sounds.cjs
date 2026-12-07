const {test}=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const flush=async()=>{for(let i=0;i<10;i++)await new Promise(setImmediate)};
function setup({native=false}={}) {
 const queue=[{id:'a',token:'ta'},{id:'b',token:'tb'}],heard=[],acks=[],events={},timers=[];
 let clock=0;
 let available=false,playOK=true,failAck=false,lease=null;
 const window={WorkbenchNativeReturnNotifications:native,addEventListener:(n,f)=>events[n]=f,
   WorkbenchReturnFeedback:{canPlay:()=>available,play:async()=>{if(playOK)heard.push(lease.id);return playOK}}};
 vm.runInNewContext(fs.readFileSync('static/return-sounds.js','utf8'),{window,document:{hidden:true,addEventListener:(n,f)=>events[n]=f},
  Date:{now:()=>clock},crypto:{randomUUID:()=> 'client'},AbortController,setTimeout:(f)=>{timers.push(f);return timers.length},clearTimeout(){},
  fetch:async(url,options)=>{const body=JSON.parse(options.body);let result={};
   if(url.endsWith('/claim')) {assert.equal(body.clientId,'client'); if(!lease)lease=queue[0]||null;result={item:lease};}
   if(url.endsWith('/ack')){assert.equal(body.token,lease.token);if(failAck)throw Error('offline');acks.push(body.id);queue.shift();lease=null;}
   if(url.endsWith('/release')){assert.equal(body.token,lease.token);lease=null;}
   return {ok:true,status:200,json:async()=>result};}
 });
 return {heard,acks,queue,window,unlock:()=>{available=true},failPlay:()=>{playOK=false},allowPlay:()=>{playOK=true},failAck:v=>{failAck=v},tick:async()=>{clock+=1500;await window.WorkbenchReturnSounds?.sync();await flush()}};
}
test('background unlocked playback drains all accounts one by one; locked audio does not consume',async()=>{
 const t=setup();await flush();assert.equal(t.heard.length,0);assert.equal(t.queue.length,2);
 t.unlock();await t.tick();assert.deepEqual(t.heard,['a']);assert.deepEqual(t.acks,['a']);
 await t.tick();assert.deepEqual(t.heard,['a','b']);assert.equal(t.queue.length,0);
});
test('failed playback stays pending; failed acknowledgement retries without playing again',async()=>{
 const t=setup();await flush();t.unlock();t.failPlay();await t.tick();assert.equal(t.queue.length,2);assert.equal(t.acks.length,0);
 t.allowPlay();t.failAck(true);await t.tick();assert.deepEqual(t.heard,['a']);
 t.failAck(false);await t.tick();assert.deepEqual(t.heard,['a']);assert.deepEqual(t.acks,['a']);
 await t.tick();assert.deepEqual(t.heard,['a','b']);
});
test('new desktop owns its sound independently of the webview',async()=>{
 const t=setup({native:true});t.unlock();await t.tick();assert.equal(t.heard.length,0);assert.equal(t.queue.length,2);
});
