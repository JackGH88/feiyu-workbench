"""Run the actual desktop bind/lock prelude against an isolated occupied port."""
from pathlib import Path
import socket
import subprocess
import sys
import tempfile

with tempfile.TemporaryDirectory(prefix='feiyu-port-') as tmp:
    root=Path(tmp); (root/'app').mkdir()
    (root/'app/__init__.py').write_text('')
    (root/'app/runtime.py').write_text('from pathlib import Path\nDATA_ROOT=Path(__file__).parents[1]/"data"\nLOG_ROOT=DATA_ROOT/"logs"\ndef release_info(): return {}\n')
    with socket.socket() as external:
        external.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        external.bind(('127.0.0.1',0)); external.listen()
        port=external.getsockname()[1]
        source=Path(__file__).with_name('server.py').read_text().split('from app.runtime import prepare_data_version')[0]
        path=root/'server.py';path.write_text(source.replace("('127.0.0.1', 18427)",f"('127.0.0.1', {port})"))
        result=subprocess.run([sys.executable,str(path)],capture_output=True,text=True)
        assert result.returncode==72,result.stderr
        assert '端口已被其他程序占用' in result.stderr
        assert external.getsockname()[1]==port
    result=subprocess.run([sys.executable,str(path)],capture_output=True,text=True)
    assert result.returncode==0,result.stderr
    print('PASS: occupied port has explicit status; external listener preserved; released port binds successfully')

# A real connection closed by the server leaves TCP TIME_WAIT after the
# process exits. Restart must work immediately without bypassing live owners.
with tempfile.TemporaryDirectory(prefix='feiyu-time-wait-') as tmp:
    root=Path(tmp);(root/'app').mkdir()
    (root/'app/__init__.py').write_text('')
    (root/'app/runtime.py').write_text('from pathlib import Path\nDATA_ROOT=Path(__file__).parents[1]/"data"\nLOG_ROOT=DATA_ROOT/"logs"\ndef release_info(): return {}\n')
    with socket.socket() as reservation:
        reservation.bind(('127.0.0.1',0));port=reservation.getsockname()[1]
    prelude=Path(__file__).with_name('server.py').read_text().split('from app.runtime import prepare_data_version')[0]
    prelude=prelude.replace("('127.0.0.1', 18427)",f"('127.0.0.1', {port})")
    worker=root/'worker.py'
    worker.write_text(prelude+'\nprint("READY",flush=True)\nconnection,_=sock.accept()\nconnection.shutdown(socket.SHUT_WR)\nconnection.close()\nsock.close()\n')
    for cycle in range(3):
        proc=subprocess.Popen([sys.executable,str(worker)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            assert proc.stdout.readline().strip()=='READY',proc.stderr.read()
            with socket.create_connection(('127.0.0.1',port),timeout=3) as client:
                assert client.recv(1)==b''
            proc.wait(timeout=3);assert proc.returncode==0
        finally:
            if proc.poll() is None:proc.kill();proc.wait()
    print('PASS: real connections and immediate restart survive TIME_WAIT across 3 cycles')
