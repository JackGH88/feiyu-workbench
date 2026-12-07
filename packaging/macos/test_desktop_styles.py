"""Actual WKWebView geometry/focus regression using shared production styles."""
from pathlib import Path
import json, subprocess, tempfile
ROOT = Path(__file__).resolve().parents[2]
SWIFT = r'''
import AppKit
import WebKit
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
final class Probe: NSObject, WKNavigationDelegate {
 let web = WKWebView(frame:NSRect(x:0,y:0,width:1200,height:800))
 func webView(_ webView:WKWebView,didFinish navigation:WKNavigation!) {
  webView.window?.makeFirstResponder(webView)
  if let window = webView.window, let key = NSEvent.keyEvent(with:.keyDown,location:.zero,modifierFlags:[],timestamp:0,windowNumber:window.windowNumber,context:nil,characters:"\t",charactersIgnoringModifiers:"\t",isARepeat:false,keyCode:48) { NSApp.sendEvent(key) }
  let js = """
  (()=>{const side=document.querySelector('.account-sidebar'),right=document.querySelector('#right'),btn=document.querySelector('.account-record');btn.focus();const result={sideTop:side.getBoundingClientRect().top,rightTop:right.getBoundingClientRect().top,logoTop:document.querySelector('.account-switcher-head').getBoundingClientRect().top,outline:getComputedStyle(btn).outlineWidth,font:getComputedStyle(document.body).fontFamily,synthesis:getComputedStyle(document.body).fontSynthesis,smoothing:getComputedStyle(document.body).webkitFontSmoothing}; document.querySelector('.tool-layout').classList.add('is-account-collapsed');result.collapsedLogoTop=document.querySelector('.account-switcher-head').getBoundingClientRect().top;document.dispatchEvent(new KeyboardEvent('keydown',{key:'Tab',bubbles:true}));result.tabCue=getComputedStyle(btn).textDecorationLine;document.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true}));document.dispatchEvent(new KeyboardEvent('keydown',{key:' ',bubbles:true}));result.spaceOutline=getComputedStyle(btn).outlineWidth;result.pointerCue=getComputedStyle(btn).textDecorationLine;document.documentElement.style.setProperty('--feiyu-window-inset','0px');result.fullscreenSideTop=side.getBoundingClientRect().top;return result})()
  """
  web.evaluateJavaScript(js) {value,error in
   if let value=value,let data=try? JSONSerialization.data(withJSONObject:value,options:.sortedKeys){print(String(data:data,encoding:.utf8)!);exit(0)}
   print(String(describing:error));exit(1)
  }
 }
}
let probe=Probe(); probe.web.navigationDelegate=probe
let window=NSWindow(contentRect:NSRect(x:0,y:0,width:1200,height:800),styleMask:[.titled],backing:.buffered,defer:false);window.contentView=probe.web;window.makeKeyAndOrderFront(nil);app.activate(ignoringOtherApps:true)
let file=URL(fileURLWithPath:CommandLine.arguments[1]);probe.web.loadFileURL(file,allowingReadAccessTo:file.deletingLastPathComponent())
DispatchQueue.main.asyncAfter(deadline:.now()+20){exit(2)}
app.run()
'''
with tempfile.TemporaryDirectory(prefix="feiyu styles ") as tmp:
    root = Path(tmp)
    source = root / "probe.swift"
    source.write_text(SWIFT)
    binary = root / "probe"
    subprocess.run(["xcrun", "swiftc", str(source), "-o", str(binary)], check=True)
    css = "\n".join((ROOT / p).read_text() for p in ["ui-design-standard/apple-minimal.css", "static/styles.css", "packaging/macos/desktop.css"])
    page = root / "page.html"
    js = (ROOT / 'static/focus-policy.js').read_text().split('/* Packaged-only introduction')[0]
    page.write_text('<script>' + js + '</script><style>' + css + '</style><body><main class="tool-shell"><div class="tool-layout"><aside class="account-sidebar"><div class="account-switcher-head">飞鱼工作台</div><nav>导航</nav></aside><section id="right">工作概况</section></div></main><div class="account-switcher-popover"><button class="account-record">测试应用</button></div></body>')
    result = subprocess.run([str(binary), str(page)], check=True, capture_output=True, text=True, timeout=30)
    info = json.loads(result.stdout)
    assert info["font"].startswith('"PingFang SC"'), info
    assert info["synthesis"] == "none", info
    assert info["smoothing"] == "antialiased", info
    assert info["sideTop"] == info["rightTop"], info
    assert min(info["logoTop"], info["collapsedLogoTop"]) >= 28, info
    assert info["outline"] == info["spaceOutline"] == "0px", info
    assert info["tabCue"] == "underline" and info["pointerCue"] == "none", info
    assert info["fullscreenSideTop"] == info["rightTop"], info
    browser_page = root / "browser-page.html"
    browser_page.write_text(page.read_text().replace((ROOT / "packaging/macos/desktop.css").read_text(), ""))
    browser_result = subprocess.run([str(binary), str(browser_page)], check=True, capture_output=True, text=True, timeout=30)
    browser_info = json.loads(browser_result.stdout)
    for key in ["font", "synthesis", "smoothing"]:
        assert info[key] == browser_info[key], (key, info, browser_info)
    print("PASS: WKWebView sidebar aligned; logo outside native drag strip; focused account control has no outer ring", info)
