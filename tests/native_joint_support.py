"""Launch two isolated local servers; only the WeChat transport is simulated."""
import contextlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import httpx
ROOT=Path(__file__).resolve().parents[1]

def port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));return sock.getsockname()[1]

def ready(url,process):
    for _ in range(100):
        if process.poll() is not None:raise RuntimeError('isolated server exited')
        try:
            if httpx.get(url,timeout=1,trust_env=False).status_code==200:return
        except httpx.HTTPError:pass
        time.sleep(.1)
    raise RuntimeError('isolated server startup timeout')

@contextlib.contextmanager
def joint_servers():
    api_root=Path(os.environ.get('CREATION_API_ROOT',str(ROOT.parent/'创作服务API')))
    if not (api_root/'app/services/wechat_pay.py').exists():raise RuntimeError('Set CREATION_API_ROOT to the Native-capable API checkout')
    processes=[]
    with tempfile.TemporaryDirectory(prefix='wechat-joint-') as directory:
        env={**os.environ,'JOINT_TEMP':directory,'JOINT_API_ROOT':str(api_root),'JOINT_API_PORT':str(port()),'JOINT_WB_PORT':str(port())}
        api='http://127.0.0.1:'+env['JOINT_API_PORT'];wb='http://127.0.0.1:'+env['JOINT_WB_PORT']
        try:
            api_python=os.environ.get('CREATION_API_PYTHON','/usr/bin/python3')
            process=subprocess.Popen([api_python,str(ROOT/'tests/fixtures/native_api_server.py')],env=env,stdout=subprocess.DEVNULL)
            processes.append(process);ready(api+'/api/health',process)
            with httpx.Client(base_url=api,trust_env=False) as client:
                sent=client.post('/workbench/v1/auth/sms/send',json={'phone':'13800000000'}).json()['data']
                login=client.post('/workbench/v1/auth/login',json={'phone':'13800000000','code':sent['mockCode'],'device':'joint-test','agreementVersion':'workbench-v1'}).json()['data']
            env.update(JOINT_API_URL=api,JOINT_TOKEN=login['accessToken'])
            process=subprocess.Popen([sys.executable,str(ROOT/'tests/fixtures/native_workbench_server.py')],env=env,stdout=subprocess.DEVNULL)
            processes.append(process);ready(wb+'/__joint__/ui',process)
            yield {'api':api,'workbench':wb}
        finally:
            for process in reversed(processes):
                process.terminate()
                try:process.wait(timeout=5)
                except subprocess.TimeoutExpired:process.kill();process.wait()

if __name__=='__main__':
    with joint_servers() as servers:
        print(json.dumps(servers),flush=True)
        try:
            while True:time.sleep(1)
        except KeyboardInterrupt:pass
