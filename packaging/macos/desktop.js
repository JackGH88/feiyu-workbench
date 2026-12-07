/* Packaged-only introduction; ordinary workbench remains unchanged. */
(async () => {
  const response = await fetch('/api/health');
  const info = await response.json();
  document.title = '飞鱼工作台';
  if (info.chromeAvailable !== false || sessionStorage.getItem('feiyu.chrome.notice')) return;
  const dialog = document.createElement('dialog');
  dialog.setAttribute('aria-label', '此功能需要 Chrome');
  dialog.style.cssText = 'border:1px solid #ddd;border-radius:14px;padding:32px;max-width:420px;color:#252a33;text-align:center;font:15px -apple-system,sans-serif';
  dialog.innerHTML = '<img src="/static/images/feiyu-logo.png" width="64" height="64" alt=""><h2>此功能需要 Chrome</h2><p>发布填充和复盘采集需要 Chrome。<br>其他功能可以继续使用。</p><p><a href="https://www.google.com/chrome/" target="_blank" rel="noopener">前往下载 Chrome</a></p><form method="dialog"><button style="border:0;border-radius:8px;padding:10px 18px;background:#252a33;color:white">继续使用工作台</button></form>';
  document.body.append(dialog);
  if (typeof dialog.showModal === 'function') dialog.showModal(); else dialog.setAttribute('open','');
  dialog.addEventListener('close', () => { sessionStorage.setItem('feiyu.chrome.notice','1'); dialog.remove(); });
})().catch(() => {});
