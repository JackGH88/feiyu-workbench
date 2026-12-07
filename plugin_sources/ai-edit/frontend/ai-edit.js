/* Independent AI editing UI; every asynchronous update is bound to account + script. */
(() => {
  'use strict';
  const ID='ai-edit';
  function mount(panel,host){
    panel.classList.add('ae'); panel.innerHTML=window.AIEditTemplate;
    const $=id=>panel.querySelector('#ae-'+id);
    const ctx=()=>window.WorkbenchScriptContext?.()||{};
    let owner=null, epoch=0, visible=false, busy=false, state=null, selectedResult='', pendingSkill='preset', retryId=null;
    let assistantScope=null, agentSaving=false;
    const assistantNames={codex:'Codex',workbuddy:'WorkBuddy'};
    let failures=0, refreshSequence=0, streamConnected=false, unwatch=null, disconnectTimer=null, needsSync=false;
    let poll=null, saveTimer=null, saveQueue=Promise.resolve(), dirty=false, savedError=false;
    const unsaved=new Map();const ownerKey=o=>JSON.stringify([o.accountId,o.scriptId]);
    const same=(e,o)=>visible&&epoch===e&&owner?.accountId===o.accountId&&owner?.scriptId===o.scriptId&&ctx().accountId===o.accountId&&ctx().scriptId===o.scriptId;
    const call=(method,path,body,o=owner)=>host.api.pluginFetch(ID,method,path,body,o.accountId);
    const scriptPath=o=>'/scripts/'+encodeURIComponent(o.scriptId);
    const toast=(s,type='success')=>host.toast(s,type);
    function error(err){if(err?.code!=='stale_workspace'&&err?.message)toast(err.message,'error');}
    function size(){const e=$('requirements');if(e.hidden)return;e.style.height='110px';e.style.height=Math.max(110,e.scrollHeight)+'px';}
    let width=0;new ResizeObserver(es=>{if(width!==es[0].contentRect.width){width=es[0].contentRect.width;size();}}).observe($('requirements'));
    function currentTask(){
      const task=state?.tasks?.find(t=>t.id===state?.draft?.latestTaskId)||state?.tasks?.[0];
      return !task||task.status==='cancelled'||(task.sourceId&&task.sourceId!==state?.source?.id)?null:task;
    }
    function label(){
      const task=currentTask(),name=task?.assistantName||assistantNames[task?.agentId]||assistantNames[state?.draft?.agentId]||'Codex';
      const refill=task&&(task.agentSessionStatus==='missing'||['prepared','launch_failed'].includes(task.status));
      $('submit').textContent=busy?'正在处理…':refill?'重新填入指令':task?(['saved','completed'].includes(task.status)?'再次剪辑':'返回 '+name):name+' 剪辑';
      $('submit').disabled=busy||agentSaving||(!task&&(!state?.source||savedError));
      $('submit').setAttribute('aria-busy',String(busy));$('configure').disabled=busy||agentSaving||!state;
    }
    function selectedSkill(){return state?.skills?.find(s=>s.id===state.draft.skillId)||state?.skills?.[0];}
    function renderForm(){const source=state.source; $('fileLabel').textContent=source?.name||'添加录好的口播视频';$('fileLabel').title=source?.name||'';
      $('fileHint').textContent=source?(source.size/1024/1024).toFixed(1)+' MB · 已添加':'点击选择，或拖入视频文件';$('replace').hidden=!source;
      const skill=selectedSkill();$('skillTitle').textContent=skill?.name||'选择剪辑 Skill';$('skillDesc').textContent=skill?.description||'';
      $('requirements').value=state.draft.requirements||''; size(); label();
    }
    function renderResults(){
      const results=state?.results||[];const old=selectedResult;
      if(!results.some(r=>r.id===selectedResult))selectedResult=results[0]?.id||'';
      $('version').replaceChildren(...results.map((r,i)=>{const o=document.createElement('option');o.value=r.id;o.textContent=(i===0?'最新版本':'历史版本')+' · '+new Date(r.createdAt).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'});return o;}));
      $('version').value=selectedResult;$('version').hidden=!results.length;$('record').hidden=!results.length;$('empty').hidden=!!results.length;
      const r=results.find(r=>r.id===selectedResult);const video=$('resultVideo');
      if(r){const url='/api/plugins/ai-edit/results/'+encodeURIComponent(r.id)+'/file?accountId='+encodeURIComponent(owner.accountId);
        if(video.dataset.result!==r.id){video.pause();video.src=url;video.dataset.result=r.id;}
        panel.querySelector('.result-badge').textContent=({linked:'已用于发布',history:'历史版本',failed:'已保存 · 发布关联失败',pending:'已保存 · 等待关联'})[r.publishStatus];
        panel.querySelector('.media-spec').textContent=r.width+' × '+r.height;
        $('retryAdopt').hidden=!['failed','pending'].includes(r.publishStatus);
      }else{video.pause();video.removeAttribute('src');video.dataset.result='';video.load();$('retryAdopt').hidden=true;}
      const task=currentTask();retryId=task?.id||null;
      $('taskStatus').textContent=task?({prepared:'任务已准备，等待打开助手。',opened:'已在助手中预填剪辑任务，请发送并按步骤确认预览。',launch_failed:task.error||'助手打开失败，可重新打开。',saved:'成片已保存。',completed:'成片已回传。',cancelled:'此任务因插件重新安装已失效，请重新发起剪辑。'})[task.status]||'':'';
      // Old launch errors are persisted; render assistant mismatches against the live selection.
      if(task?.status==='launch_failed'&&/^此任务(?:原来使用 |使用另一助手)/.test(task.error||'')){
        const current=assistantNames[state?.draft?.agentId];
        const original=task.assistantName||({codex:'Codex',workbuddy:'WorkBuddy'})[task.agentId];
        $('taskStatus').textContent=current===original?'':original&&current&&current!=='待配置Agent'
          ?`此任务原来使用 ${original}，当前选中的是 ${current}。请在“配置助手”中切回 ${original} 后重试，或使用 ${current} 重新生成任务。`:'';
      }
      if(task?.agentSessionStatus==='missing')$('taskStatus').textContent='未找到原对话，可重新填入本次剪辑指令。';
      label();
    }
    function flush(){
      clearTimeout(saveTimer);if(!owner||!state||!dirty)return saveQueue;
      const o={...owner},e=epoch,patch={requirements:$('requirements').value,skillId:state.draft.skillId};dirty=false;unsaved.set(ownerKey(o),patch);
      saveQueue=saveQueue.catch(()=>{}).then(()=>call('PUT',scriptPath(o)+'/draft',patch,o));
      saveQueue.then(()=>{if(unsaved.get(ownerKey(o))===patch)unsaved.delete(ownerKey(o));if(same(e,o)){savedError=false;label();}}).catch(err=>{if(same(e,o)){dirty=true;savedError=true;label();error(err);}});return saveQueue;
    }
    function scheduleRefresh(){
      clearTimeout(poll);poll=null;if(!visible||!owner?.scriptId)return;
      const task=state?.tasks?.[0];
      const idle=state&&(!task||['completed','cancelled'].includes(task.status));
      if(state&&(idle||streamConnected)&&!failures)return;
      const delay=failures?Math.min(2000*2**Math.min(failures-1,4),30000):30000;
      poll=setTimeout(()=>{poll=null;if(document.hidden||busy){scheduleRefresh();return;}return refresh();},delay);
    }
    async function refresh(initial=false){const o={...owner},e=epoch,sequence=++refreshSequence;
      clearTimeout(poll);poll=null;
      const current=()=>same(e,o)&&sequence===refreshSequence;
      try{const fresh=await call('GET',scriptPath(o),null,o);if(!current())return;
        if(initial||!state){state=fresh;const cached=unsaved.get(ownerKey(o));if(cached){Object.assign(state.draft,cached);dirty=true;}renderForm();}else if(state){state.tasks=fresh.tasks;state.results=fresh.results;state.draft.latestTaskId=fresh.draft.latestTaskId;if(!agentSaving)state.draft.agentId=fresh.draft.agentId;label();}
        renderResults();failures=0;$('loadError').hidden=true;$('loadError').textContent='';
      }catch(err){if(current()&&err.code!=='stale_workspace'){
        if(err.code==='network'){
          failures++;$('loadError').hidden=failures<3;
          $('loadError').textContent=failures>=3?'连接暂时中断，恢复后将自动更新。':'';
        }else{failures=0;$('loadError').hidden=false;$('loadError').textContent=err.message;}
      }}finally{if(current())scheduleRefresh();}
    }
    function startWatching(o,e){
      unwatch=host.watchChanges?.(event=>{
        if(!same(e,o))return;
        if(event.type==='disconnected'){
          streamConnected=false;if(!poll)scheduleRefresh();
          if(!disconnectTimer)disconnectTimer=setTimeout(()=>{
            disconnectTimer=null;if(same(e,o)&&!streamConnected){$('loadError').hidden=false;$('loadError').textContent='连接暂时中断，恢复后将自动更新。';}
          },15000);
          return;
        }
        if(event.type==='connected'){
          streamConnected=true;clearTimeout(disconnectTimer);disconnectTimer=null;
        }else if(!event.resync&&event.scriptId!==o.scriptId)return;
        clearTimeout(poll);poll=null;
        if(busy||document.hidden){needsSync=true;return;}
        refresh();
      });
    }
    document.addEventListener('visibilitychange',()=>{
      if(visible&&!document.hidden&&needsSync&&!busy){needsSync=false;refresh();}
    });
    async function action(fn){if(busy||!owner)return;const e=epoch,o={...owner};busy=true;label();try{await fn(o,e);}catch(err){if(same(e,o))error(err);}finally{if(same(e,o)){busy=false;label();if(needsSync){needsSync=false;refresh();}}}}
    async function upload(file){if(!file)return;await action(async(o,e)=>{await flush();const form=new FormData();form.append('file',file);await call('POST',scriptPath(o)+'/source',form,o);if(same(e,o)){await refresh(true);toast('原视频已添加');}});$('source').value='';}
    $('upload').onclick=$('replace').onclick=()=>$('source').click();$('source').onchange=e=>upload(e.target.files[0]);$('upload').ondragover=e=>e.preventDefault();$('upload').ondrop=e=>{e.preventDefault();upload(e.dataTransfer.files[0]);};
    $('requirements').oninput=()=>{dirty=true;size();clearTimeout(saveTimer);saveTimer=setTimeout(()=>flush(),450);};
    $('expand').onclick=()=>{const open=$('requirements').hidden;$('requirements').hidden=!open;$('expand').textContent=open?'收起':'展开';$('expand').setAttribute('aria-expanded',String(open));if(open)size();};
    function configureAssistant(){
      if(!state||busy||agentSaving)return;
      const o={...owner},e=epoch;
      assistantScope={agentId:state.draft.agentId,isCurrent:()=>same(e,o),onSave:async agentId=>{
        if(!same(e,o))throw new Error('脚本已切换，请在当前脚本中重新配置。');
        agentSaving=true;label();
        try{
          const draft=await call('PUT',scriptPath(o)+'/draft',{agentId},o);
          if(same(e,o)){++refreshSequence;state.draft.agentId=draft.agentId;renderResults();}
        }finally{if(same(e,o)){agentSaving=false;label();scheduleRefresh();}}
      }};
      window.WritingAssistants?.open(assistantScope);
    }
    $('configure').onclick=configureAssistant;window.addEventListener('writing-assistant-change',()=>{label();if(visible)renderResults();});
    function choose(id){pendingSkill=id;const skill=state.skills.find(s=>s.id===id);if(!skill)return;
      panel.querySelectorAll('.skill-gallery-card').forEach(b=>{b.classList.toggle('selected',b.dataset.skill===id);b.setAttribute('aria-pressed',String(b.dataset.skill===id));});
      panel.querySelectorAll('.skill-gallery-card .selection-dot').forEach(dot=>{dot.textContent=dot.closest('[data-skill]').dataset.skill===id?'✓':'';});$('pickerSelected').textContent='已选：'+skill.name;
    }
    function buildChoices(){const imported=$('importedSkills');imported.replaceChildren();state.skills.filter(s=>!s.preset).forEach(s=>{const b=document.createElement('button');b.className='skill-gallery-card';b.dataset.skill=s.id;b.innerHTML='<span class="skill-cover"><strong class="skill-cover-word">SKILL</strong><span class="selection-dot"></span></span>';const title=document.createElement('strong');title.textContent=s.name;const description=document.createElement('small');description.textContent=s.description;b.append(title,description);b.onclick=()=>choose(s.id);const row=document.createElement('div');row.className='skill-gallery-item';const remove=document.createElement('button');remove.className='skill-delete link';remove.textContent='删除';remove.setAttribute('aria-label','删除 '+s.name);remove.onclick=()=>{if(busy||!confirm('删除“'+s.name+'”？使用它的脚本将切回系统预设，历史任务和成片不受影响。'))return;action(async(o,e)=>{await flush();await call('DELETE','/skills/'+encodeURIComponent(s.id),null,o);for(const [key,patch] of unsaved){if(JSON.parse(key)[0]===o.accountId&&patch.skillId===s.id)patch.skillId='preset';}if(same(e,o)){state.skills=state.skills.filter(item=>item.id!==s.id);if(state.draft.skillId===s.id)state.draft.skillId='preset';if(pendingSkill===s.id)pendingSkill=state.draft.skillId;buildChoices();choose(pendingSkill);renderForm();toast('Skill 已删除');}});};row.append(b,remove);imported.append(row);});}
    $('chooseSkill').onclick=()=>{if(!state)return;buildChoices();choose(state.draft.skillId||'preset');$('styleDialog').showModal();};
    panel.querySelector('[data-skill="preset"]').onclick=()=>choose('preset');$('styleClose').onclick=$('styleCancel').onclick=()=>$('styleDialog').close();
    $('useSkill').onclick=()=>action(async(o,e)=>{state.draft.skillId=pendingSkill;dirty=true;await flush();if(same(e,o)){const s=selectedSkill();$('skillTitle').textContent=s.name;$('skillDesc').textContent=s.description;$('styleDialog').close();}});
    $('importSkill').onclick=()=>$('skillFile').click();$('skillFile').onchange=e=>{const f=e.target.files[0];if(!f)return;action(async(o,ep)=>{const form=new FormData();form.append('file',f);const skill=await call('POST','/skills',form,o);if(same(ep,o)){if(!state.skills.some(s=>s.id===skill.id))state.skills.push(skill);buildChoices();choose(skill.id);toast('Skill 已导入');}});e.target.value='';};
    $('submit').onclick=()=>{
      const task=currentTask();
      if(task)return action(async(o,e)=>{
        const refill=task.agentSessionStatus==='missing'||['prepared','launch_failed'].includes(task.status);
        const result=await call('POST','/tasks/'+encodeURIComponent(task.id)+(refill?'/refill-agent':'/open-agent'),{scriptId:o.scriptId},o);
        if(!same(e,o))return;
        task.agentSessionStatus=result.canRefill?'missing':result.refilled?'unbound':'bound';
        if(result.refilled&&['prepared','launch_failed'].includes(task.status))task.status='opened';
        renderResults();
        toast(result.canRefill?'未找到原对话，请点击“重新填入指令”。':result.refilled?'已重新填入原剪辑指令，请在助手中点击发送。':'已打开原会话');
      });
      if(!window.WritingAssistants?.isConfigured(state?.draft?.agentId)){configureAssistant();return;}
      return action(async(o,e)=>{await flush();const result=await call('POST',scriptPath(o)+'/tasks',{},o);if(same(e,o)){await refresh();toast(result.opened?'已打开助手，请发送预填任务。':'助手未打开，请重试或查看提示。',result.opened?'success':'error');}});
    };
    $('retryAdopt').onclick=()=>action(async(o,e)=>{await call('POST','/results/'+encodeURIComponent(selectedResult)+'/adopt',{},o);if(same(e,o))await refresh();});
    $('version').onchange=()=>{selectedResult=$('version').value;renderResults();};
    $('showPrompt').onclick=()=>{const s=selectedSkill();$('promptText').textContent='请使用 '+(s?.name||'所选 Skill')+' 剪辑原视频：'+(state?.source?.name||'尚未添加')+'\n\n补充要求：'+($('requirements').value||'无')+'\n\n提交时附上当前脚本快照、视频本机路径和完整 Skill。先确认分镜与预览；用户确认导出后渲染，并使用 video-workbench-return 回传到本次脚本，自动替换待发布视频。';$('promptDialog').showModal();};$('promptClose').onclick=()=>$('promptDialog').close();
    function hide(){window.WritingAssistants?.closeScope?.(assistantScope);assistantScope=null;agentSaving=false;flush();visible=false;unwatch?.();unwatch=null;streamConnected=false;needsSync=false;clearTimeout(disconnectTimer);disconnectTimer=null;epoch++;clearTimeout(poll);poll=null;panel.querySelectorAll('dialog[open]').forEach(d=>d.close());$('resultVideo').pause();}
    async function show(){hide();owner={...ctx()};visible=true;const e=epoch,o={...owner};state=null;dirty=false;savedError=false;busy=false;selectedResult='';failures=0;$('loadError').hidden=true;$('loadError').textContent='';renderResults();label();if(!o.scriptId){$('loadError').textContent='请先选择脚本。';$('loadError').hidden=false;return;}await saveQueue.catch(()=>{});if(!same(e,o))return;await refresh(true);
      if(!same(e,o))return;startWatching(o,e);
      call('GET','/environment',null,o).then(env=>{if(same(e,o)){$('environment').hidden=env.node&&env.ffmpeg&&env.ffprobe;$('environment').textContent=env.message;}}).catch(()=>{});
    }
    window.addEventListener('workbench:plugins-account-changed',hide);
    return {show,hide};
  }
  window.WorkbenchPlugins.registerPlugin({id:ID,hostApiVersion:'1',symbol:'✂',mount(host){let view;host.registerStageTab({id:ID,label:'AI 剪辑',afterStage:'edit',order:-10,mount:panel=>{view=mount(panel,host);},show:()=>view.show(),hide:()=>view.hide()});},
    renderDetail(body,host){const p=document.createElement('p');p.textContent='上传口播原视频，选择剪辑 Skill，在 Codex / WorkBuddy 中制作；确认导出后自动回传成片并关联发布视频。';body.append(p);const b=document.createElement('button');b.className='pm-text-btn is-danger';b.textContent='卸载插件';b.onclick=async()=>{if(!confirm('卸载 AI 剪辑？历史成片和已关联发布视频将保留，未完成任务的回传权限失效。'))return;try{await host.api.uninstall(ID);host.close();await host.refresh();}catch(e){host.toast(e.message,'error');}};body.append(b);}
  });
})();
