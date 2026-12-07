const {test}=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const app=fs.readFileSync('static/app.js','utf8');
const code=app.slice(app.indexOf('function importedEditorSnapshot('),app.indexOf('let scriptListReadSequence = 0;'));
function setup(link=false){
 const area=value=>({value,selectionStart:1,selectionEnd:3,selectionDirection:'backward',scrollTop:12,scrollLeft:2,
   setSelectionRange(a,b,d){this.selectionStart=a;this.selectionEnd=b;this.selectionDirection=d}});
 const c={activeAccountId:'a',activeScriptId:'s',activeScript:{id:'s',accountId:'a',source:link?'link':'blank',content:'original',updatedAt:'before',writingState:{content:'original',structure:{keep:true}}},
   pendingScriptId:null,scriptSwitchSequence:1,rewriteDraft:area('original'),writeContentDraft:area('original'),
   writingState:{content:'original',structure:{keep:true}},rewriteDraftVersion:1,writeContentSaveSession:1,writingStateRequestVersion:1,
   rewriteDraftDirty:false,rewriteDraftSaveTimer:null,rewriteDraftState:'已保存',writeContentDirty:false,writeContentSaveInFlight:false,
   writeContentSaveQueued:false,writingStateLoading:false,writingGenerationInFlight:false,writeContentSaveStatus:'已保存',
   rendered:0,renderRewriteDraft(){c.rendered++},renderWriteContentSaveState(){c.rendered++}};
 vm.createContext(c);vm.runInContext(code,c);
 const notices=[{result:'updated',scriptId:'s'}];
 const latest={...c.activeScript,content:'new content',updatedAt:'after',writingState:{content:'new content',structure:{remote:true}}};
 return {c,notices,latest,snapshot:()=>c.importedEditorSnapshot(notices),apply:snapshot=>c.syncImportedEditor(snapshot,latest,notices)};
}
test('clean blank content updates in place with selection and unrelated fields preserved',()=>{
 const t=setup();t.apply(t.snapshot());assert.equal(t.c.rewriteDraft.value,'new content');assert.equal(t.c.activeScript.content,'new content');
 assert.equal(t.c.rewriteDraft.selectionStart,1);assert.equal(t.c.rewriteDraft.selectionEnd,3);assert.equal(t.c.rewriteDraft.selectionDirection,'backward');
 assert.equal(t.c.rewriteDraft.scrollTop,12);assert.equal(t.c.rendered,1);assert.equal(t.c.activeScriptId,'s');
});
test('linked writing content updates without modifying rewrite text or structure',()=>{
 const t=setup(true);t.apply(t.snapshot());assert.equal(t.c.writeContentDraft.value,'new content');
 assert.equal(t.c.rewriteDraft.value,'original');assert.equal(t.c.activeScript.content,'original');
 assert.equal(t.c.writingState.content,'new content');assert.equal(t.c.activeScript.writingState.structure.keep,true);
 assert.equal(t.c.writingState.structure.keep,true);assert.equal(t.c.writingStateRequestVersion,2);
});
test('edits before or during fetch are preserved and notice identifies deferred editor',()=>{
 for(const mode of ['before','during','same-value-new-edit','save-completed']){
   const t=setup();if(mode==='before')t.c.rewriteDraftDirty=true;
   const snapshot=t.snapshot();
   if(mode==='during')t.c.rewriteDraft.value='my draft';
   if(mode==='same-value-new-edit')t.c.rewriteDraftVersion++;
   if(mode==='save-completed')t.c.activeScript.updatedAt='local-save';
   const expected=t.c.rewriteDraft.value;t.apply(snapshot);
   assert.equal(t.c.rewriteDraft.value,expected,mode);assert.equal(t.c.rendered,0);assert.equal(t.notices[0].editorDeferred,true);
 }
});
test('pending autosaves and generation cannot be overwritten',()=>{
 for(const property of ['writeContentDirty','writeContentSaveInFlight','writeContentSaveQueued','writingStateLoading','writingGenerationInFlight']){
   const t=setup(true);t.c[property]=true;t.apply(t.snapshot());assert.equal(t.c.writeContentDraft.value,'original');assert.equal(t.notices[0].editorDeferred,true);
 }
 const t=setup();t.c.rewriteDraftState='自动保存中';t.apply(t.snapshot());assert.equal(t.c.rewriteDraft.value,'original');
});
test('account/script switches and roundtrips invalidate late editor refresh',()=>{
 for(const property of ['activeAccountId','activeScriptId','scriptSwitchSequence']){
   const t=setup(),snapshot=t.snapshot();t.c[property]=property==='scriptSwitchSequence'?3:'other';t.apply(snapshot);
   assert.equal(t.c.rewriteDraft.value,'original');assert.equal(t.c.rendered,0);
 }
});
test('new scripts, reused copies and unrelated updates do not snapshot editor',()=>{
 const t=setup();for(const notice of [{result:'created',scriptId:'s'},{result:'reused',scriptId:'s'},{result:'updated',scriptId:'other'}]){
   assert.equal(t.c.importedEditorSnapshot([notice]),null);
 }
});
test('bound return updates active task revision together with clean content',()=>{
 const t=setup();t.latest.writingAgentTask={taskId:'return-task',status:'applied',appliedAt:'new'};
 t.apply(t.snapshot());assert.equal(t.c.activeScript.writingAgentTask.appliedAt,'new');
 assert.equal(t.c.rewriteDraft.value,'new content');
});
