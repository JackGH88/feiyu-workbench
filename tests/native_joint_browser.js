// Pass nativeTestSpace, nativeApiURL, nativeWorkbenchURL to ego-browser nodejs.
// Only use the isolated servers from tests/native_joint_support.py.
const task = await taskSpace(globalThis.nativeTestSpace);
const page = task.page('p1');
const api = globalThis.nativeApiURL;
const wb = globalThis.nativeWorkbenchURL;
if (![api,wb].every(url => /^http:\/\/127\.0\.0\.1:\d+$/.test(url))) throw Error('Local isolated servers required');
const control = async (path, body) => {
  const response = await fetch(api + '/__joint__/' + path, {method:'POST',headers:{'content-type':'application/json'},body:body?JSON.stringify(body):undefined});
  if (!response.ok) throw Error('Test control failed');
  return response.json();
};
const until = async (predicate) => {
  for(let i=0;i<100;i++) {
    if(await page.evaluate(predicate)) return;
    await new Promise(resolve => setTimeout(resolve,100));
  }
  throw Error('Real UI state did not converge');
};
await page.goto(wb + '/__joint__/ui');
await until(() => !!document.querySelector('[data-sub-buy="basic"]'));
await page.click('[data-sub-buy="basic"]');
await page.click('#subPayAgree');
await page.click('#subPaySubmit');
await until(() => !!document.querySelector('.native-payment-qr')?.naturalWidth);
const ident = await page.evaluate(() => {
  const saved = Object.keys(localStorage).filter(k=>k.startsWith('nativePurchase.v1.')).map(k=>JSON.parse(localStorage.getItem(k)));
  if(saved.length!==1)throw Error('Unexpected saved orders');
  return saved[0].orderId;
});
for(const width of [390,1280]) {
  await page.cdp('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:false});
  console.log(await page.evaluate(()=>{
    const dialog=document.querySelector('#subscriptionModal'),r=dialog.getBoundingClientRect();
    if(r.left<0 || r.right>innerWidth || dialog.scrollWidth>dialog.clientWidth+1)throw Error('Payment dialog overflow');
    return {viewport:innerWidth,dialogWidth:r.width,qrLoaded:!!document.querySelector('.native-payment-qr')?.naturalWidth};
  }));
}
await page.click('button[aria-label="关闭弹窗"]');
let state=await (await fetch(api+'/__joint__/state/'+ident)).json();
if(state.status!=='created')throw Error('Closing dialog closed the order');
await page.click('[data-sub-buy="basic"]');
await until(()=>!!document.querySelector('.native-payment-qr')?.naturalWidth);
await page.goto(wb+'/__joint__/ui');
await until(()=>!!document.querySelector('.native-payment-qr')?.naturalWidth);
await control('flags',{fail_grant:true});
const receipt=await control('pay/'+ident);
if(receipt.callbackStatus!==204)throw Error('Callback not acknowledged');
await page.click('[data-sub-action="payment-retry"]');
await until(()=>document.querySelector('#subscriptionModal').innerText.includes('已付款，正在开通'));
if(await page.evaluate(()=>!!document.querySelector('.native-payment-qr')))throw Error('paid must hide QR');
await control('flags',{fail_grant:false});
await page.click('[data-sub-action="payment-retry"]');
await until(()=>document.querySelector('#subscriptionModal').innerText.includes('已生效'));
await control('pay/'+ident);
state=await (await fetch(api+'/__joint__/state/'+ident)).json();
if(state.status!=='granted'||state.cycles!==1||state.grants!==1)throw Error('Duplicate grant or incomplete state');
console.log({order:ident,...state,checks:['real QR','desktop/mobile geometry','close dialog preserves order','reopen','reload recovery','paid hides QR','grant refresh','duplicate callback idempotent']});
