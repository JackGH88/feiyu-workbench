"""Real AppKit/WKWebView acceptance. Run directly; emits four local system chimes."""
import http.server
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parents[1]


def main():
    sys.path.insert(0, str(ROOT))
    from app.return_notifications import ReturnNotifications
    source = (ROOT / 'packaging/macos/main.swift').read_text()
    classes = source[source.index('// Return sound delivery'):source.index('final class Desktop:')]
    bridge = source[source.index('        if message.name == "workbenchReturnSound" {'):source.index('        guard message.name == "workbenchRestart"')]
    html = '''<script>(async()=>{const h=window.webkit.messageHandlers.workbenchReturnSound;let bad=false;try{await h.postMessage({type:'invalid'})}catch(e){bad=true}const sounds=await Promise.all([h.postMessage({type:'return-success'}),h.postMessage({type:'return-success'})]);window.webkit.messageHandlers.probeResult.postMessage({bad,sounds})})()</script>'''
    swift = '''import AppKit
import WebKit
CLASSES
let app=NSApplication.shared;app.setActivationPolicy(.accessory)
final class Probe:NSObject,WKScriptMessageHandlerWithReply {
var web:WKWebView!;var ready=true;var stopping=false;var restarting=false
let returnSoundPlayer=ReturnSoundPlayer()
var delivery:ReturnSoundDelivery!
func local(_ url:URL)->Bool{return url.scheme == "http" && url.host == "127.0.0.1" && url.port == Int(CommandLine.arguments[1])}
func userContentController(_ userContentController:WKUserContentController,didReceive message:WKScriptMessage,replyHandler:@escaping(Any?,String?)->Void){
if message.name == "probeResult" {
print(String(data:try! JSONSerialization.data(withJSONObject:message.body),encoding:.utf8)!)
// No visible page and no page polling: native delivery must still drain the server.
web.window?.miniaturize(nil);web.window?.orderOut(nil);web.stopLoading()
delivery.start();replyHandler(true,nil);return
}
BRIDGE
replyHandler(nil,"unknown")
}}
let p=Probe();let config=WKWebViewConfiguration()
for name in ["workbenchReturnSound","probeResult"]{config.userContentController.addScriptMessageHandler(p,contentWorld:.page,name:name)}
p.web=WKWebView(frame:NSRect(x:0,y:0,width:500,height:300),configuration:config)
let win=NSWindow(contentRect:p.web.frame,styleMask:[.titled,.miniaturizable],backing:.buffered,defer:false);win.contentView=p.web;win.makeKeyAndOrderFront(nil)
let base=URL(string:"http://127.0.0.1:"+CommandLine.arguments[1])!
p.delivery=ReturnSoundDelivery(base:base,instance:"probe",player:p.returnSoundPlayer)
p.web.load(URLRequest(url:base))
DispatchQueue.main.asyncAfter(deadline:.now()+12){p.delivery.stop();print("native probe finished");exit(0)}
app.run()
'''.replace('CLASSES', classes).replace('BRIDGE', bridge)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        ledger = ReturnNotifications(root)
        for i in range(2):
            ledger.record(str(i), account_id=f'account-{i}', script_id=f'script-{i}', message='成功', kind='video' if i else 'script')
        acks = []
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def do_GET(self):
                self.send_response(200); self.send_header('Content-Type', 'text/html'); self.end_headers(); self.wfile.write(html.encode())
            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                if self.path.endswith('/claim'):
                    assert data['desktopInstance'] == 'probe'
                    result = {'item': ledger.claim(data['clientId'], True)}
                else:
                    played = self.path.endswith('/ack')
                    assert ledger.finish(data['id'], data['token'], played)
                    if played:
                        acks.append(data['id'])
                    result = {'ok': True}
                self.send_response(200); self.send_header('Content-Type','application/json'); self.end_headers(); self.wfile.write(json.dumps(result).encode())
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            (root/'main.swift').write_text(swift)
            subprocess.run(['xcrun','swiftc',str(root/'main.swift'),'-o',str(root/'probe')],check=True)
            result = subprocess.run([str(root/'probe'),str(server.server_port)],capture_output=True,text=True,check=True,timeout=20)
            bridge_result = json.loads(result.stdout.splitlines()[0])
            assert bridge_result == {'bad': True, 'sounds': [True, True]}, result.stdout
            assert len(acks) == len(set(acks)) == 2, (acks, result.stdout, result.stderr)
            assert ledger.pending() == []
            print('PASS: actual WKWebView validates origin/type and queues two rapid chimes; native delivery acknowledges two all-account sounds with window hidden/minimized and page stopped.')
        finally:
            server.shutdown(); server.server_close()


if __name__ == '__main__':
    main()
