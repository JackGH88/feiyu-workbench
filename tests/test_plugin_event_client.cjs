const {test}=require('node:test');const assert=require('node:assert/strict');const vm=require('node:vm');const fs=require('node:fs');
test('host shares a stream, filters plugins, ignores stale account, and closes on unsubscribe',()=>{
 let account='a',hosts=[];const streams=[];
 class EventSource{constructor(url){this.url=url;this.events={};streams.push(this);}addEventListener(type,fn){this.events[type]=fn;}close(){this.closed=true;}}
 const window={WorkbenchScriptContext:()=>({accountId:account})};
 const document={readyState:'loading',addEventListener(){}};
 vm.runInNewContext(fs.readFileSync('static/plugin-host.js','utf8'),{window,document,EventSource,console});
 for(const id of ['ai-edit','other'])window.WorkbenchPlugins.registerPlugin({id,hostApiVersion:'1',mount:host=>hosts.push(host)});
 const a=[],b=[];const stopA=hosts[0].watchChanges(e=>a.push(e)),stopB=hosts[1].watchChanges(e=>b.push(e));
 assert.equal(streams.length,1);streams[0].events.ready();
 streams[0].events.change({data:JSON.stringify({pluginId:'ai-edit',scriptId:'s'})});
 assert.equal(a.length,2);assert.equal(b.length,1);
 account='b';streams[0].events.change({data:'{"resync":true}'});assert.equal(a.length,2);
 stopA();assert.ok(!streams[0].closed);stopB();assert.equal(streams[0].closed,true);
});
