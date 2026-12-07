"""WKWebView import dialog regression with mocked APIs; never installs a plugin."""
from pathlib import Path
import subprocess,tempfile,json
root=Path(__file__).resolve().parents[2]
host=(root/'static/plugin-host.js').read_text()
function=host[host.index('  let importDialog = null;'):host.index('  // ------------------------------------------------------------- 刷新与启动')]
css='\n'.join((root/p).read_text() for p in ['ui-design-standard/apple-minimal.css','static/styles.css','static/plugin-management.css','packaging/macos/desktop.css'])
js='''let accountEpoch=0;const currentAccountId=()=>"test";const API_BASE="/test";
const el=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text)e.textContent=text;return e};
const toast=()=>{};const refreshAll=async()=>{};const createApi=()=>({confirmPackage:async()=>({restartRequired:false})});
const workspaceFetch=async()=>({ok:true,json:async()=>({manifest:{name:"测试插件",version:"1.0.0"},token:"test"})});
'''+function+'''
openPackageImport();
(async()=>{const check=(ok,msg)=>{if(!ok)throw Error(msg)};const modal=document.querySelector('dialog');const file=modal.querySelector('input[type=file]');const button=modal.querySelector('.pm-package-choose');
check(getComputedStyle(file).display==='none','native input hidden');check(button.textContent==='选择文件','Chinese button');
check(modal.querySelector('.pm-package-filename').textContent==='未选择文件','Chinese empty state');
let clicks=0;file.click=()=>clicks++;button.click();check(clicks===1,'native picker activation');
const data=new DataTransfer();data.items.add(new File(['zip'],'中文 插件.zip',{type:'application/zip'}));file.files=data.files;file.dispatchEvent(new Event('change'));
check(button.disabled,'busy disables picker');await new Promise(r=>setTimeout(r,20));check(!button.disabled,'picker restored');
check(modal.querySelector('.pm-package-filename').textContent==='中文 插件.zip','filename');
const confirm=modal.querySelector('.is-primary');check(confirm.disabled,'trust required');const trust=modal.querySelector('input[type=checkbox]');trust.checked=true;trust.dispatchEvent(new Event('change'));check(!confirm.disabled,'trust enables confirm');
confirm.click();await new Promise(r=>setTimeout(r,20));check(!modal.querySelector('.pm-package-picker'),'picker removed on success');
modal.close();openPackageImport();window.testResult={ok:true};
})().catch(e=>window.testResult={ok:false,error:e.message});
'''
html='<meta charset="utf-8"><style>'+css+'</style><body><script>'+js+'</script></body>'
swift='''import AppKit
import WebKit
let app=NSApplication.shared;app.setActivationPolicy(.accessory)
let web=WKWebView(frame:NSRect(x:0,y:0,width:900,height:600))
let window=NSWindow(contentRect:web.frame,styleMask:[.titled],backing:.buffered,defer:false);window.contentView=web;window.makeKeyAndOrderFront(nil)
let url=URL(fileURLWithPath:CommandLine.arguments[1]);web.loadFileURL(url,allowingReadAccessTo:url.deletingLastPathComponent())
Timer.scheduledTimer(withTimeInterval:0.1,repeats:true){ timer in web.evaluateJavaScript("window.testResult || null"){v,e in if let result=v as? [String:Any] {print(String(data:try! JSONSerialization.data(withJSONObject:result),encoding:.utf8)!);exit(result["ok"] as? Bool == true ? 0 : 1)}}}
DispatchQueue.main.asyncAfter(deadline:.now()+15){exit(2)};app.run()
'''
with tempfile.TemporaryDirectory() as tmp:
 p=Path(tmp);(p/'main.swift').write_text(swift);(p/'test.html').write_text(html)
 subprocess.run(['xcrun','swiftc',str(p/'main.swift'),'-o',str(p/'test')],check=True)
 subprocess.run([str(p/'test'),str(p/'test.html')],check=True,timeout=20)
print('PASS: WKWebView Chinese picker, native activation, filename, busy, trust and success cleanup')
