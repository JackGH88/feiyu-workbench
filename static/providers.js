/* 本机模型配置：真实保存到系统密钥库；不持久缓存密钥，仅点击显示时读取已保存的值。 */
(() => {
  'use strict';
  const root=document.getElementById('providersContent');if(!root)return;
  const labels={text:'推理模型',image:'图片生成',data:'数据采集',parse:'视频链接解析',speech:'语音转文字',digital:'数字人',voice:'配音'};
  const choices={text:['deepseek','openai-compatible'],image:['volcengine'],data:['tikhub'],parse:['snapany'],speech:['qwen'],digital:['chanjing','heygen','digital-human-platform'],voice:['minimax','chanjing','heygen']};
  const names={deepseek:'DeepSeek 官方','openai-compatible':'自定义 OpenAI 兼容接口',volcengine:'火山引擎',tikhub:'TikHub',snapany:'SnapAny',qwen:'阿里云 · 千问','digital-human-platform':'数字人平台',chanjing:'蝉镜',heygen:'HeyGen',minimax:'MiniMax'};
  const links={deepseek:['https://platform.deepseek.com/','https://api-docs.deepseek.com/'],'openai-compatible':['',''],volcengine:['https://console.volcengine.com/ark','https://www.volcengine.com/docs/82379/1541523'],tikhub:['https://user.tikhub.io/','https://docs.tikhub.io/'],snapany:['https://platform.snapany.com/zh/console/keys','https://platform.snapany.com/zh/docs'],qwen:['https://help.aliyun.com/zh/model-studio/get-api-key','https://help.aliyun.com/zh/model-studio/qwen-asr-api-reference'],chanjing:['https://www.chanjing.cc/platform/api_keys','https://www.chanjing.cc/'],heygen:['https://app.heygen.com/developers/api','https://developers.heygen.com/'],minimax:['https://platform.minimax.cn/console/access?tab=api-keys','https://platform.minimax.cn/audio']};
  const subtitles={text:'文案创作与内容分析',image:'封面与创作图片',data:'关键词与博主数据',parse:'分享链接解析与媒体下载',speech:'本地音视频文案提取',digital:'数字人形象与视频生成',voice:'声音与语音合成'};
  const paths={text:'M13 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V10L13 3Z M13 3v7h7 M8 14h8 M8 17h5',image:'M11 4H5a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-6 M3 17l5-5 5 5 3-3 5 5 M18 2l1.4 3.6L23 7l-3.6 1.4L18 12l-1.4-3.6L13 7l3.6-1.4L18 2Z',data:'M12 3a9 9 0 1 0 9 9 M12 7a5 5 0 1 0 5 5 M12 12l8-8 M16 4h4v4',parse:'M10 13a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-2 2 M14 11a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l2-2',speech:'M4 10v4 M8 6v12 M12 3v18 M16 6v12 M20 10v4',digital:'M12 3a4 4 0 1 0 0 8 4 4 0 0 0 0-8 M5 21v-2a7 7 0 0 1 14 0v2',voice:'M8 6a4 4 0 0 1 8 0v6a4 4 0 0 1-8 0V6 M5 11v1a7 7 0 0 0 14 0v-1 M12 19v3 M8 22h8'};
  const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const svg=(path)=>`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${path}"/></svg>`;
  const arrow=svg('m7 10 5 5 5-5');
  const statuses={empty:'未配置',saved:'已保存 · 未验证',ok:'验证通过',error:'验证失败',dirty:'有修改 · 未保存'};
  let state=null,selected='text',dirty=false,busy=false,models=['deepseek-flash','deepseek-v4-pro'];
  const $=id=>root.querySelector('#'+id);
  async function request(path='',method='GET',body){
    const response=await fetch('/api/providers'+path,{method,headers:body?{'Content-Type':'application/json'}:{},body:body?JSON.stringify(body):undefined,cache:'no-store'});
    const data=await response.json();if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:data.detail?.message||'配置操作失败');return data;
  }
  function notice(message,error=false){const el=$('providersNotice');el.textContent=message;el.classList.toggle('error',error);el.hidden=!message;}
  function provider(){return state.selections[selected];}
  function picker(id,label,value,options){return `<div class="pv-field"><label id="${id}Label">${label}</label><div class="pv-picker"><button type="button" class="pv-control pv-trigger" id="${id}" aria-labelledby="${id}Label ${id}Value" aria-haspopup="listbox" aria-expanded="false"><span id="${id}Value">${esc(options.find(x=>x[0]===value)?.[1]||value)}</span>${arrow}</button><div class="pv-options" role="listbox" hidden>${options.map(([v,n])=>`<button type="button" role="option" aria-selected="${v===value}" data-value="${esc(v)}">${esc(n)}${v===value?' ✓':''}</button>`).join('')}</div></div></div>`;}
  function field(name,label,value){return `<div class="pv-field"><label for="pv-input-${name}">${label}</label><input class="pv-control" id="pv-input-${name}" data-field="${name}" value="${esc(value)}" autocomplete="off" spellcheck="false"></div>`;}
  function modelPicker(value){
    const options=[...new Set([...models,value].filter(Boolean))];
    return `<div class="pv-field"><div class="pv-model-label"><label for="pv-input-model">模型名称</label><button type="button" class="pv-link" id="pv-refresh">获取最新模型</button></div><div class="pv-picker pv-combo"><input class="pv-control" id="pv-input-model" data-field="model" value="${esc(value)}" placeholder="选择或填写模型名称" autocomplete="off" spellcheck="false"><button type="button" class="pv-trigger" id="pv-model" aria-label="选择模型" aria-haspopup="listbox" aria-expanded="false">${arrow}</button><div class="pv-options" role="listbox" aria-label="模型名称" hidden>${options.map(v=>`<button type="button" role="option" aria-selected="${v===value}" data-value="${esc(v)}">${esc(v)}</button>`).join('')}</div></div></div>`;
  }
  function verificationStatus(record,id){return record.verifications?.[id]?.status||(['digital','voice'].includes(id)?(record.configured?'saved':'empty'):record.status);}
  function verificationLabel(record,id,status=verificationStatus(record,id)){return status==='ok'&&['data','parse','digital','voice'].includes(id)?(record.verifications?.[id]?.level==='generation'?'生成验证通过':'凭据检查通过'):statuses[status];}
  function list(){const scroll=$('providersList')?.scrollTop||0;$('providersList').innerHTML=Object.keys(labels).map(id=>{const record=state.providers[state.selections[id]];const status=id===selected&&dirty?'dirty':verificationStatus(record,id);return `<button type="button" class="pv-item ${id===selected?'selected':''}" role="tab" aria-selected="${id===selected}" data-capability="${id}">${svg(paths[id])}<span><strong>${labels[id]}</strong><small class="pv-state-${status}">${verificationLabel(record,id,status)}</small></span></button>`;}).join('');$('providersList').scrollTop=scroll;}
  function render(){
    const p=provider(),record=state.providers[p],f=record.fields;
    const digitalPlatform=p==='digital-human-platform';
    root.innerHTML=`<header class="pv-header"><h2>模型配置</h2><p>配置第三方服务，本机创作账号共用，费用由服务商收取。</p></header><div class="pv-layout"><aside><div class="pv-label">基础服务</div><div id="providersList" role="tablist" aria-label="服务配置" aria-orientation="vertical"></div><p class="pv-local">本机共享配置 · 系统密钥库存储</p></aside><section id="providersDetail" role="tabpanel"><div class="pv-detail-head">${svg(paths[selected])}<div><h3>${labels[selected]}</h3><p>${subtitles[selected]}</p></div><span id="pv-status">${verificationLabel(record,selected)}</span></div><form id="providersForm">${picker('pv-platform','服务平台',p,choices[selected].map(x=>[x,names[x]]))}${'baseUrl' in f?field('baseUrl',digitalPlatform?'平台地址':'服务地址',f.baseUrl):''}${'appId' in f?field('appId','App ID',f.appId):''}<div class="pv-field"><label for="pv-secret">${p==='chanjing'?'Secret Key':'API Key'}</label><div class="pv-secret"><input class="pv-control" id="pv-secret" type="password" placeholder="${record.configured?'••••••••••••••••':'请输入服务商密钥'}" autocomplete="new-password"><button type="button" id="pv-show">显示</button></div></div>${selected==='text'?modelPicker(f.model):selected==='image'?picker('pv-model','图片模型',f.model,[['Seedream-5.5','Seedream-5.5']]):selected==='speech'?picker('pv-model','识别模型',f.model,[['qwen3-asr-flash','Qwen3-ASR-Flash']]):''}<div class="pv-links">${digitalPlatform?'<a id="pv-keys" target="_blank" rel="noopener noreferrer">获取 API Key ↗</a><a id="pv-docs" target="_blank" rel="noopener noreferrer">接入文档 ↗</a>':links[p][0]?`<a href="${links[p][0]}" target="_blank" rel="noopener noreferrer">获取凭据 ↗</a><a href="${links[p][1]}" target="_blank" rel="noopener noreferrer">使用文档 ↗</a>`:'使用兼容服务商提供的地址与模型 ID'}</div><div class="pv-actions"><button class="am-primary-action" id="pv-save" type="submit">保存配置</button><button type="button" class="am-secondary-action" id="pv-test">${digitalPlatform?'验证凭据':'测试连接'}</button><div class="pv-account-actions"><button type="button" class="pv-link" id="pv-balance" hidden>查询余额</button><button type="button" class="pv-link" id="pv-clear">清除配置</button></div></div><div id="pv-balance-result" role="status" hidden></div><p class="pv-note">${selected==='text'?'测试会发送简短生成请求，可能产生少量供应商费用。':selected==='image'?'测试将实际生成一张图片，按火山引擎价格计费。':selected==='parse'?'测试只查询 SnapAny 凭据可用性，不解析视频。':selected==='speech'?'测试将转写一段短音频，可能产生少量费用；不提供逐词时间轴。':'连接测试仅检查凭据，不代表实际生成已通过验收。'}</p></form><p id="providersNotice" role="status" hidden></p></section></div>`;
    list();
    const secretInput=$('pv-secret');let secretEdited=false;
    const balanceButton=$('pv-balance'), balanceResult=$('pv-balance-result');
    const appId=$('pv-input-appId'), baseUrl=$('pv-input-baseUrl');
    if(digitalPlatform){
      const updateLinks=()=>{
        const keys=$('pv-keys'), docs=$('pv-docs');
        try{
          const url=new URL(baseUrl.value.trim());
          if(!['https:','http:'].includes(url.protocol)||url.username||url.password||url.search||url.hash)throw Error();
          const base=url.href.replace(/\/+$/,'');
          keys.href=base+'/console/keys.html';
          docs.href=base+'/docs.html';
        }catch{
          keys.removeAttribute('href');
          docs.removeAttribute('href');
        }
      };
      updateLinks();
      baseUrl.addEventListener('input',updateLinks);
    }
    let balanceVersion=0;
    function resetBalance(){
      balanceVersion++;
      balanceResult.replaceChildren();
      balanceResult.hidden=true;
      balanceButton.hidden=digitalPlatform || (secretEdited ? !secretInput.value.trim() : !record.configured);
      balanceButton.textContent='查询余额';
      balanceButton.removeAttribute('aria-busy');
    }
    resetBalance();
    secretInput.oninput=()=>{secretEdited=true;resetBalance();};
    appId?.addEventListener('input',resetBalance);
    baseUrl?.addEventListener('input',resetBalance);
    balanceButton.onclick=async()=>{
      if(busy||balanceButton.hasAttribute('aria-busy'))return;
      resetBalance();
      const version=balanceVersion;
      const current=()=>balanceButton.isConnected&&version===balanceVersion;
      const body={fields:{}};
      if(appId)body.fields.appId=appId.value;
      if(baseUrl)body.fields.baseUrl=baseUrl.value;
      if(secretEdited)body.secret=secretInput.value;
      balanceButton.textContent='查询中…';
      balanceButton.setAttribute('aria-busy','true');
      try{
        const data=await request('/'+p+'/balance','POST',body);
        if(!current())return;
        if(data.balances){
          for(const {amount,unit} of data.balances){
            const row=document.createElement('div');
            const value=unit==='CNY'?'¥'+amount:unit==='USD'?'US$'+amount:amount+' '+unit;
            row.textContent=names[p]+' 可用余额 '+value;
            balanceResult.append(row);
          }
        }else{
          balanceResult.textContent=data.message;
          const consoleUrl=({qwen:'https://usercenter2.aliyun.com/',minimax:'https://platform.minimax.cn/console/recharge-records'})[p]||links[p][0];
          if(consoleUrl){
            const link=document.createElement('a');
            link.href=consoleUrl;link.target='_blank';link.rel='noopener noreferrer';
            link.textContent='前往控制台 ↗';
            balanceResult.append(' ',link);
          }
        }
      }catch(error){
        if(current())balanceResult.textContent=error.message;
      }finally{
        if(current()){
          balanceResult.hidden=false;
          balanceButton.textContent='查询余额';
          balanceButton.removeAttribute('aria-busy');
        }
      }
    };
    $('providersForm').oninput=()=>{dirty=true;$('pv-status').textContent=statuses.dirty;list();};
    root.querySelectorAll('.pv-picker').forEach(w=>{const trigger=w.querySelector('.pv-trigger'),menu=w.querySelector('.pv-options');trigger.onclick=()=>{const opening=menu.hidden;root.querySelectorAll('.pv-options').forEach(x=>x.hidden=true);root.querySelectorAll('.pv-trigger').forEach(x=>x.setAttribute('aria-expanded','false'));menu.hidden=!opening;trigger.setAttribute('aria-expanded',String(opening));if(opening)menu.querySelector('[aria-selected="true"]')?.focus();};menu.onkeydown=e=>{const items=[...menu.querySelectorAll('button')],index=items.indexOf(document.activeElement);if(e.key==='Escape'){menu.hidden=true;trigger.setAttribute('aria-expanded','false');trigger.focus();}if(['ArrowDown','ArrowUp'].includes(e.key)){e.preventDefault();items[(index+(e.key==='ArrowDown'?1:-1)+items.length)%items.length].focus();}};menu.onclick=async e=>{const option=e.target.closest('[data-value]');if(!option)return;const value=option.dataset.value;if(trigger.id==='pv-platform'){if(value===p){menu.hidden=true;trigger.setAttribute('aria-expanded','false');return;}if(dirty&&!confirm('切换平台将丢弃尚未保存的修改，是否继续？'))return;await operation(async()=>{state=await request('/selections/'+selected,'PUT',{provider:value});models=value==='deepseek'?['deepseek-flash','deepseek-v4-pro']:[];dirty=false;render();});}else {if($('pv-model')&&$('pv-model').id==='pv-model'&&$('pv-modelValue'))$('pv-modelValue').textContent=option.textContent.replace(' ✓','');if($('pv-model')&&$('pv-model').dataset)$('pv-model').dataset.value=value;if($('pv-model')&&root.querySelector('[data-field="model"]'))root.querySelector('[data-field="model"]').value=value;dirty=true;list();menu.hidden=true;trigger.setAttribute('aria-expanded','false');trigger.focus();$('pv-status').textContent=statuses.dirty;}};});
    let revealing=false;
    $('pv-show').onclick=async()=>{
      if(revealing||busy)return;
      const i=secretInput,button=$('pv-show');
      if(i.type==='text'){
        i.type='password';if(!secretEdited)i.value='';button.textContent='显示';return;
      }
      if(secretEdited||!record.configured){i.type='text';button.textContent='隐藏';return;}
      // 显隐只影响密钥控件，不进入整页禁用态，避免侧栏透明度闪动。
      revealing=true;button.setAttribute('aria-busy','true');
      try{
        const data=await request('/'+p+'/reveal','POST',{});
        if(!i.isConnected||!i.getClientRects().length||secretEdited)return;
        i.value=data.secret;i.type='text';button.textContent='隐藏';
      }catch(error){if(i.isConnected&&i.getClientRects().length)notice(error.message,true);}
      finally{revealing=false;button.removeAttribute('aria-busy');}
    };
    $('providersForm').onsubmit=e=>{e.preventDefault();operation(async()=>{const fields={...f};root.querySelectorAll('[data-field]').forEach(i=>fields[i.dataset.field]=i.value);if(selected!=='text'&&$('pv-model')?.dataset.value)fields.model=$('pv-model').dataset.value;const body={fields};if(secretEdited&&$('pv-secret').value)body.secret=$('pv-secret').value;state=await request('/'+p,'PUT',body);dirty=false;render();notice('配置已保存，密钥保存在系统密钥库。');});};
    $('pv-clear').onclick=()=>{if(!confirm(digitalPlatform?'清除数字人平台的配置和 API Key？':'清除该平台的配置？数字人和配音共用的凭据会一并清除。'))return;operation(async()=>{state=await request('/'+p,'DELETE');dirty=false;render();notice('配置已清除。');});};
    $('pv-test').onclick=()=>{if(dirty){notice('请先保存修改，再测试连接。',true);return;}operation(async()=>{try{state=await request('/test/'+selected,'POST');render();notice(digitalPlatform?'凭据检查通过': ['data','parse','digital','voice'].includes(selected)?'凭据检查通过，实际业务生成尚需验收。':'实际调用验证通过。');}catch(error){state=await request();render();throw error;}});};
    if($('pv-refresh'))$('pv-refresh').onclick=()=>{if(dirty){notice('请先保存配置，再获取模型。',true);return;}operation(async()=>{models=(await request('/models/text')).models;render();notice(`已获取 ${models.length} 个模型；仍可手动填写模型名称。`);});};
  }
  async function operation(action){if(busy)return;busy=true;root.setAttribute('aria-busy','true');const old=root.querySelectorAll('button,input');old.forEach(x=>x.disabled=true);try{await action();}catch(e){notice(e.message,true);}finally{busy=false;root.removeAttribute('aria-busy');root.querySelectorAll('button,input').forEach(x=>x.disabled=false);}}
  root.addEventListener('click',e=>{const tab=e.target.closest('[data-capability]');if(tab&&!busy){if(dirty&&!confirm('切换服务将丢弃未保存的修改，是否继续？'))return;selected=tab.dataset.capability;dirty=false;render();}if(!e.target.closest('.pv-picker')){root.querySelectorAll('.pv-options').forEach(x=>x.hidden=true);root.querySelectorAll('.pv-trigger').forEach(x=>x.setAttribute('aria-expanded','false'));}});
  async function load(){if(state)return;root.innerHTML='<p role="status">正在读取本机配置…</p>';try{state=await request();render();}catch(e){root.innerHTML=`<p role="alert">${esc(e.message)}</p><button id="pv-retry">重试</button>`;$('pv-retry').onclick=load;}}
  window.providersModule={open:async (id,channel)=>{if(dirty&&!confirm('离开将丢弃未保存的修改，是否继续？'))return;dirty=false;if(id in labels)selected=id;window.selectWorkspaceModule?.('providers');await load();if(state&&channel&&choices[selected].includes(channel))await operation(async()=>{state=await request('/selections/'+selected,'PUT',{provider:channel});render();});else if(state)render();},hasUnsavedChanges:()=>dirty};
  window.addEventListener('workspace-module-change',e=>{if(e.detail.module==='providers')load();else {const i=$('pv-secret');if(i){i.type='password';if(!dirty)i.value='';$('pv-show').textContent='显示';}}});
})();
