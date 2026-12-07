"""Native installer cancellation and quit-refusal gates with isolated app fixtures.
System authorization is simulated; never touches /Applications, real Dock or user data.
"""
from pathlib import Path
import json,os,plistlib,subprocess,tempfile,time,uuid
HERE=Path(__file__).resolve().parent

def bundle(path,identifier,version,executable):
    (path/'Contents/MacOS').mkdir(parents=True)
    (path/'Contents/Resources').mkdir()
    (path/'Contents/Info.plist').write_bytes(plistlib.dumps({'CFBundleExecutable':executable,'CFBundleIdentifier':identifier,'CFBundlePackageType':'APPL','CFBundleShortVersionString':version,'CFBundleName':'Installer Test'}))

def sign(path):subprocess.run(['codesign','--force','--sign','-',str(path)],check=True,capture_output=True)
with tempfile.TemporaryDirectory(prefix='feiyu installer gates ') as temp:
    root=Path(temp);home=root/'home';(home/'Applications').mkdir(parents=True)
    destination=root/'Applications/飞鱼工作台.app';bundle(destination,'cc.qqtoken.feiyu.workbench','0.1.12','Stub')
    (destination/'Contents/MacOS/Stub').write_text('#!/bin/sh\nexit 0\n');(destination/'Contents/MacOS/Stub').chmod(0o755);sign(destination)
    original=(destination/'Contents/Info.plist').read_bytes()
    uid='cc.qqtoken.feiyu.refusal.'+uuid.uuid4().hex
    refusal=root/'Refusal.app';bundle(refusal,uid,'0.1.0','Refusal')
    refusal_source=root/'refusal.swift';refusal_source.write_text('''import AppKit
final class Delegate:NSObject,NSApplicationDelegate {func applicationShouldTerminate(_ sender:NSApplication)->NSApplication.TerminateReply {.terminateCancel}}
let app=NSApplication.shared;app.setActivationPolicy(.accessory);let d=Delegate();app.delegate=d;app.run()
''')
    subprocess.run(['xcrun','swiftc',str(refusal_source),'-o',str(refusal/'Contents/MacOS/Refusal')],check=True)
    for mode in ['cancel','quit-refused']:
        app=root/(mode+'.app');bundle(app,'cc.qqtoken.feiyu.installer.test.'+mode,'0.1.13','Installer')
        resources=app/'Contents/Resources';payload=resources/'Payload/飞鱼工作台.app';bundle(payload,'cc.qqtoken.feiyu.workbench','0.1.13','Stub')
        (payload/'Contents/MacOS/Stub').write_text('#!/bin/sh\nexit 0\n');(payload/'Contents/MacOS/Stub').chmod(0o755);sign(payload)
        report=root/(mode+'.json')
        source=(HERE/'installer/main.swift').read_text()
        source=source.replace('URL(fileURLWithPath:"/Applications/飞鱼工作台.app")','URL(fileURLWithPath:'+json.dumps(str(destination),ensure_ascii=False)+')')
        source=source.replace('let home=FileManager.default.homeDirectoryForCurrentUser','let home=URL(fileURLWithPath:'+json.dumps(str(home))+')')
        source=source.replace('NSRunningApplication.runningApplications(withBundleIdentifier:AppInstallRecord.identifier)','NSRunningApplication.runningApplications(withBundleIdentifier:'+json.dumps(uid if mode=='quit-refused' else uid+'.none')+')')
        source=source.replace('guard alert.runModal() == .alertFirstButtonReturn else{return}','guard NSApplication.ModalResponse.alertFirstButtonReturn == .alertFirstButtonReturn else{return}')
        source=source.replace('Date().addingTimeInterval(20)','Date().addingTimeInterval(0.7)')
        source=source.replace('let p=Process();p.executableURL', 'if executable=="/usr/bin/osascript" {throw InstallFailure("User canceled -128")}\n    let p=Process();p.executableURL',1)
        source=source.replace('window.center();window.makeKeyAndOrderFront(nil);NSApp.activate(ignoringOtherApps:true)', '''window.center();window.orderOut(nil)
        Timer.scheduledTimer(withTimeInterval:0.1,repeats:false){_ in
            self.begin()
            precondition(self.working && self.install.isBusy && !self.install.isEnabled && !self.cancel.isEnabled)
            precondition(self.install.title=="正在安装中…" && self.install.titleColor == NSColor.white)
        }
        Timer.scheduledTimer(withTimeInterval:0.2,repeats:true){timer in
            if self.headline.stringValue=="暂时无法安装" {
                precondition(!self.working && !self.install.isBusy && self.cancel.isEnabled)
                precondition(self.install.title=="安装并保留数据")
                let result=["message":self.message.stringValue]
                try! JSONSerialization.data(withJSONObject:result).write(to:URL(fileURLWithPath:REPORT))
                timer.invalidate();NSApp.terminate(nil)
            }
        }'''.replace('REPORT',json.dumps(str(report))))
        source=source.replace('        window.title="安装飞鱼工作台"','        window.title="安装测试"')
        main=root/'main.swift';main.write_text(source)
        subprocess.run(['xcrun','swiftc',str(HERE/'installer/InstallCore.swift'),str(main),'-o',str(app/'Contents/MacOS/Installer')],check=True)
        sign(app)
        refusing=None
        try:
            if mode=='quit-refused':
                refusing=subprocess.Popen([str(refusal/'Contents/MacOS/Refusal')]);time.sleep(.5)
            subprocess.run([str(app/'Contents/MacOS/Installer')],check=True,timeout=20,capture_output=True)
            result=json.loads(report.read_text())
            assert ('取消系统授权' in result['message']) if mode=='cancel' else ('退出' in result['message']),result
            assert (destination/'Contents/Info.plist').read_bytes()==original
            assert not (root/'Applications/.FeiyuWorkbench-install').exists()
        finally:
            if refusing is not None:refusing.kill();refusing.wait(timeout=5)
    # An independently invoked helper without authorization fails closed.
    rejected=subprocess.run([str(app/'Contents/MacOS/Installer'),'--commit',str(os.getuid())],capture_output=True,text=True,timeout=5)
    assert rejected.returncode!=0 and '系统授权' in rejected.stderr
    print('PASS: native authorization cancellation and app quit refusal preserve old app; direct unprivileged commit rejected')
