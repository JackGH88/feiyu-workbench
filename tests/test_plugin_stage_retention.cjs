const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm');
const source=fs.readFileSync('static/plugin-host.js','utf8');
function setup(){
 const events=[],stages=new Map();let available=true;
 const box={stages,hostStageSections:()=>[],document:{querySelectorAll:()=>[],getElementById:()=>null},rememberStage(){},restoreStage(){},isAvailable:()=>available};
 vm.createContext(box);vm.runInContext(source.slice(source.indexOf('  function showStage('),source.indexOf('  // ------------------------------------------------------------- 插件管理页面')),box);
 function stage(id,hidden){const item={pluginId:id,panel:{hidden},button:{hidden:false,classList:{add(){},remove(){}}},separator:{},show(){events.push([id,'show']);},hide(options){events.push([id,'hide',item.panel.hidden,options?.invalidate]);}};stages.set(id,item);return item;}
 return {box,events,stage,disable:()=>available=false};
}
test('stage switch suspends the previous plugin before hiding its layout',()=>{const h=setup();const a=h.stage('a',false),b=h.stage('b',true);h.box.showStage('b');assert.deepEqual(h.events,[['a','hide',false,undefined],['b','show']]);assert.equal(a.panel.hidden,true);assert.equal(b.panel.hidden,false);});
test('same-stage selection never hides the active panel',()=>{const h=setup(),a=h.stage('a',false);let hidden=false,writes=[];Object.defineProperty(a.panel,'hidden',{get:()=>hidden,set:v=>{writes.push(v);hidden=v}});h.box.showStage('a');assert.deepEqual(writes,[false]);assert.deepEqual(h.events,[['a','show']]);});
test('native stage suspends before hide; unavailability explicitly invalidates retained views',()=>{const h=setup();h.stage('a',false);h.box.onHostStageRender();assert.deepEqual(h.events,[['a','hide',false,undefined]]);h.disable();h.box.syncStages();assert.deepEqual(h.events.at(-1),['a','hide',true,true]);});
