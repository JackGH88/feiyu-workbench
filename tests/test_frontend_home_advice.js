import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const path = new URL('../static/home-advice.js', import.meta.url);
assert.ok(fs.existsSync(path), 'Dynamic home advice module is missing');
let click;
const root = {innerHTML: '', addEventListener(type,listener) {if(type==='click')click=listener;}};
const pending=[];
const window = {addEventListener(){}, clearTimeout(){}, setTimeout(){return 1;}};
const ctx = {window, document:{getElementById(id){return id==='homeAdvicePanel'?root:{hidden:false};}},
  fetch(url){ return new Promise(resolve=>pending.push({url,resolve})); }, console, Date, encodeURIComponent};
vm.runInNewContext(fs.readFileSync(path,'utf8'),ctx);
const api=window.homeAdviceModule;
api.onAccountChange('a');
api.onAccountChange('b');
const result=(title)=>({ok:true,json:async()=>({ready:true,status:'ready',advice:{title,reason:'<script>bad</script>',references:[],evidence:[],window:{},topicTitle:'title',angle:'angle'}})});
pending[1].resolve(result('B账号'));
await new Promise(resolve=>setImmediate(resolve));
pending[0].resolve(result('A账号'));
await new Promise(resolve=>setImmediate(resolve));
assert.ok(root.innerHTML.includes('B账号'));
assert.ok(!root.innerHTML.includes('A账号'));
assert.ok(!root.innerHTML.includes('<script>bad'));
assert.equal(pending.length,2,'Account read must not initiate a paid refresh');
console.log('home advice account isolation and escaped content: ok');

for (const [reasonCode, showSettings, showReview] of [
  ['insufficient_data',false,true],
  ['profile_incomplete',true,false],
  ['',false,false],
]) {
  api.onAccountChange('empty-'+reasonCode);
  pending.at(-1).resolve({ok:true,json:async()=>({ready:false,status:'idle',reason:'缺少前置条件',reasonCode})});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(root.innerHTML.includes('data-advice-action="settings"'),showSettings,reasonCode);
  assert.equal(root.innerHTML.includes('data-advice-action="review"'),showReview,reasonCode);
}

const beforeAuto=pending.length;
await click({target:{closest:selector=>selector==='[data-advice-action]'?{dataset:{adviceAction:'auto'}}:null}});
assert.equal(pending.length,beforeAuto,'Opening settings should not request a frontend quote');
assert.ok(root.innerHTML.includes('开启每日自动更新'));
assert.ok(!/价格|积分|收费|涨价/.test(root.innerHTML));
