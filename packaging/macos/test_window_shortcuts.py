"""Native event dispatch regression; no backend, real quit, or user preference changes."""
from pathlib import Path
import subprocess
import tempfile
source=Path(__file__).with_name('main.swift').read_text().split('// Runs without AppKit')[0]
test=r'''
final class QuitProbe: WorkbenchApplication {
    var quitRequests=0
    override func terminate(_ sender:Any?) {quitRequests += 1}
}
final class WindowProbe: WorkbenchWindow {
    var zoomRequests=0
    var minimizeRequests=0
    override func performZoom(_ sender:Any?) {zoomRequests += 1}
    override func performMiniaturize(_ sender:Any?) {minimizeRequests += 1}
}
let app=QuitProbe.shared as! QuitProbe
app.setActivationPolicy(.accessory)
let window=WindowProbe(contentRect:NSRect(x:100,y:100,width:1000,height:650),styleMask:[.titled,.closable,.miniaturizable,.resizable,.fullSizeContentView],backing:.buffered,defer:false)
window.isReleasedWhenClosed=false
let web=WKWebView(frame:window.contentView!.bounds)
window.contentView!.addSubview(web)
window.makeKeyAndOrderFront(nil)
window.makeFirstResponder(web)
let event=NSEvent.keyEvent(with:.keyDown,location:.zero,modifierFlags:.command,timestamp:0,windowNumber:window.windowNumber,context:nil,characters:"q",charactersIgnoringModifiers:"q",isARepeat:false,keyCode:12)!
app.sendEvent(event)
assert(app.quitRequests==1,"CmdQ must reach application even when web view is first responder")
window.orderOut(nil)
app.sendEvent(event)
assert(app.quitRequests==2,"CmdQ must work with the main window closed")
let old=UserDefaults.standard.volatileDomain(forName:UserDefaults.argumentDomain)
defer {UserDefaults.standard.setVolatileDomain(old,forName:UserDefaults.argumentDomain)}
for (preference,zoom,minimize) in [("Maximize",1,0),("Minimize",1,1),("None",1,1)] {
    UserDefaults.standard.setVolatileDomain(["AppleActionOnDoubleClick":preference],forName:UserDefaults.argumentDomain)
    let point=NSPoint(x:300,y:window.contentView!.bounds.height-12)
    let doubleClick=NSEvent.mouseEvent(with:.leftMouseDown,location:point,modifierFlags:[],timestamp:0,windowNumber:window.windowNumber,context:nil,eventNumber:1,clickCount:2,pressure:1)!
    window.sendEvent(doubleClick)
    assert(window.zoomRequests==zoom && window.minimizeRequests==minimize,"double-click action must follow system preference")
}
UserDefaults.standard.setVolatileDomain(["AppleActionOnDoubleClick":"Maximize"],forName:UserDefaults.argumentDomain)
let realWindow=WorkbenchWindow(contentRect:NSRect(x:100,y:100,width:900,height:620),styleMask:[.titled,.closable,.miniaturizable,.resizable,.fullSizeContentView],backing:.buffered,defer:false)
realWindow.isReleasedWhenClosed=false
realWindow.makeKeyAndOrderFront(nil)
let original=realWindow.frame
func doubleClickRealWindow() {
    let e=NSEvent.mouseEvent(with:.leftMouseDown,location:NSPoint(x:300,y:realWindow.contentView!.bounds.height-12),modifierFlags:[],timestamp:0,windowNumber:realWindow.windowNumber,context:nil,eventNumber:2,clickCount:2,pressure:1)!
    realWindow.sendEvent(e)
    RunLoop.current.run(until:Date().addingTimeInterval(0.25))
}
doubleClickRealWindow()
assert(realWindow.frame != original,"double-click must really change window size")
doubleClickRealWindow()
assert(realWindow.frame == original,"second double-click must restore previous size")
realWindow.orderOut(nil)
print("PASS: CmdQ with web focus/closed window; double-click preferences; real zoom and restore geometry")
'''
with tempfile.TemporaryDirectory(prefix='feiyu-shortcuts-') as tmp:
    path=Path(tmp)/'test.swift';path.write_text(source+test)
    binary=Path(tmp)/'test'
    subprocess.run(['xcrun','swiftc',str(path),'-o',str(binary)],check=True)
    subprocess.run([str(binary)],check=True,timeout=20)
