import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const source = fs.readFileSync('static/app.js', 'utf8').split('// Save existing editor drafts before a process restart; never discard failed saves.')[1];
function setup() {
 const calls=[], listeners = new Map();
 const sandbox={Error,Promise,setTimeout,addEventListener:(type,handler)=>listeners.set(type,handler),settingsModule:{hasUnsavedChanges:()=>true},
  reviewModule:{state:{noteDirty:false}},hasUnsavedCreation:()=>false,
  commitWorkspaceTitleEdit:async()=>calls.push('title'),workspaceTitleEdit:null,
  flushStructureDraft:async()=>true,flushRewriteDraftSave:async()=>calls.push('rewrite'),
  linkRewriteSaveInFlight:false,linkRewriteQueuedSave:false,writeContentSaveInFlight:false,
  writeContentDirty:false,rewriteDraftDirty:false,titlePlatforms:[],publishDraftBuffers:new Map(),
  saveWorkspaceActiveSelection:()=>calls.push('selection')};
 sandbox.window=sandbox;vm.runInNewContext(source,sandbox);return {sandbox,calls};
}
{
 const {sandbox,calls}=setup();
 await assert.rejects(sandbox.prepareWorkbenchUpdate(),e=>e.code==='UNSAVED_WORKBENCH_FORMS');
 assert.deepEqual(calls,[]);
 await sandbox.prepareWorkbenchUpdate({discardUnsaved:true});
 assert.deepEqual(calls,['title','rewrite','selection'],'explicit discard still flushes autosaved editors');
}
{
 const {sandbox}=setup();sandbox.rewriteDraftDirty=true;
 await assert.rejects(sandbox.prepareWorkbenchUpdate({discardUnsaved:true}),/内容保存失败/);
}
console.log('restart save guard: default protection, explicit form discard and failed autosave passed');
