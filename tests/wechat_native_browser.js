// Run against the isolated static fixture, never the live workbench page.
// Prepend globalThis.nativeTestSpace=<existing Ego space ID> before running with ego-browser nodejs.
const task=await taskSpace(globalThis.nativeTestSpace);const page=task.page('p1');
await page.goto('http://127.0.0.1:8765/tests/fixtures/wechat-native.html?run=' + Date.now());
await page.evaluate(async()=>{
  for(let i=0;i<60;i++)await Promise.resolve();
  document.querySelector('[data-sub-buy="basic"]').click();
  document.querySelector('#subPayAgree').click();
  const b=document.querySelector('#subPaySubmit'); b.click(); b.click();
  for(let i=0;i<60;i++)await Promise.resolve();
});
console.log(await page.evaluate(async()=>{
 const assert=(x,m)=>{if(!x)throw Error(m);};const click=s=>document.querySelector(s).click();const settle=async()=>{for(let i=0;i<60;i++)await Promise.resolve();};
 const count=s=>calls.filter(c=>c.url.endsWith(s)).length; const results=[];
 assert(purchaseCount===1,'duplicate order');results.push('重复点击只创建一次');
 await tick(5000);assert(count('/query')===1,'5s query');
 click('button[aria-label="关闭弹窗"]');const n=count('/query');await tick(15000);assert(count('/query')===n && count('/close')===0,'close must only stop');results.push('关闭弹窗停止轮询，不关单');
 click('[data-sub-buy="pro"]');await settle();assert(purchaseCount===1 && count('/query')===n+1,'reopen same');results.push('换套餐入口重开仍查原订单');
 failure='offline';await tick(5000);const failed=count('/query');await tick(5000);assert(count('/query')===failed,'backoff');await tick(5000);assert(count('/query')===failed+1,'retry original');failure='';results.push('断网退避继续原单');
 paymentStatus='paid';click('[data-sub-action="payment-retry"]');await settle();assert(document.querySelector('#subscriptionModal').innerText.includes('正在开通')&&!document.querySelector('.native-payment-qr'),'paid UI');assert(!document.querySelector('[data-sub-action="payment-cancel"]'),'paid cancel');results.push('paid 隐藏二维码、禁止重复付款');
 paymentStatus='granted';await tick(5000);await settle();assert(document.querySelector('#subscriptionModal').innerText.includes('已生效'),'grant success');assert(!localStorage.getItem('nativePurchase.v1.'+owner),'clear complete');assert(calls.some(c=>c.url.includes('/orders?')),'refresh orders');results.push('granted 刷新权益和订单后显示完成');
 return results;
}));
await page.reload();
console.log(await page.evaluate(async()=>{
 const assert=(x,m)=>{if(!x)throw Error(m);};const click=s=>document.querySelector(s).click();const settle=async()=>{for(let i=0;i<80;i++)await Promise.resolve();};
 await settle();click('[data-sub-buy="basic"]');click('#subPayAgree');failure='timeout';
 const button=document.querySelector('#subPaySubmit');button.click();button.click();
 await settle();assert(purchaseCount===1,'single in flight');const key=calls.find(c=>c.url.endsWith('/purchase')).headers['Idempotency-Key'];
 await tick(20000);assert(document.querySelector('#subscriptionModal').innerText.includes('暂未确认'),'timeout text');
 failure='';click('[data-sub-action="payment-retry"]');await settle();
 const posts=calls.filter(c=>c.url.endsWith('/purchase'));assert(posts.length===2&&posts.every(c=>c.headers['Idempotency-Key']===key),'retry same key');
 failure='offline';click('[data-sub-action="payment-cancel"]');await settle();assert(localStorage.getItem('nativePurchase.v1.'+owner),'unknown close retained');assert(!document.querySelector('.native-payment-qr'),'unknown cancel hides qr');
 return ['超时保留幂等键，重试不换单','重复点击不并发下单','关单未知保留订单并隐藏二维码'];
}));
await page.reload();
console.log(await page.evaluate(async()=>{
 const settle=async()=>{for(let i=0;i<80;i++)await Promise.resolve();};await settle();
 if(purchaseCount!==0||!calls.some(c=>c.url.endsWith('/query')))throw Error('reload did not query');
 if(document.querySelector('.native-payment-qr'))throw Error('closing lost');
 closeStatus='paid';document.querySelector('[data-sub-action="payment-cancel"]').click();await settle();
 if(!document.querySelector('#subscriptionModal').innerText.includes('正在开通'))throw Error('close/pay race');
 owner+='-b';window.dispatchEvent(new CustomEvent('workspace-module-change',{detail:{module:'account'}}));await settle();
 if(document.querySelector('#subscriptionModal').open)throw Error('old account modal');
 const n=calls.length;await tick(60000);if(calls.slice(n).some(c=>c.url.endsWith('/query')))throw Error('old poll');
 return ['刷新页面恢复原订单查询','取消与付款竞争以 paid 为准','切换账户停止旧查询并隐藏旧订单'];
}));
console.log(await page.evaluate(async()=>{
 const assert=(x,m)=>{if(!x)throw Error(m);};const click=s=>document.querySelector(s).click();const settle=async()=>{for(let i=0;i<80;i++)await Promise.resolve();};
 paymentStatus='created';expiry=new Date(Date.now()+1000).toISOString();click('[data-sub-buy="basic"]');click('#subPayAgree');click('#subPaySubmit');await settle();await tick(1000);
 assert(!document.querySelector('.native-payment-qr')&&document.querySelector('#subscriptionModal').innerText.includes('已过期'),'expiry');
 paymentStatus='closed';await tick(5000);await settle();assert(document.querySelector('#subscriptionModal').innerText.includes('订单已关闭'),'closed');
 const old=calls.filter(c=>c.url.endsWith('/purchase')).at(-1).headers['Idempotency-Key'];click('button[aria-label="关闭弹窗"]');expiry='';paymentStatus='failed';click('[data-sub-buy="basic"]');click('#subPayAgree');click('#subPaySubmit');await settle();
 assert(document.querySelector('#subscriptionModal').innerText.includes('支付失败'),'failed');assert(calls.filter(c=>c.url.endsWith('/purchase')).at(-1).headers['Idempotency-Key']!==old,'new key after closed');
 click('button[aria-label="关闭弹窗"]');paymentStatus='created';failure='timeout';click('[data-sub-buy="basic"]');click('#subPayAgree');click('#subPaySubmit');await settle();owner+='-c';window.dispatchEvent(new CustomEvent('workspace-module-change',{detail:{module:'account'}}));await settle();await tick(20000);
 assert(!document.querySelector('#subscriptionModal').open,'stale response');failure='';
 click('[data-sub-buy="basic"]');click('#subPayAgree');click('#subPaySubmit');await settle();
 assert(!calls.some(c=>c.url.includes('mock-pay')),'no mock payments');
 return ['到期隐藏二维码继续确认原单','closed 和 failed 独立展示','确认终态后新购买使用新键','账户切换丢弃旧请求超时结果','无 mock-pay 请求'];
}));
for (const width of [390,1280]) {
 await page.cdp('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:false});
 console.log(await page.evaluate(()=>{
   const modal=document.querySelector('#subscriptionModal'), r=modal.getBoundingClientRect();
   if(r.left<0 || r.right>innerWidth || modal.scrollWidth>modal.clientWidth+1) throw Error('modal overflow');
   if(!document.querySelector('.native-payment-qr').naturalWidth)throw Error('QR did not load');
   return {viewport:innerWidth,dialogWidth:r.width,qrLoaded:true};
 }));
}
console.log(await page.evaluate(async()=>{
 const settle=async()=>{for(let i=0;i<80;i++)await Promise.resolve();};
 document.querySelector('button[aria-label="关闭弹窗"]').click();
 document.querySelector('[data-sub-tab="orders"]').click();await settle();
 document.querySelector('[data-sub-order="SUB-OFFLINE"]').click();await settle();
 if(!document.querySelector('.native-payment-qr'))throw Error('order list resume');
 failure='timeout';document.querySelector('[data-sub-action="payment-retry"]').click();await settle();
 const queries=calls.filter(c=>c.url.endsWith('/query')).length;
 document.querySelector('[data-sub-action="payment-retry"]').click();
 if(calls.filter(c=>c.url.endsWith('/query')).length!==queries)throw Error('overlapping poll');
 document.querySelector('[data-sub-action="payment-cancel"]').click();
 const closes=calls.filter(c=>c.url.endsWith('/close')).length;
 failure='';closeStatus='granted';await tick(20000);await settle();
 if(calls.filter(c=>c.url.endsWith('/close')).length!==closes+1)throw Error('queued cancel lost');
 if(!document.querySelector('#subscriptionModal').innerText.includes('已生效'))throw Error('grant during cancel');
 return ['订单列表可以恢复扫码','查询未完成时不并发查询','查询期间取消会等待查询结束再关单','关单返回 granted 显示购买完成'];
}));
console.log(await page.evaluate(async()=>{
 const settle=async()=>{for(let i=0;i<80;i++)await Promise.resolve();};
 document.querySelector('button[aria-label="关闭弹窗"]').click();
 document.querySelector('[data-sub-tab="plans"]').click();await settle();
 paymentStatus='created';document.querySelector('[data-sub-buy="basic"]').click();
 document.querySelector('#subPayAgree').click();document.querySelector('#subPaySubmit').click();await settle();
 failure='unauthorized_hold';document.querySelector('[data-sub-action="payment-retry"]').click();await settle();
 owner+='-d';window.dispatchEvent(new CustomEvent('workspace-module-change',{detail:{module:'account'}}));await settle();
 reply401();await settle();
 if(document.querySelector('#subscriptionModal').open)throw Error('late 401 opened login for new account');
 return ['旧账户迟到的 401 不打断新账户'];
}));
