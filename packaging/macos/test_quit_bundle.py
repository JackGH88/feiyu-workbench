"""CmdQ traverses real AppKit dispatch and shuts down its isolated backend."""
from pathlib import Path
import json
import os
import plistlib
import signal
import socket
import subprocess
import sys
import tempfile

with tempfile.TemporaryDirectory(prefix='飞鱼 quit ') as tmp:
    root=Path(tmp);bundle=root/'快捷键测试.app';contents=bundle/'Contents';resources=contents/'Resources'
    (contents/'MacOS').mkdir(parents=True);(resources/'python/bin').mkdir(parents=True)
    (resources/'python/bin/python3.12').symlink_to(sys.executable)
    work=resources/'workbench';work.mkdir()
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    (work/'server.py').write_text('''import os,json,http.server
class Handler(http.server.BaseHTTPRequestHandler):
 def do_GET(self):
  self.send_response(200);self.end_headers();self.wfile.write(json.dumps({'desktopInstance':os.environ['FEIYU_INSTANCE']}).encode())
http.server.HTTPServer(('127.0.0.1',PORT),Handler).serve_forever()
'''.replace('PORT',str(port)))
    source=Path(__file__).with_name('main.swift').read_text().replace('18427',str(port))
    source=source.replace('let logs = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/FeiyuWorkbench")','let logs = Bundle.main.resourceURL!.appendingPathComponent("test-logs")')
    hook=r'''
        try! JSONSerialization.data(withJSONObject:["server":server!.processIdentifier]).write(to:resources.appendingPathComponent("pid.json"))
        Timer.scheduledTimer(withTimeInterval:1.5,repeats:false) { _ in
            assert(NSApp is WorkbenchApplication)
            assert(self.ready)
            self.window.makeFirstResponder(self.web)
            let event=NSEvent.keyEvent(with:.keyDown,location:.zero,modifierFlags:.command,timestamp:0,windowNumber:self.window.windowNumber,context:nil,characters:"q",charactersIgnoringModifiers:"q",isARepeat:false,keyCode:12)!
            NSApp.sendEvent(event)
        }
'''
    source=source.replace('        start()\n    }','        start()\n'+hook+'    }',1)
    path=root/'main.swift';path.write_text(source)
    binary=contents/'MacOS/TestQuit'
    subprocess.run(['xcrun','swiftc',str(path),'-o',str(binary)],check=True)
    (contents/'Info.plist').write_bytes(plistlib.dumps({'CFBundleExecutable':'TestQuit','CFBundleIdentifier':'cc.qqtoken.feiyu.quit-test.'+str(os.getpid()),'CFBundlePackageType':'APPL','CFBundleName':'Quit Test'}))
    child=subprocess.Popen([str(binary)])
    try:
        assert child.wait(timeout=24)==0
        pid=json.loads((resources/'pid.json').read_text())['server']
        try:os.kill(pid,0)
        except ProcessLookupError:pass
        else:raise AssertionError('backend survived CmdQ')
        with socket.socket() as sock:
            assert sock.connect_ex(('127.0.0.1',port))!=0
        print('PASS: real CmdQ AppKit dispatch exits app and owned backend, releases test listener')
    finally:
        if child.poll() is None:child.terminate();child.wait(timeout=5)
        if (resources/'pid.json').exists():
            pid=json.loads((resources/'pid.json').read_text())['server']
            try:os.kill(pid,signal.SIGTERM)
            except ProcessLookupError:pass
