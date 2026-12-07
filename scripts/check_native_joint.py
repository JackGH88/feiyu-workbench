"""Actual workbench HTTP → actual creation API → signed fake WeChat callbacks."""
import base64
import uuid
import httpx
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tests"))
from native_joint_support import joint_servers


def test_two_services_create_callback_recovery_and_close(servers):
    with httpx.Client(base_url=servers['workbench'],trust_env=False,timeout=15) as wb, httpx.Client(base_url=servers['api'],trust_env=False) as api:
        overview=wb.get('/api/subscription/overview')
        assert overview.status_code==200,overview.text
        owner=overview.json()['paymentOwner']
        headers={'X-Payment-Owner':owner,'Idempotency-Key':uuid.uuid4().hex}
        def buy():
            r=wb.post('/api/subscription/purchase',json={'planId':'basic','method':'微信支付'},headers=headers)
            assert r.status_code==200,r.text
            return r.json()
        order=buy();ident=order['orderId']
        assert order['status']=='created' and order['payment']['status']=='ready'
        assert b'<svg' in base64.b64decode(order['qrImage'].split(',')[1])
        assert buy()['orderId']==ident
        detail=wb.get('/api/subscription/orders/'+ident,headers=headers).json()
        assert detail['payment']['codeUrl']==order['payment']['codeUrl']
        api.post('/__joint__/flags',json={'fail_grant':True})
        response=api.post('/__joint__/pay/'+ident)
        assert response.status_code==200,response.text
        assert response.json().get('callbackStatus')==204,response.text
        pending=wb.post('/api/subscription/orders/'+ident+'/query',headers=headers).json()
        assert pending['status']=='paid' and pending['qrImage'] is None
        assert api.get('/__joint__/state/'+ident).json()=={'status':'paid','cycles':0,'grants':0}
        api.post('/__joint__/flags',json={'fail_grant':False})
        recovered=wb.post('/api/subscription/orders/'+ident+'/query',headers=headers).json()
        assert recovered['status']=='granted' and recovered['qrImage'] is None
        response=api.post('/__joint__/pay/'+ident)
        assert response.status_code==200,response.text
        assert response.json().get('callbackStatus')==204,response.text
        assert api.get('/__joint__/state/'+ident).json()=={'status':'granted','cycles':1,'grants':1}
        overview=wb.get('/api/subscription/overview').json()
        assert overview['subscription']['planName']=='基础版'
        assert float(overview['points']['available'])==699
        headers['Idempotency-Key']=uuid.uuid4().hex
        ident=buy()['orderId']
        api.post('/__joint__/flags',json={'close_timeout':True})
        assert wb.post('/api/subscription/orders/'+ident+'/close',headers=headers).status_code==503
        assert api.get('/__joint__/state/'+ident).json()['status']=='created'
        api.post('/__joint__/flags',json={'close_timeout':False})
        assert wb.post('/api/subscription/orders/'+ident+'/close',headers=headers).json()['status']=='closed'
        headers['Idempotency-Key']=uuid.uuid4().hex
        ident=buy()['orderId']
        api.post('/__joint__/pay/'+ident,params={'notify':'false'})
        api.post('/__joint__/due/'+ident)
        assert wb.post('/api/subscription/orders/'+ident+'/query',headers=headers).json()['status']=='granted'
        assert api.get('/__joint__/state/'+ident).json()['grants']==1

if __name__=='__main__':
    with joint_servers() as servers:
        test_two_services_create_callback_recovery_and_close(servers)
    print('PASS: real workbench ↔ real API, signed callback, paid recovery, duplicate grant protection, close timeout, active query')
