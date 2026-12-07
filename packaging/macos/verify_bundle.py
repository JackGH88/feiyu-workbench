"""Offline smoke test with temporary HOME: no user sessions, network or live billing."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from payload import local_scripts, validate_entry_scripts


def verify(bundle):
    resources=bundle.resolve()/'Contents/Resources'
    validate_entry_scripts(resources/'workbench')
    python=resources/'python/bin/python3.12'
    subprocess.run([python, '-I', '-B', Path(__file__).with_name('test_material_sync_ui.py'),
                    resources/'workbench'], check=True)
    with tempfile.TemporaryDirectory(prefix='feiyu-clean-home-') as home:
        env={**os.environ,'HOME':home,'FEIYU_DESKTOP':'1','FEIYU_INSTANCE':'offline-smoke',
             'PATH':'/usr/bin:/bin:/usr/sbin:/sbin','PYTHONDONTWRITEBYTECODE':'1'}
        code='''
import json
import sys
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from unittest.mock import patch
import httpx
# TestClient uses its own in-process transport; block accidental external HTTP.
from fastapi.testclient import TestClient
from app import main
from app.settings import load_settings
from app.runtime import DATA_ROOT, prepare_data_version
assert load_settings().workbench_platform_mode == 'live'
assert load_settings().workbench_api_base_url == 'https://api.qqtoken.cc'
assert not list((DATA_ROOT/'workspace').glob('**/manifest.json'))
with patch('app.updates.fetch_feed', return_value={'schemaVersion': 1, 'desktop': None, 'source': None}), patch('httpx.AsyncClient.request', side_effect=AssertionError('external HTTP forbidden')), TestClient(main.app, base_url='http://127.0.0.1:18427') as client:
 h=client.get('/api/health').json()
 assert h['distribution']=='desktop' and h['plugins']['ok']
 assert h['downloadDir']==str(DATA_ROOT/'downloads')
 assert client.get('/').status_code == 200
 assert client.get('/static/desktop.js').status_code == 200
 assert client.get('/static/desktop.css').status_code == 200
 assert '/static/desktop.css' in client.get('/').text
 for script in json.loads(sys.argv[2]):
  response = client.get('/' + script)
  assert response.status_code == 200, script
  assert response.content == (Path(sys.argv[1])/script).read_bytes(), script
 u=client.get('/api/system/update/status').json()
 assert u['distribution']=='desktop' and not u['available']
 assert '安装包' in u['updateMessage']
 prepare_data_version(DATA_ROOT, h['runningVersion']['version'])
 sentinel=DATA_ROOT/'workspace/preserved.txt'
 sentinel.write_text('keep')
 prepare_data_version(DATA_ROOT, h['runningVersion']['version'])
 assert sentinel.read_text()=='keep'
 print('backend smoke passed',h['architecture'])
'''
        subprocess.run([python,'-I','-B','-c',code,resources/'workbench',json.dumps(local_scripts(resources/'workbench'))],env=env,check=True,cwd=home)
        video=Path(home)/'测试视频.mp4'
        subprocess.run([resources/'tools/ffmpeg','-v','error','-f','lavfi','-i','color=c=blue:s=320x240:d=1',
            '-f','lavfi','-i','sine=frequency=440:duration=1','-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac',video],env=env,check=True)
        result=subprocess.check_output([resources/'tools/ffprobe','-v','error','-show_streams','-of','json',video],env=env)
        assert {s['codec_type'] for s in json.loads(result)['streams']} == {'video','audio'}
        subprocess.run([resources/'tools/ffmpeg','-v','error','-i',video,'-frames:v','1',Path(home)/'frame.png'],check=True,env=env)
        subprocess.run([resources/'tools/ffmpeg','-v','error','-i',video,'-af','loudnorm','-f','null','-'],check=True,env=env)
        # Exercise the production breakdown path, not just AAC generation.
        # This fails with a missing libmp3lame even if video/AAC checks pass.
        extract_code = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from app.audio import extract_mp3
extract_mp3(Path(sys.argv[2]), Path(sys.argv[3]))
"""
        audio = Path(home)/'拆解音频.mp3'
        subprocess.run([python,'-I','-B','-c',extract_code,resources/'workbench',video,audio],env=env,check=True,cwd=home)
        audio_info = json.loads(subprocess.check_output([resources/'tools/ffprobe','-v','error','-show_streams','-of','json',audio],env=env))['streams']
        assert len(audio_info)==1 and audio_info[0]['codec_name']=='mp3', audio_info
        assert audio_info[0]['channels']==1 and audio_info[0]['sample_rate']=='16000', audio_info
        assert int(audio_info[0]['bit_rate'])==64000, audio_info
        subprocess.run([resources/'tools/ffmpeg','-v','error','-i',audio,'-f','null','-'],env=env,check=True)
        print('media smoke passed: production MP3 extraction, mono 16kHz/64kbps and decode')

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('bundle',type=Path);args=p.parse_args();verify(args.bundle)
