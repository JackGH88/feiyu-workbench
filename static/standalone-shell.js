/* 独立版身份与版本入口，无平台登录/积分/更新请求。 */
(() => {
  'use strict';
  window.accountModule={requireLogin:async()=>true,getSession:()=>({mode:'standalone',loggedIn:false}),openLogin:()=>window.providersModule?.open(),sessionInvalid:()=>{},openPlans:()=>window.providersModule?.open(),refreshBalanceAfterGrant:async()=>{},updateTrialGift:()=>{}};
  const identity=document.getElementById('accountIdentity');
  const popover=document.getElementById('accountPopover');
  function positionMenu(){
    if(!popover?.matches(':popover-open'))return;
    const bounds=identity.getBoundingClientRect();
    const margin=12,gap=10;
    popover.style.maxHeight=`${window.innerHeight-margin*2}px`;
    const width=popover.offsetWidth,height=popover.offsetHeight;
    const above=bounds.top-height-gap;
    const top=above>=margin?above:Math.min(bounds.bottom+gap,window.innerHeight-height-margin);
    popover.style.left=`${Math.max(margin,Math.min(bounds.left,window.innerWidth-width-margin))}px`;
    popover.style.top=`${Math.max(margin,top)}px`;
    popover.style.bottom='auto';
  }
  if(identity){
    identity.innerHTML='<button type="button" class="standalone-identity-trigger" aria-label="打开工作台菜单" aria-haspopup="menu" aria-controls="accountPopover" aria-expanded="false"><span class="standalone-identity-copy"><strong>我的<span class="standalone-identity-expanded">工作台</span></strong><small>本机独立版</small></span></button>';
    const trigger=identity.querySelector('button');
    trigger.addEventListener('click',()=>{popover.togglePopover();positionMenu();trigger.setAttribute('aria-expanded',String(popover.matches(':popover-open')));});
    popover.addEventListener('toggle',()=>{trigger.setAttribute('aria-expanded',String(popover.matches(':popover-open')));positionMenu();});
    window.addEventListener('resize',positionMenu);
    window.addEventListener('scroll',positionMenu,true);
    new ResizeObserver(positionMenu).observe(identity);
  }
  const head=document.getElementById('accountPopoverHead');if(head)head.textContent='本机独立版 · 无需平台登录';
  document.getElementById('accountSubscriptionButton')?.remove();
  document.getElementById('workbenchVersionLabel').textContent='飞鱼工作台 1.0.1';
  document.getElementById('workbenchUpdateButton').onclick=()=>{document.getElementById('accountPopover')?.hidePopover();alert('飞鱼工作台 · 开源独立版');};
  document.getElementById('providerSettingsButton').addEventListener('click',()=>document.getElementById('accountPopover')?.hidePopover());
})();
