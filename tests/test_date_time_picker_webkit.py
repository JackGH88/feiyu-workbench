"""Isolated real WKWebView tests; never loads application APIs or user data."""
import json,subprocess,tempfile,shutil
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
HTML='''<!doctype html><meta charset="utf-8"><script>window.onerror=(message)=>window.__pickerResult={ok:false,error:String(message)};</script><style>body{padding:25px}input{height:42px}dialog:not(.wb-datetime-popup){width:330px;height:230px}</style><input id="date" type="date" value="2024-02-28"><input id="time" type="time" value="12:30"><script src="PICKER"></script><script src="TEST"></script>'''.replace('PICKER',(ROOT/'static/date-time-picker.js').as_uri()).replace('TEST',(ROOT/'tests/date-time-picker-browser.js').as_uri())
SWIFT='''import AppKit
import WebKit
let app=NSApplication.shared;app.setActivationPolicy(.accessory)
class Probe:NSObject,WKNavigationDelegate {
func webView(_ w:WKWebView,didFinish n:WKNavigation!){Timer.scheduledTimer(withTimeInterval:0.15,repeats:true){t in w.evaluateJavaScript("window.__pickerResult || null"){v,e in if let r=v as? [String:Any]{print(String(data:try! JSONSerialization.data(withJSONObject:r),encoding:.utf8)!);exit((r["ok"] as? Bool)==true ? 0 : 1)}}}}}
let probe=Probe();let w=WKWebView(frame:NSRect(x:0,y:0,width:Double(CommandLine.arguments[2])!,height:640));w.navigationDelegate=probe
let win=NSWindow(contentRect:w.frame,styleMask:[.titled],backing:.buffered,defer:false);win.contentView=w;win.makeKeyAndOrderFront(nil)
w.loadFileURL(URL(fileURLWithPath:CommandLine.arguments[1]),allowingReadAccessTo:URL(fileURLWithPath:"/"));app.run()
'''
if __name__=='__main__':
 with tempfile.TemporaryDirectory() as tmp:
  p=Path(tmp);(p/'page.html').write_text(HTML.replace((ROOT/'static/date-time-picker.js').as_uri(),'date-time-picker.js').replace((ROOT/'tests/date-time-picker-browser.js').as_uri(),'test.js'));(p/'main.swift').write_text(SWIFT)
  shutil.copy(ROOT/'static/date-time-picker.js',p/'date-time-picker.js');shutil.copy(ROOT/'static/date-time-picker.css',p/'date-time-picker.css');shutil.copy(ROOT/'tests/date-time-picker-browser.js',p/'test.js')
  subprocess.run(['xcrun','swiftc',str(p/'main.swift'),'-o',str(p/'probe')],check=True,capture_output=True)
  for width in [1000,390]:
   result=subprocess.run([str(p/'probe'),str(p/'page.html'),str(width)],capture_output=True,text=True,timeout=35)
   print(width,result.stdout,result.stderr);assert result.returncode==0
