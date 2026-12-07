"""Native WKWebView pointer regression, isolated markup and no API mutations."""
from pathlib import Path
import subprocess,tempfile,json,re
root=Path(__file__).resolve().parents[1];source=(root/'static/app.js').read_text();index=(root/'static/index.html').read_text()
markup=index.split('<div id="scriptActionsControl"',1)[1].split('<div class="workspace-stage-toolbar">',1)[0]
markup='<div id="scriptActionsControl"'+markup
ids=set(re.findall(r'id="(\w+)"',markup));ids.update(['scriptStatusFilterControl','scriptStatusFilterButton','scriptStatusFilterMenu'])
js='\n'.join('const '+i+'=document.getElementById('+json.dumps(i)+')||document.createElement("div");' for i in ids)+'\nlet deleteScriptArmedFor=null;\n'
js+='function setScriptStatusMenuOpen('+source.split('function setScriptStatusMenuOpen(',1)[1].split('function wireScriptStatusMenuDismissal',1)[0]
js+='scriptActionsButton.addEventListener("click",'+source.split('scriptActionsButton.addEventListener("click",',1)[1].split('newScriptButton.addEventListener',1)[0]
for name,end in [('scriptWorkflowStatusButton','scriptWorkflowStatusMenu'),('scriptMoveButton','scriptMoveMenu')]:
 js+=name+'.addEventListener("click",'+source.split(name+'.addEventListener("click",',1)[1].split(end+'.addEventListener',1)[0]
js+='scriptWorkflowStatusMenu.querySelector("button").id="testStatusOption";scriptWorkflowStatusMenu.addEventListener("click",()=>window.statusSelected=true);scriptMoveMenu.addEventListener("click",()=>window.moveSelected=true);scriptActionsButton.disabled=false;scriptActionsButton.click();scriptMoveMenu.innerHTML="<button id=testMoveOption>测试工作台</button>";'
css='\n'.join((root/p).read_text() for p in ['ui-design-standard/apple-minimal.css','static/styles.css','packaging/macos/desktop.css'])
html='<meta charset="utf-8"><style>'+css+'body{padding:100px}#scriptActionsControl{width:300px}</style>'+markup+'<script>'+js+'</script>'
sw=r'''import AppKit
import WebKit
let app=NSApplication.shared;app.setActivationPolicy(.accessory)
let web=WKWebView(frame:NSRect(x:0,y:0,width:1000,height:800))
let window=NSWindow(contentRect:web.frame,styleMask:[.titled],backing:.buffered,defer:false);window.contentView=web;window.makeKeyAndOrderFront(nil);app.activate(ignoringOtherApps:true)
func click(_ id:String,_ completion:@escaping()->Void){
web.evaluateJavaScript("(()=>{const r=document.getElementById('\(id)').getBoundingClientRect();return [r.x+r.width/2,r.y+r.height/2]})()") {v,e in
 guard let a=v as? [Double] else {print(String(describing:e));exit(1)}
 let point=NSPoint(x:a[0],y:web.bounds.height-a[1])
 let down=NSEvent.mouseEvent(with:.leftMouseDown,location:point,modifierFlags:[],timestamp:0,windowNumber:window.windowNumber,context:nil,eventNumber:1,clickCount:1,pressure:1)!
 window.sendEvent(down)
 DispatchQueue.main.asyncAfter(deadline:.now()+0.1){let up=NSEvent.mouseEvent(with:.leftMouseUp,location:point,modifierFlags:[],timestamp:0,windowNumber:window.windowNumber,context:nil,eventNumber:2,clickCount:1,pressure:0)!;window.sendEvent(up);DispatchQueue.main.asyncAfter(deadline:.now()+0.1,execute:completion)}
}}
class Probe:NSObject,WKNavigationDelegate {func webView(_ w:WKWebView,didFinish n:WKNavigation!){
 click("scriptWorkflowStatusButton") {w.evaluateJavaScript("!scriptActionsPanel.hidden && !scriptWorkflowStatusMenu.hidden"){v,e in
 guard v as? Bool == true else {print("FAIL: native click closes status menu");exit(1)}
 click("testStatusOption") { click("scriptMoveButton") {w.evaluateJavaScript("!scriptActionsPanel.hidden && !scriptMoveMenu.hidden && scriptWorkflowStatusMenu.hidden"){v,e in
 guard v as? Bool == true else {print("FAIL: native click closes move menu");exit(1)}
 click("testMoveOption") {w.evaluateJavaScript("Boolean(window.statusSelected && window.moveSelected)"){v,e in
 guard v as? Bool == true else {print("FAIL: option click lost");exit(1)}
 w.evaluateJavaScript("const outside=document.createElement('input');document.body.append(outside);outside.focus()") {_,_ in
 DispatchQueue.main.asyncAfter(deadline:.now()+0.1) {w.evaluateJavaScript("scriptActionsPanel.hidden"){v,e in
 guard v as? Bool == true else {print("FAIL: focus dismissal");exit(1)}
 print("PASS: WKWebView native submenu and option clicks; focus outside dismisses menu");exit(0)
 }}
 }
 }}
 }}}
 }}
}}
let probe=Probe();web.navigationDelegate=probe
let url=URL(fileURLWithPath:CommandLine.arguments[1]);web.loadFileURL(url,allowingReadAccessTo:url.deletingLastPathComponent());DispatchQueue.main.asyncAfter(deadline:.now()+15){exit(2)};app.run()
'''
with tempfile.TemporaryDirectory() as tmp:
 p=Path(tmp);(p/'main.swift').write_text(sw);(p/'page.html').write_text(html)
 subprocess.run(['xcrun','swiftc',str(p/'main.swift'),'-o',str(p/'probe')],check=True)
 subprocess.run([str(p/'probe'),str(p/'page.html')],check=True,timeout=20)
