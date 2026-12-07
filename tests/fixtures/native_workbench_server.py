"""Isolated workbench process, real routes/static assets, no startup jobs."""
import os
from pathlib import Path
import socket
import sys
from contextlib import asynccontextmanager
from dataclasses import replace
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
_original_connect=socket.socket.connect
def connect(sock,address):
    if isinstance(address,tuple) and address[0] not in ('127.0.0.1','::1','localhost'):
        raise RuntimeError('External network prohibited by joint acceptance')
    return _original_connect(sock,address)
socket.socket.connect=connect
from app import main
from app.settings import AppSettings
from app.subscription import SubscriptionStore,SubscriptionService
from fastapi.responses import HTMLResponse
store=SubscriptionStore(Path(os.environ['JOINT_TEMP'])/'workbench')
store.save({'session':{'accessToken':os.environ['JOINT_TOKEN'],'paymentIdentity':'joint-account','phone':'13800000000'}})
settings=replace(AppSettings(),workbench_platform_mode='live',workbench_api_base_url=os.environ['JOINT_API_URL'])
service=SubscriptionService(store,settings)
main._subscription_service=lambda:service
@asynccontextmanager
async def lifespan(app):yield
main.app.router.lifespan_context=lifespan
@main.app.get('/__joint__/ui',response_class=HTMLResponse)
def ui():
    return '''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><link rel="stylesheet" href="/ui-design-standard/apple-minimal.css"><link rel="stylesheet" href="/static/subscription.css"><title>本地两端微信支付联合验收</title><body style="padding:24px"><section id="accountContent" class="account-page"></section><dialog id="subscriptionModal"></dialog><script>localStorage.setItem('accountTab.v1','plans');window.showToast=console.log;</script><script src="/static/subscription.js"></script></body></html>'''
main.app.router.routes.sort(key=lambda route: 0 if getattr(route,'path','').startswith('/__joint__/') else 1)

if __name__=='__main__':
    import logging
    logging.getLogger('httpx').setLevel(logging.WARNING)
    import uvicorn
    uvicorn.run(main.app,host='127.0.0.1',port=int(os.environ['JOINT_WB_PORT']),log_level='warning')
