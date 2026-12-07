"""Exercise the real relaunch helper in an isolated .app on a free test port."""
from pathlib import Path
import json
import os
import plistlib
import signal
import socket
import subprocess
import sys
import tempfile
import time

with tempfile.TemporaryDirectory(prefix='飞鱼 restart ') as tmp:
    root=Path(tmp); bundle=root/'测试 重启.app'; contents=bundle/'Contents'; resources=contents/'Resources'
    (contents/'MacOS').mkdir(parents=True)
    (resources/'python/bin').mkdir(parents=True)
    (resources/'python/bin/python3.12').symlink_to(sys.executable)
    work=resources/'workbench';work.mkdir()
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    (work/'server.py').write_text('''import os,json,http.server
class Handler(http.server.BaseHTTPRequestHandler):
 def do_GET(self):
  self.send_response(200); self.end_headers(); self.wfile.write(json.dumps({'desktopInstance':os.environ['FEIYU_INSTANCE']}).encode())
http.server.HTTPServer(('127.0.0.1',PORT),Handler).serve_forever()
'''.replace('PORT',str(port)))
    source=Path(__file__).with_name('main.swift').read_text().replace('18427',str(port))
    source=source.replace('let logs = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/FeiyuWorkbench")', 'let logs = Bundle.main.resourceURL!.appendingPathComponent("test-logs")')
    hook=r'''
        let marker = resources.appendingPathComponent("runs.json")
        var runs = ((try? Data(contentsOf:marker)).flatMap {try? JSONSerialization.jsonObject(with:$0)} as? [[String:Int32]]) ?? []
        for previous in runs {assert(kill(previous["app"]!,0) != 0); assert(kill(previous["server"]!,0) != 0)}
        runs.append(["app":getpid(),"server":server!.processIdentifier])
        try! JSONSerialization.data(withJSONObject:runs).write(to:marker)
        if runs.count == 1 {
            // Retry while the service is running but has not been marked ready.
            retryStart(); retryStart()
        } else {
            Timer.scheduledTimer(withTimeInterval:1,repeats:false) {_ in NSApp.terminate(nil)}
        }
'''
    mode = sys.argv[1] if len(sys.argv) > 1 else 'starting'
    if mode == 'dead':
        hook = hook.replace('retryStart(); retryStart()', 'server!.terminate(); server!.waitUntilExit(); retryStart(); retryStart()')
    elif mode == 'page':
        hook = hook.replace('retryStart(); retryStart()', 'Timer.scheduledTimer(withTimeInterval:1,repeats:false) {_ in assert(self.ready); self.showStatus("页面未能加载",failure:true); self.retryStart(); self.retryStart()}')
    source=source.replace('        start()\n    }' ,'        start()\n'+hook+'    }',1)
    path=root/'main.swift';path.write_text(source)
    binary=contents/'MacOS/TestRestart'
    subprocess.run(['xcrun','swiftc',str(path),'-o',str(binary)],check=True)
    (contents/'Info.plist').write_bytes(plistlib.dumps({'CFBundleExecutable':'TestRestart','CFBundleIdentifier':'cc.qqtoken.feiyu.restart-test.'+str(os.getpid()),'CFBundlePackageType':'APPL','CFBundleName':'Restart Test'}))
    subprocess.run(['codesign','--force','--sign','-',str(bundle)],check=True)
    first=subprocess.Popen([str(binary)])
    try:
        first.wait(timeout=25)
        marker=resources/'runs.json'
        end=time.monotonic()+20
        while time.monotonic()<end:
            runs=json.loads(marker.read_text()) if marker.exists() else []
            if len(runs)==2:break
            time.sleep(.2)
        assert len(runs)==2, (resources/'test-logs/lifecycle.log').read_text()
        time.sleep(3)
        for run in runs:
            for pid in run.values():
                try:os.kill(pid,0)
                except ProcessLookupError:pass
                else:raise AssertionError(f'process still running: {pid}')
        assert len(json.loads(marker.read_text()))==2
        print('PASS: packaged app restarts once from path with spaces; old app/service exit before new app; new app exits cleanly')
    finally:
        if first.poll() is None:first.terminate();first.wait(timeout=10)
        if (resources/'runs.json').exists():
            for run in json.loads((resources/'runs.json').read_text()):
                for pid in run.values():
                    try:os.kill(pid,signal.SIGTERM)
                    except ProcessLookupError:pass
