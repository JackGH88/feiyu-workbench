"""Real isolated HTTP processes and multiple idle SSE clients; no launchd changes."""
import json
import http.client
from contextlib import contextmanager
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request
from unittest.mock import patch

from app.updates import read_state, write_state
from scripts import restart_workbench as worker

ROOT=Path(__file__).resolve().parents[1]
SERVER=r'''
import os
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from app.plugins.events import EventHub
hub=EventHub(); app=FastAPI()
@app.get('/api/health')
def health(): return {'status':'ok','instanceId':os.environ['PROBE_INSTANCE'],'plugins':{'ok':True}}
@app.get('/events')
async def events(account: str):
    if not hub.accepting: raise HTTPException(503)
    return StreamingResponse(hub.stream(account),media_type='text/event-stream')
@app.post('/prepare')
async def prepare(): hub.pause(); return {'closed':True}
uvicorn.run(app,uds=os.environ['PROBE_SOCKET'],timeout_graceful_shutdown=25,log_level='error')
'''


def test_restart_closes_multiple_tabs_and_recovers_under_fifteen_seconds(tmp_path):
    # Unix sockets keep the probe inside the suite's no-network boundary.
    import tempfile
    socket_dir=tempfile.TemporaryDirectory(prefix='restart-probe-',dir='/tmp')
    socket_path=str(Path(socket_dir.name)/'server.sock')
    origin='http://restart-probe'
    class Connection(http.client.HTTPConnection):
        def connect(self):
            self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
            self.sock.settimeout(self.timeout)
            self.sock.connect(socket_path)
    class Opener:
        @contextmanager
        def open(self,url,timeout=2):
            connection=Connection('restart-probe',timeout=timeout)
            try:
                method=url.get_method() if hasattr(url,'get_method') else 'GET'
                address=url.full_url if hasattr(url,'full_url') else url
                connection.request(method,address.split(origin,1)[1])
                response=connection.getresponse()
                if response.status!=200:raise OSError('probe HTTP '+str(response.status))
                yield response
            finally:connection.close()
    opener=Opener()
    children=[]; streams=[]
    def start(instance):
        process=subprocess.Popen([sys.executable,'-c',SERVER],cwd=ROOT,
            env=dict(os.environ,PROBE_INSTANCE=instance,PROBE_SOCKET=socket_path),
            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
        children.append(process);return process
    def ready(instance):
        deadline=time.monotonic()+10
        while time.monotonic()<deadline:
            try:
                with opener.open(origin+'/api/health',timeout=.5) as response:
                    if json.load(response)['instanceId']==instance:return
            except OSError:pass
            time.sleep(.05)
        raise AssertionError('isolated service did not start')
    try:
        old=start('old');ready('old')
        for account in ('a','a','b','b'):
            context=opener.open(origin+'/events?account='+account,timeout=5)
            stream=context.__enter__();streams.append(context)
            assert stream.readline().startswith(b'retry:')
        path=tmp_path/'workspace/system-restart/job.json'
        write_state(path,dict(id='timing',phase='starting',instanceId='old',forced=True,startedAt=time.time()))
        started=time.monotonic()
        with opener.open(urllib.request.Request(origin+'/prepare',data=b'',method='POST'),timeout=2):pass
        def launch(root,forced,log):
            assert forced
            old.terminate();old.wait(timeout=5)
            start('new')
            command=subprocess.Popen([sys.executable,'-c','pass'],stdout=log,stderr=log)
            children.append(command)
            return command
        with patch.object(worker,'launch_restart',side_effect=launch) as control,patch.object(worker,'owned_pid',return_value=old.pid),patch.object(worker.urllib.request,'build_opener',return_value=opener):
            worker.run(tmp_path,health_url=origin+'/api/health')
        elapsed=time.monotonic()-started
        job=read_state(path)
        assert job['phase']=='complete',job
        assert elapsed<15,elapsed
        control.assert_called_once()
        assert job['newInstanceId']=='new'
        print(f'isolated restart: {elapsed:.3f}s, 4 idle SSE streams, 2 accounts')
    finally:
        for stream in streams:stream.__exit__(None,None,None)
        for process in reversed(children):
            if process.poll() is None:
                process.terminate()
                try:process.wait(timeout=3)
                except subprocess.TimeoutExpired:process.kill();process.wait(timeout=2)
            if process.stderr:process.stderr.close()

        socket_dir.cleanup()
