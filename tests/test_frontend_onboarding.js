import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const nodes = new Map();
function node(id) { if(!nodes.has(id))nodes.set(id,{hidden:false,open:false,innerHTML:'',handlers:{},querySelector(){return null;},querySelectorAll(){return [];},prepend(){},addEventListener(k,f){this.handlers[k]=f;},showModal(){this.open=true;},close(){this.open=false;}});return nodes.get(id); }
const pending=[];
const window={addEventListener(){},showToast(){},selectWorkspaceModule(){}};
const ctx={window,document:{getElementById:node,querySelector(){return node('target');}},fetch(url,options){return new Promise(resolve=>pending.push({url,options,resolve}));},console,setTimeout(){return 1;},clearTimeout(){}};
vm.runInNewContext(fs.readFileSync(new URL('../static/onboarding.js',import.meta.url),'utf8'),ctx);
const api=window.onboardingModule;
const view=(account, currentStep='creation')=>({accountId:account,visible:true,collapsed:false,currentStep,steps:Object.fromEntries(['preparation','sources','creation','publication','review'].map(k=>[k,{completed:k==='preparation'}])),current:{profileReady:true,hasScript:false,hasPublished:false,hasReview:false,hasTopics:false},targets:{scriptId:null,workId:null},draft:{offer:'',audience:'',goal:''},collection:{status:'idle'}});
const resolve=(i,value)=>pending[i].resolve({ok:true,json:async()=>value});
const tick=()=>new Promise(r=>setImmediate(r));
api.onAccountChange('a');api.onAccountChange('b');
resolve(1,view('b'));await tick();resolve(0,view('a','review'));await tick();
assert.equal(api.state.view.accountId,'b');
assert.match(node('homeOnboarding').innerHTML,/添加选题/);
assert.doesNotMatch(node('homeOnboarding').innerHTML,/<textarea|<input|<table/);
assert.equal(pending.length,2);
assert.ok(pending.every(x=>x.url.endsWith('/onboarding')&&!x.options.method),'read must not trigger login, collection, or AI');
api.onAccountChange('channels');resolve(2,{...view('channels'),visible:false});await tick();
assert.equal(node('homeOnboarding').hidden,true);
api.onAccountChange('broken');pending[3].resolve({ok:false,json:async()=>({detail:{message:'读取失败'}})});await tick();
assert.match(node('homeOnboarding').innerHTML,/重试/);assert.doesNotMatch(node('homeOnboarding').innerHTML,/0 \/ 5/);
const next=api.helpers.nextAction(view('x','publication'));
assert.equal(next.action,'scripts');assert.equal(next.secondary,'publish');
console.log('onboarding: stale responses, channels visibility, pure guide, error truthfulness, read-only requests passed');

// A running collection must unlock its existing button without replacing draft inputs.
api.state.account='b';api.state.view=view('b');api.state.login={status:'logged_in'};
const syncButton={disabled:true};
node('onboardingModal').querySelector=selector=>selector.includes('action="sync"')?syncButton:null;
const retry=()=>node('homeOnboarding').handlers.click({target:{closest:()=>({dataset:{obAction:'retry'},disabled:false})}});
retry();resolve(pending.length-1,{...view('b'),collection:{status:'success',running:false}});await tick();
assert.equal(api.helpers.connectionView().action,'position');
retry();resolve(pending.length-1,{...view('b'),collection:{status:'running',running:true}});await tick();
assert.equal(api.helpers.connectionView().action,'position');
assert.match(api.helpers.connectionView().message,/正在同步/);

// Closing while enhancement is pending must discard the result and release busy state.
api.state.draft={businessPositioning:'我的定位',targetAudience:'我的人群'};api.state.step=2;
node('onboardingModal').open=true;
function clickAction(name){node('onboardingModal').handlers.click({target:{closest:()=>({dataset:{obAction:name},disabled:false})}});}
clickAction('enhance');const enhanceIndex=pending.length-1;assert.equal(api.state.busy,true);
clickAction('close');await tick();resolve(pending.length-1,{});await tick();
resolve(pending.length-1,view('b'));await tick();
assert.equal(node('onboardingModal').open,false);
resolve(enhanceIndex,{businessPositioning:'不应覆盖的迟到结果'});await tick();
assert.equal(api.state.busy,false);assert.equal(api.state.draft.businessPositioning,'我的定位');
console.log('onboarding: collection unlock and closed enhancement regressions passed');

const complete={...view('b','complete'),collapsed:true,dismissed:false};
for(const step of Object.values(complete.steps))step.completed=true;
retry();resolve(pending.length-1,complete);await tick();
assert.match(node('homeOnboarding').innerHTML,/home-link-button" data-ob-action="dismiss">我已知悉使用，关闭引导！/);
assert.match(node('homeOnboarding').innerHTML,/onboarding-track/);
assert.doesNotMatch(node('homeOnboarding').innerHTML,/>收起<|>展开引导</);
clickAction('dismiss');await tick();
assert.equal(JSON.parse(pending.at(-1).options.body).dismissed,true);
resolve(pending.length-1,{});await tick();resolve(pending.length-1,{...complete,dismissed:true});await tick();
assert.equal(node('homeOnboarding').hidden,true);
retry();resolve(pending.length-1,{...view('b'),collapsed:true});await tick();
assert.equal(node('homeOnboarding').hidden,false);
assert.match(node('homeOnboarding').innerHTML,/onboarding-track/);
assert.match(node('homeOnboarding').innerHTML,/我已知悉使用，关闭引导！/);
for(let count=0;count<5;count++){
  const incomplete=view('b');
  Object.values(incomplete.steps).forEach((step,i)=>{step.completed=i<count;});
  retry();resolve(pending.length-1,incomplete);await tick();
  assert.equal(node('homeOnboarding').hidden,false);
  assert.match(node('homeOnboarding').innerHTML,/data-ob-action="dismiss">我已知悉使用，关闭引导！/);
  clickAction('dismiss');await tick();
  assert.deepEqual(JSON.parse(pending.at(-1).options.body),{dismissed:true});
  resolve(pending.length-1,{});await tick();
  resolve(pending.length-1,{...incomplete,dismissed:true});await tick();
  assert.equal(node('homeOnboarding').hidden,true);
  retry();resolve(pending.length-1,{...incomplete,dismissed:true});await tick();
  assert.equal(node('homeOnboarding').hidden,true,'refresh preserves early dismissal');
}
console.log('onboarding: dismissal at every progress level and persisted hidden state passed');

// Sequential connection: opening a page never confirms login, and pending actions deduplicate.
api.state.view=view('b');api.state.connection={};api.state.login=null;api.state.step=0;
node('onboardingModal').open=true;
assert.equal(api.helpers.connectionView().action,'login');
clickAction('login');const loginIndex=pending.length-1;
clickAction('login');assert.equal(pending.length-1,loginIndex);
resolve(loginIndex,{status:'logged_in',message:'raw implementation detail'});await tick();
assert.equal(api.state.login,null);
assert.equal(api.helpers.connectionView().action,'check');
assert.doesNotMatch(node('onboardingModal').innerHTML,/raw implementation detail|onboarding-info/);
clickAction('check');resolve(pending.length-1,{status:'not_logged_in'});await tick();
assert.match(api.helpers.connectionView().message,/尚未检测到登录/);
clickAction('check');pending.at(-1).resolve({ok:false,json:async()=>({detail:'raw error'})});await tick();
assert.match(api.helpers.connectionView().message,/暂时无法检查/);
clickAction('check');resolve(pending.length-1,{status:'logged_in'});await tick();
assert.equal(api.helpers.connectionView().action,'sync');
assert.equal((node('onboardingModal').innerHTML.match(/class="am-primary-action"/g)||[]).length,1);
api.state.view.collection={status:'partial'};
assert.equal(api.helpers.connectionView().label,'重试同步');
api.state.view.collection={status:'success',lastResult:{count:0,scope:'recent30'}};
assert.match(api.helpers.connectionView().message,/近 30 天暂无作品/);
// Progress updates must not replace the positioning form being edited.
api.state.step=1;node('onboardingModal').innerHTML='定位草稿表单';
retry();resolve(pending.length-1,{...view('b'),collection:{status:'running',running:true}});await tick();
assert.equal(node('onboardingModal').innerHTML,'定位草稿表单');
console.log('onboarding: sequential login, error recovery, deduplication and draft preservation passed');

// The source step is a navigation guide, never an inline add form.
const sources={...view('b','sources'),current:{...view('b').current,hasKeywords:false,hasBloggers:false}};
retry();resolve(pending.length-1,sources);await tick();
assert.match(node('homeOnboarding').innerHTML,/准备内容来源/);
assert.match(node('homeOnboarding').innerHTML,/1 \/ 5/);
assert.match(node('homeOnboarding').innerHTML,/data-ob-action="radar"\s*>添加内容采集/);
assert.match(node('homeOnboarding').innerHTML,/data-ob-action="monitor"\s*>添加对标监控/);
assert.doesNotMatch(node('homeOnboarding').innerHTML,/<input|<textarea|<form/);
const destinations=[];window.selectWorkspaceModule=module=>destinations.push(module);
node('onboardingModal').open=false;
for(const module of ['radar','monitor']){
  clickAction(module);resolve(pending.length-1,sources);await tick();
  assert.equal(destinations.at(-1),module);
  assert.equal(node('onboardingModal').open,false);
}
retry();resolve(pending.length-1,{...sources,current:{...sources.current,hasKeywords:true}});await tick();
assert.match(node('homeOnboarding').innerHTML,/已添加/);
assert.equal(api.state.view.currentStep,'sources');
console.log('onboarding: five-step source status and module navigation passed');

// First creation without a saved topic starts in the weekly planner.
const creation=view('b','creation');
assert.equal(api.helpers.nextAction(creation).action,'topics');
clickAction('topics');resolve(pending.length-1,creation);await tick();
assert.equal(destinations.at(-1),'topics');
assert.equal(node('onboardingModal').open,false);
const planned={...creation,current:{...creation.current,hasTopics:true}};
assert.equal(api.helpers.nextAction(planned).action,'create');
assert.equal(api.helpers.nextAction(planned).secondary,'topics');
console.log('onboarding: first-topic navigation opens the weekly planner and preserves planned-topic flow');
