"""Native window close/reopen regression, isolated from real data and port 18427."""
from pathlib import Path
import subprocess
import tempfile
source = Path(__file__).with_name('main.swift').read_text().split('// Runs without AppKit')[0]
test = r'''
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let owner = Desktop()
owner.configureWindow()
let originalWeb = owner.web
let originalLaunch = owner.launchID
let worker = Process(); worker.executableURL = URL(fileURLWithPath:"/bin/sleep"); worker.arguments = ["30"]
try worker.run(); owner.server = worker
defer { if worker.isRunning {worker.terminate(); worker.waitUntilExit()} }
func check(_ condition:Bool,_ message:String) {
    if !condition {fputs("FAIL: \(message)\n",stderr); if worker.isRunning {worker.terminate();worker.waitUntilExit()}; exit(1)}
}
check(!owner.applicationShouldTerminateAfterLastWindowClosed(app),"closing the last window must keep the application running")
check(owner.window.styleMask.contains(.fullSizeContentView),"content should extend beneath transparent titlebar")
check(owner.window.titlebarAppearsTransparent && owner.window.titleVisibility == .hidden,"separate titlebar must be hidden")
for kind: NSWindow.ButtonType in [.closeButton,.miniaturizeButton,.zoomButton] {
    check(owner.window.standardWindowButton(kind) != nil,"native traffic light missing")
}
let dragWindow = owner.window as! WorkbenchWindow
let top = owner.window.contentView!.bounds.height
check(dragWindow.isWindowDragPoint(NSPoint(x:400,y:top-12)),"top blank strip must drag")
check(!dragWindow.isWindowDragPoint(NSPoint(x:40,y:top-12)),"traffic lights must retain native clicks")
check(!dragWindow.isWindowDragPoint(NSPoint(x:400,y:top-40)),"page controls/text must not drag")
check(!dragWindow.isWindowDragPoint(NSPoint(x:400,y:top+1)),"outside content must not drag")
let sheet = NSWindow(contentRect:NSRect(x:0,y:0,width:300,height:150),styleMask:[.titled],backing:.buffered,defer:false)
owner.window.beginSheet(sheet,completionHandler:nil)
check(!dragWindow.isWindowDragPoint(NSPoint(x:400,y:top-12)),"file/alert sheets must keep their mouse handling")
owner.window.endSheet(sheet)
owner.window.makeKeyAndOrderFront(nil)
owner.window.performClose(nil)
check(!owner.window.isVisible,"red close should hide the window")
check(worker.isRunning,"closing the window stopped its worker")
for _ in 0..<3 {
    _ = owner.applicationShouldHandleReopen(app,hasVisibleWindows:false)
    check(owner.window.isVisible,"Dock reopen must restore the window")
    check(owner.web === originalWeb && owner.launchID == originalLaunch,"reopen must preserve web state and service identity")
    owner.window.close()
}
_ = owner.applicationShouldHandleReopen(app,hasVisibleWindows:false)
owner.window.miniaturize(nil)
RunLoop.current.run(until:Date().addingTimeInterval(0.3))
_ = owner.applicationShouldHandleReopen(app,hasVisibleWindows:false)
check(!owner.window.isMiniaturized,"Dock reopen must restore a minimized window")
check(worker.isRunning,"reopen must not stop the worker")
owner.window.orderOut(nil)
print("PASS: close keeps worker; repeated reopen preserves web/identity; minimized window restores")
'''
with tempfile.TemporaryDirectory(prefix='feiyu-window-test-') as tmp:
    path=Path(tmp)/'test.swift'; path.write_text(source+test)
    binary=Path(tmp)/'test'
    subprocess.run(['xcrun','swiftc',str(path),'-o',str(binary)],check=True)
    subprocess.run([str(binary)],check=True)
