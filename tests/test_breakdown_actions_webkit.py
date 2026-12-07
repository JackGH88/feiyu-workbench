"""Native pointer regression for breakdown actions; isolated DOM, no API/data changes."""
from pathlib import Path
import subprocess,tempfile,json

def test_breakdown_actions_webkit():
    root=Path(__file__).resolve().parents[1]
    s=(root/'static/breakdown.js').read_text();index=(root/'static/index.html').read_text()
    markup='<div id="breakdownActionsControl"'+index.split('<div id="breakdownActionsControl"',1)[1].split('</header>',1)[0]
    keys={'actionsControl':'breakdownActionsControl','actionsButton':'breakdownActionsButton','actionsPanel':'breakdownActionsPanel','collectCopyButton':'breakdownCollectCopyButton','addTopicButton':'breakdownAddTopicButton','deleteButton':'breakdownDeleteButton'}
    js='const dom={'+','.join(k+':document.getElementById('+json.dumps(v)+')' for k,v in keys.items())+'};\n'
    js+='function setActionsOpen('+s.split('function setActionsOpen(',1)[1].split('function renderHeaderActions()',1)[0]
    js+='dom.actionsButton.addEventListener("click",'+s.split('dom.actionsButton.addEventListener("click",',1)[1].split('dom.form.addEventListener',1)[0]
    js+='''window.hits=[];for(const key of ['collectCopyButton','addTopicButton','deleteButton']){dom[key].disabled=false;dom[key].addEventListener('click',()=>{hits.push(key);setActionsOpen(false,true)})}dom.actionsButton.disabled=false;'''
    css='\n'.join((root/p).read_text() for p in ['ui-design-standard/apple-minimal.css','static/styles.css','packaging/macos/desktop.css'])
    html='<meta charset="utf-8"><style>'+css+'body{padding:100px}#breakdownActionsControl{width:300px}</style>'+markup+'<input id="outside" style="position:fixed;left:600px;top:600px;width:200px"><script>'+js+'</script>'
    # Use the established real mouse-down/up driver rather than DOM .click().
    driver=(root/'tests/test_script_actions_webkit.py').read_text().split("sw=r'''",1)[1].split('class Probe:',1)[0]
    driver=driver.replace('deadline:.now()+0.1','deadline:.now()+0.3')
    sw=driver+'''class Probe:NSObject,WKNavigationDelegate {
    func run(_ index:Int){
     let ids=["breakdownCollectCopyButton","breakdownAddTopicButton","breakdownDeleteButton"]
     if index == ids.count {
     click("breakdownActionsButton"){click("outside"){web.evaluateJavaScript("JSON.stringify({hits,closed:dom.actionsPanel.hidden})"){v,e in
     guard let text=v as? String else{exit(1)};print(text);exit(0)
     }}};return
     }
     click("breakdownActionsButton"){click(ids[index]){web.evaluateJavaScript("hits.length == \\(index+1)"){v,e in
     guard v as? Bool == true else{web.evaluateJavaScript("JSON.stringify({hits,hidden:dom.actionsPanel.hidden,focus:document.activeElement.id})"){v,_ in print(String(describing:v));exit(1)};return}
     self.run(index+1)
     }}}
    }
    func webView(_ w:WKWebView,didFinish n:WKNavigation!){DispatchQueue.main.asyncAfter(deadline:.now()+0.4){self.run(0)}}
    }
    let probe=Probe();web.navigationDelegate=probe
    let url=URL(fileURLWithPath:CommandLine.arguments[1]);web.loadFileURL(url,allowingReadAccessTo:url.deletingLastPathComponent());DispatchQueue.main.asyncAfter(deadline:.now()+15){exit(2)};app.run()
    '''
    with tempfile.TemporaryDirectory() as tmp:
     p=Path(tmp);(p/'main.swift').write_text(sw);(p/'page.html').write_text(html)
     subprocess.run(['xcrun','swiftc',str(p/'main.swift'),'-o',str(p/'probe')],check=True)
     out=subprocess.run([str(p/'probe'),str(p/'page.html')],check=False,capture_output=True,text=True,timeout=20)
     assert out.returncode==0,out.stdout+out.stderr
     info=json.loads(out.stdout);assert info=={'hits':['collectCopyButton','addTopicButton','deleteButton'],'closed':True},info
     print('PASS: three WKWebView native menu clicks once each; outside dismisses')
