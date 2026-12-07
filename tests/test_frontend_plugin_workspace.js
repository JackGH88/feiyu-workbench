import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const pending = () => { let resolve; const promise = new Promise(r => resolve = r); return {promise,resolve}; };
const requests = [];
let accountId = 'a', nextResponse;
const document = {
  readyState:'loading', addEventListener(){}, getElementById(){return null;}, querySelectorAll(){return [];},
  createElement(){return {setAttribute(){},hidden:false};}, body:{appendChild(){}},
};
const sandbox = {document, console, AbortController, URLSearchParams, FormData, CustomEvent:class{},
  WorkbenchScriptContext:()=>({accountId}), dispatchEvent(){}, setTimeout(){}, clearTimeout(){},
  fetch(url, options){requests.push({url,options});return nextResponse || Promise.resolve({ok:true,json:async()=>({plugins:[{id:'demo',installed:true,enabled:true}]})});},
};
sandbox.window=sandbox;
vm.runInNewContext(fs.readFileSync('static/plugin-host.js','utf8'),sandbox);
const host=sandbox.WorkbenchPlugins;
await host.refreshAll();
assert.equal(new URL(requests[0].url,'http://localhost').searchParams.get('accountId'),'a','list request carries workspace');
const held=pending();nextResponse=held.promise;
const old=host.refreshAll();
accountId='b';nextResponse=Promise.resolve({ok:false,json:async()=>({detail:{message:'offline'}})});
await host.onAccountChange('b');
assert.equal(host.getViews().length,0,'failed workspace load never keeps A views');
held.resolve({ok:true,json:async()=>({plugins:[{id:'demo',installed:true,enabled:true}]})});
await old;
assert.equal(host.getViews().length,0,'late A response cannot restore views');
nextResponse=Promise.resolve({ok:true,json:async()=>({plugins:[{id:'demo',installed:false,enabled:false}]})});
await host.refreshAll();assert.equal(host.isAvailable('demo'),false);
await host.api.install('demo');
assert.equal(new URL(requests.at(-1).url,'http://localhost').searchParams.get('accountId'),'b');
// Returning to A must not revive an earlier A request after A -> B -> A.
accountId='a';await host.onAccountChange('a');
const late=pending();nextResponse=late.promise;const oldA=host.refreshAll();
accountId='b';nextResponse=Promise.resolve({ok:true,json:async()=>({plugins:[]})});await host.onAccountChange('b');
accountId='a';nextResponse=Promise.resolve({ok:true,json:async()=>({plugins:[{id:'demo',installed:true,enabled:false}]})});await host.onAccountChange('a');
late.resolve({ok:true,json:async()=>({plugins:[{id:'demo',installed:true,enabled:true}]})});await oldA;
assert.equal(host.isAvailable('demo'),false,'old A response cannot undo the current A state');
await host.api.adoptPublishMedia('script-a','demo/media/a.mp4',false);
assert.equal(new URL(requests.at(-1).url,'http://localhost').searchParams.get('accountId'),'a','host media adoption carries workspace too');
accountId=null;await host.onAccountChange(null);const count=requests.length;
await host.refreshAll();assert.equal(requests.length,count,'no workspace must not request global plugins');
assert.equal(host.getViews().length,0);
console.log('plugin workspace request, stale response, failure and empty-state tests passed');
// A version change requires a fresh page, never mount two versions together.
accountId='a';let reloads=0;sandbox.location={reload(){reloads++;}};
nextResponse=Promise.resolve({ok:true,json:async()=>({plugins:[{id:'demo',installed:true,activeVersion:'1.0.0',resources:{scripts:[],styles:[]}}]})});
await host.onAccountChange('a');
accountId='b';nextResponse=Promise.resolve({ok:true,json:async()=>({plugins:[{id:'demo',installed:true,activeVersion:'1.1.0',resources:{scripts:[],styles:[]}}]})});
await host.onAccountChange('b');
assert.equal(reloads,1,'switching workspace versions reloads automatically');
assert.equal(requests.find(r=>r.options?.signal?.aborted)?.options.signal.aborted,true,'workspace switch aborts pending requests');
// Different content under the same version in another workspace also needs isolation.
accountId='a';nextResponse=Promise.resolve({ok:true,json:async()=>({plugins:[{id:'other',installed:true,activeVersion:'1.0.0',resourceRevision:'aaa',resources:{scripts:[],styles:[]}}]})});
await host.onAccountChange('a');
accountId='b';nextResponse=Promise.resolve({ok:true,json:async()=>({plugins:[{id:'other',installed:true,activeVersion:'1.0.0',resourceRevision:'bbb',resources:{scripts:[],styles:[]}}]})});
await host.onAccountChange('b');
assert.equal(reloads,2,'same version with different workspace content reloads');

const form = new FormData(); form.append('scriptId', 's1');
await host.api.pluginFetch('demo', 'POST', '/audio', form);
assert.equal(requests.at(-1).options.body, form, 'multipart body is passed unchanged');
assert.equal(requests.at(-1).options.headers, undefined, 'browser must set multipart boundary');
