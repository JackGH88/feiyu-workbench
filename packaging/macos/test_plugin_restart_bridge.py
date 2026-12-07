"""Exercise the real WKWebView bridge and restart UI in an isolated installed .app.
Uses a test server/free port; never reads user workspaces or touches port 18427.
"""
from pathlib import Path
import json
import os
import plistlib
import signal
import shutil
import socket
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
SERVER = r'''
import os,json,http.server
from pathlib import Path
root=Path(__file__).parent
instance=os.environ['FEIYU_INSTANCE']
state=root/'job.json'
def status():
 job=json.loads(state.read_text()) if state.exists() else {}
 if job and job['instanceId']!=instance:
  job.update(phase='complete');state.write_text(json.dumps(job))
 return dict(job=job,instanceId=instance,desktopInstance=instance,operationToken='test-token',transport='desktop')
class Handler(http.server.BaseHTTPRequestHandler):
 def log_message(self,*args): pass
 def do_GET(self):
  self.send_response(200)
  if self.path=='/':
   self.send_header('Content-Type','text/html');self.end_headers();self.wfile.write((root/'index.html').read_bytes());return
  self.end_headers()
  if self.path=='/restart.js':self.wfile.write((root/'restart.js').read_bytes());return
  if self.path.startswith('/api/plugins'):
   complete=status()['job'].get('phase')=='complete'
   data={'plugins':[{'id':'test','pendingVersion':None if complete else '2','activeVersion':'2' if complete else '1'}]}
  else:data=status()
  self.wfile.write(json.dumps(data).encode())
 def do_POST(self):
  data=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
  if self.path=='/api/system/restart/start':
   assert data=={'force':True,'confirmed':True}
   data=dict(id='job',phase='starting',instanceId=instance,transport='desktop',forced=True)
   state.write_text(json.dumps(data))
  elif self.path=='/report':(root/'report.json').write_text(json.dumps(data))
  self.send_response(200);self.end_headers();self.wfile.write(json.dumps(data).encode())
http.server.HTTPServer(('127.0.0.1',PORT),Handler).serve_forever()
'''
HTML = '''<!doctype html><body><script>
window.WorkbenchScriptContext=()=>({accountId:'test'});window.confirm=()=>true;
window.prepareWorkbenchUpdate=async(options)=>{
 if(!options?.discardUnsaved) throw Object.assign(new Error('还有未保存的创作草稿'),{code:'UNSAVED_WORKBENCH_FORMS'});
};
</script><script src="/restart.js"></script><script>
(async()=>{
 const status=await (await fetch('/api/system/restart/status')).json();
 if(!status.job.id){
   const bridge=window.webkit.messageHandlers.workbenchRestart;
   for(const body of [
     {desktopInstance:'stale',jobId:'job',instanceId:status.instanceId,token:status.operationToken},
     {desktopInstance:status.desktopInstance,jobId:'job',instanceId:status.instanceId,token:'wrong'}
   ]){
     let rejected=false;try{await bridge.postMessage(body)}catch(e){rejected=true}
     if(!rejected) throw Error('invalid bridge request accepted');
   }
   localStorage.setItem('bridge-test','passed');
   await window.WorkbenchRestart.start();
   const discard=[...document.querySelectorAll('button')].find(button=>button.textContent==='仍然强制重启');
   if(!discard || discard.hidden) throw Error('missing unsaved draft force action');
   await discard.onclick();
 }
 const timer=setInterval(async()=>{
   if(status.job.phase==='complete'&&!localStorage.getItem('workbenchRestart.v1')){
     clearInterval(timer);
     await fetch('/report',{method:'POST',body:JSON.stringify({verified:document.body.textContent.includes('插件已生效'),security:localStorage.getItem('bridge-test')})});
   }
 },200);
})().catch(e=>fetch('/report',{method:'POST',body:JSON.stringify({error:String(e)})}));
</script>'''
with tempfile.TemporaryDirectory(prefix='feiyu plugin restart ') as tmp:
    root=Path(tmp);bundle=root/'测试 插件重启.app';contents=bundle/'Contents';resources=contents/'Resources'
    (contents/'MacOS').mkdir(parents=True)
    runtime=Path(sys.executable).resolve().parent.parent
    if (runtime/'lib/python3.12').is_dir():
        # LaunchServices relaunches outside the terminal's filesystem access
        # context. A link into an external-drive cache can stall in dyld before
        # Python starts. Match the shipped bundle with a private local runtime.
        shutil.copytree(runtime,resources/'python',symlinks=True,
                        ignore=shutil.ignore_patterns('site-packages','__pycache__'))
    else:
        (resources/'python/bin').mkdir(parents=True)
        (resources/'python/bin/python3.12').symlink_to(sys.executable)
    work=resources/'workbench';work.mkdir()
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    (work/'server.py').write_text(SERVER.replace('PORT',str(port)))
    (work/'index.html').write_text(HTML)
    (work/'restart.js').write_text((HERE.parents[1]/'static/restart.js').read_text())
    source=(HERE/'main.swift').read_text().replace('18427',str(port))
    source=source.replace('let logs = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/FeiyuWorkbench")','let logs = Bundle.main.resourceURL!.appendingPathComponent("test-logs")')
    hook=r'''
        let marker = resources.appendingPathComponent("runs.json")
        var runs = ((try? Data(contentsOf:marker)).flatMap {try? JSONSerialization.jsonObject(with:$0)} as? [[String:Int32]]) ?? []
        for previous in runs {assert(kill(previous["app"]!,0) != 0); assert(kill(previous["server"]!,0) != 0)}
        runs.append(["app":getpid(),"server":server!.processIdentifier])
        try! JSONSerialization.data(withJSONObject:runs).write(to:marker)
        Timer.scheduledTimer(withTimeInterval:0.5,repeats:true) {_ in
            if FileManager.default.fileExists(atPath:self.resources.appendingPathComponent("workbench/report.json").path) {NSApp.terminate(nil)}
        }
'''
    source=source.replace('        start()\n    }','        start()\n'+hook+'    }',1)
    path=root/'main.swift';path.write_text(source)
    binary=contents/'MacOS/TestRestart'
    subprocess.run(['xcrun','swiftc',str(path),'-o',str(binary)],check=True)
    (contents/'Info.plist').write_bytes(plistlib.dumps({'CFBundleExecutable':'TestRestart','CFBundleIdentifier':'cc.qqtoken.feiyu.bridge-test.'+str(os.getpid()),'CFBundlePackageType':'APPL','CFBundleName':'Restart Test'}))
    subprocess.run(['codesign','--force','--sign','-',str(bundle)],check=True)
    first=subprocess.Popen([str(binary)])
    try:
        end=time.monotonic()+55
        report=work/'report.json'
        while time.monotonic()<end and not report.exists():
            first.poll()  # Reap the directly launched parent, as LaunchServices does.
            time.sleep(.2)
        assert report.exists(), (resources/'test-logs/lifecycle.log').read_text() if (resources/'test-logs/lifecycle.log').exists() else 'no lifecycle log'
        result=json.loads(report.read_text());assert result=={'verified':True,'security':'passed'},result
        runs=json.loads((resources/'runs.json').read_text());assert len(runs)==2,runs
        first.wait(timeout=5)
        time.sleep(3)
        print('PASS: real WKWebView rejects stale credentials, forces restart, restores durable receipt and verifies plugin version in a new app instance')
    finally:
        if first.poll() is None:first.terminate()
        if (resources/'runs.json').exists():
            for run in json.loads((resources/'runs.json').read_text()):
                for pid in run.values():
                    try:os.kill(pid,signal.SIGTERM)
                    except ProcessLookupError:pass
