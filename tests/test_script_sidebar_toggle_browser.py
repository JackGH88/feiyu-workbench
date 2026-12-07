"""Exercise real layout transitions and state retention without accessing user data."""
from pathlib import Path
import re
import pytest
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[1]
html=re.sub(r'<script\b[^>]*>.*?</script>', '', (ROOT/'static/index.html').read_text(), flags=re.S)
@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
def test_script_sidebar_toggle(engine):
 with sync_playwright() as pw:
  browser=getattr(pw,engine).launch()
  page=browser.new_page(viewport={'width':1512,'height':980})
  def route(r):
   path=r.request.url.split('fixture.test',1)[-1].split('?')[0]
   f=ROOT/path.lstrip('/')
   if path=='/': r.fulfill(body=html,content_type='text/html')
   elif f.is_file(): r.fulfill(path=str(f))
   else:r.fulfill(status=404,body='')
  page.route('http://fixture.test/**',route)
  def init():
   page.goto('http://fixture.test/')
   page.evaluate("""()=>{window.accounts=[];window.activeAccountId=null;document.body.classList.remove('is-app-loading');document.querySelectorAll('[inert]').forEach(n=>n.inert=false);document.querySelector('.tool-layout').hidden=false;document.querySelectorAll('.workspace-gate').forEach(n=>n.hidden=true);localStorage.setItem('workspaceModule.v1','scripts');} """)
   page.add_script_tag(path=str(ROOT/'static/workspace-navigation.js'))
   page.wait_for_timeout(350)
  init()
  page.evaluate("""()=>{window.editor=document.querySelector('#workspaceContent');window.list=document.querySelector('#historyList');list.innerHTML=Array.from({length:45},(_,i)=>'<button style="height:60px">脚本 '+i+'</button>').join('');list.scrollTop=200;window.savedScroll=list.scrollTop;window.pauseCalls=0;const v=document.createElement('video');v.pause=()=>pauseCalls++;editor.append(v);const t=document.createElement('textarea');t.id='testDraft';t.value='未保存内容';editor.append(t);} """)
  def geo():return page.evaluate("""()=>{const s=document.querySelector('#scriptSidebar').getBoundingClientRect(),w=document.querySelector('#workspaceContent').getBoundingClientRect(),a=document.querySelector('.account-sidebar').getBoundingClientRect();return {width:s.width,x:w.x,work:w.width,gap:w.x-a.right}}""")
  before=geo()
  page.click('#toggleScriptSidebar');page.wait_for_timeout(100);middle=geo();page.wait_for_timeout(220);after=geo()
  assert 0<middle['width']<before['width'],(engine,before,middle,after)
  assert after['width']==0 and after['work']>before['work'],(engine,before,after)
  assert abs(after['gap']-float(page.evaluate("parseFloat(getComputedStyle(document.querySelector('.tool-layout')).getPropertyValue('--workspace-gap'))")))<1,after
  assert page.evaluate("document.querySelector('#scriptSidebar').inert")
  assert page.get_attribute('#toggleScriptSidebar','aria-expanded')=='false'
  page.click('#toggleScriptSidebar');page.wait_for_timeout(320)
  assert abs(geo()['width']-before['width'])<1
  assert page.evaluate("list===document.querySelector('#historyList') && list.scrollTop===savedScroll && editor===document.querySelector('#workspaceContent') && document.querySelector('#testDraft').value==='未保存内容' && pauseCalls===0")
  # Reverse before the animation finishes, then check the final state.
  page.click('#toggleScriptSidebar');page.wait_for_timeout(60);page.click('#toggleScriptSidebar');page.wait_for_timeout(320)
  assert geo()['width']==before['width']
  page.click('#toggleScriptSidebar');page.wait_for_timeout(320)
  page.evaluate("selectWorkspaceModule('today');selectWorkspaceModule('scripts')");page.wait_for_timeout(320)
  assert geo()['width']==0
  init();assert geo()['width']==0
  page.evaluate("document.querySelector('.tool-layout').classList.toggle('is-account-collapsed')");page.wait_for_timeout(320)
  assert geo()['width']==0
  page.click('#toggleScriptSidebar');page.wait_for_timeout(320);assert geo()['width']==before['width']
  page.emulate_media(reduced_motion='reduce');page.click('#toggleScriptSidebar');assert geo()['width']==0
  page.set_viewport_size({'width':680,'height':980});page.click('#toggleScriptSidebar');assert page.is_visible('#scriptSidebar')
  page.click('#toggleScriptSidebar');assert not page.is_visible('#scriptSidebar') and page.is_visible('#toggleScriptSidebar')
  print(engine,'PASS',{'expanded':before,'mid_animation':middle,'collapsed':after})
  browser.close()
