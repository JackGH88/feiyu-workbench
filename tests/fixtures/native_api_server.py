"""Isolated real API with a signed fake WeChat transport. Test-only process."""
import base64
import datetime as dt
import json
import os
from pathlib import Path
import socket
import sys
import time
import uuid

root=Path(os.environ['JOINT_API_ROOT'])
tmp=Path(os.environ['JOINT_TEMP'])
sys.path.insert(0,str(root))
# Stop any accidental external transport before app imports.
_original_connect=socket.socket.connect
def connect(sock,address):
    if isinstance(address,tuple) and address[0] not in ('127.0.0.1','::1','localhost'):
        raise RuntimeError('External network prohibited by joint acceptance')
    return _original_connect(sock,address)
socket.socket.connect=connect
os.environ.update(DATABASE_URL='sqlite:///'+str(tmp/'api.db'),MOCK_SMS='true',MOCK_PAYMENT='false',
    DISABLE_WORKER='true',ADMIN_PASSWORD='joint-offline-admin',PLATFORM_SECRET='joint-test-only',PLATFORM_CRED_KEY='joint-test-only')
from app import config
config.ENV_FILE=tmp/'absent.env';config.DATA_DIR=tmp;config.RUNTIME_FILE=tmp/'runtime.json'
from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric import rsa,padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import httpx
merchant=rsa.generate_private_key(public_exponent=65537,key_size=2048)
wx=rsa.generate_private_key(public_exponent=65537,key_size=2048)
(tmp/'merchant.pem').write_bytes(merchant.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
(tmp/'wx.pem').write_bytes(wx.public_key().public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo))
os.environ.update(WECHAT_PAY_MCH_ID='1234567890',WECHAT_PAY_APP_ID='wx-joint',WECHAT_PAY_CERT_SERIAL='AB12',
    WECHAT_PAY_PRIVATE_KEY_PATH=str(tmp/'merchant.pem'),WECHAT_PAY_PUBLIC_KEY_PATH=str(tmp/'wx.pem'),
    WECHAT_PAY_PUBLIC_KEY_ID='PUB_KEY_ID_JOINT',WECHAT_PAY_API_V3_KEY='x'*32,
    WECHAT_PAY_NOTIFY_URL='https://joint.invalid/api/payments/wechat/notify')
from app.main import app
from app.services import native_subscription as native,subscriptions
from app.db import get_sessionmaker
from app.models import SubscriptionOrder,SubscriptionPayment,SubscriptionCycle,PointEntry
from app.timeutil import utcnow
from fastapi import Body
states={}
flags={'fail_grant':False,'close_timeout':False}
def signed(raw):
    stamp=str(int(time.time()));nonce='joint-test'
    message=(stamp+'\n'+nonce+'\n').encode()+raw+b'\n'
    sig=wx.sign(message,padding.PKCS1v15(),hashes.SHA256())
    return {'Wechatpay-Serial':'PUB_KEY_ID_JOINT','Wechatpay-Timestamp':stamp,'Wechatpay-Nonce':nonce,'Wechatpay-Signature':base64.b64encode(sig).decode()}
def transport(req):
    if req.url.path.endswith('/native'):
        body=json.loads(req.content);ident=body['out_trade_no']
        states.setdefault(ident,{'mchid':body['mchid'],'appid':body['appid'],'out_trade_no':ident,
            'trade_state':'NOTPAY','trade_type':'NATIVE','amount':body['amount'],'transaction_id':'wx'+ident})
        data={'code_url':'weixin://wxpay/bizpayurl?pr=OFFLINE_'+ident};status=200
    else:
        ident=req.url.path.split('/')[-2 if req.url.path.endswith('/close') else -1]
        if req.url.path.endswith('/close'):
            if flags['close_timeout']: raise httpx.ReadTimeout('offline timeout')
            if states[ident]['trade_state']=='SUCCESS': data={'code':'ORDERPAID'};status=400
            else: states[ident]['trade_state']='CLOSED';data=None;status=204
        else: data=states[ident];status=200
    raw=json.dumps(data).encode() if data is not None else b''
    return httpx.Response(status,content=raw,headers=signed(raw))
original=native.WechatPay
def gateway():
    result=original();result.client=httpx.Client(transport=httpx.MockTransport(transport));return result
native.WechatPay=gateway
activate=subscriptions.activate
def grant(db,order,**kwargs):
    result=activate(db,order,**kwargs)
    if flags['fail_grant']: raise RuntimeError('offline injected grant failure')
    return result
subscriptions.activate=grant

@app.post('/__joint__/flags')
def set_flags(body:dict=Body(...)):
    flags.update(body);return flags

@app.post('/__joint__/pay/{ident}')
async def pay(ident:str,notify:bool=True):
    tx=states[ident];tx['trade_state']='SUCCESS';tx['success_time']=dt.datetime.now(dt.timezone.utc).isoformat()
    if not notify:return {'status':'SUCCESS'}
    resource={'algorithm':'AEAD_AES_256_GCM','nonce':'123456789012','associated_data':'transaction'}
    resource['ciphertext']=base64.b64encode(AESGCM(b'x'*32).encrypt(b'123456789012',json.dumps(tx).encode(),b'transaction')).decode()
    raw=json.dumps({'id':'joint-'+ident,'event_type':'TRANSACTION.SUCCESS','resource_type':'encrypt-resource','resource':resource}).encode()
    # Real HTTP callback route, real signature/decryption, no direct entitlement writes.
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://testserver') as client:
        response=await client.post('/api/payments/wechat/notify',content=raw,headers=signed(raw))
    return {'callbackStatus':response.status_code}

@app.post('/__joint__/due/{ident}')
def due(ident:str):
    with get_sessionmaker()() as db:
        db.get(SubscriptionPayment,ident).next_query_at=None;db.commit()
    return {'ok':True}

@app.get('/__joint__/state/{ident}')
def state(ident:str):
    with get_sessionmaker()() as db:
        order=db.get(SubscriptionOrder,ident)
        return {'status':order.status,'cycles':db.query(SubscriptionCycle).filter_by(order_id=ident).count(),
                'grants':db.query(PointEntry).filter_by(ref_id=ident,kind='grant').count()}

app.router.routes.sort(key=lambda route: 0 if getattr(route,'path','').startswith('/__joint__/') else 1)

if __name__=='__main__':
    import logging
    logging.getLogger('httpx').setLevel(logging.WARNING)
    import uvicorn
    uvicorn.run(app,host='127.0.0.1',port=int(os.environ['JOINT_API_PORT']),log_level='warning')
