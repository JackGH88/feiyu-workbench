"""Real server downgrade startup, isolated HOME/free socket; no network or user writes."""
from pathlib import Path
import json,os,socket,subprocess,sys,tempfile,uuid
HERE=Path(__file__).resolve().parent
with tempfile.TemporaryDirectory(prefix='feiyu diagnostic 中文 ') as tmp:
    root=Path(tmp).resolve();work=root/'Test.app/Contents/Resources/workbench';(work/'app').mkdir(parents=True)
    (work/'app/__init__.py').write_text('')
    for name in ('runtime.py', 'desktop_migration.py', 'legacy_data.py'):
        (work/'app'/name).write_text((HERE.parents[1]/'app'/name).read_text())
    (work/'desktop-release.json').write_text(json.dumps({'version':'0.1.13'}))
    home=root/'home';data=home/'Library/Application Support/FeiyuWorkbench';data.mkdir(parents=True)
    for name in ['desktop-data-version.json','desktop-data-version.previous.json']:
        (data/name).write_text(json.dumps({'version':'0.1.14'}))
    (data/'account-sentinel').write_text('preserved')
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    (work/'server.py').write_text((HERE/'server.py').read_text().replace('18427',str(port)))
    instance=str(uuid.uuid4())
    result=subprocess.run([sys.executable,'-I','-B',str(work/'server.py')],env={**os.environ,'HOME':str(home),'FEIYU_INSTANCE':instance,'FEIYU_PARENT_PID':str(os.getpid())},capture_output=True,text=True,timeout=15)
    assert result.returncode!=0, result.stdout
    assert (home/f'Library/Logs/FeiyuWorkbench/startup-{instance}.json').exists(), result.stderr
    report=json.loads((home/f'Library/Logs/FeiyuWorkbench/startup-{instance}.json').read_text())
    assert report['currentVersion']=='0.1.13' and report['requiredVersion']=='0.1.14'
    assert report['code']=='data_version_incompatible' and Path(report['appPath']).resolve()==(root/'Test.app').resolve()
    assert (data/'account-sentinel').read_text()=='preserved'
    assert json.loads((data/'desktop-data-version.json').read_text())['version']=='0.1.14'
    print('PASS: real startup diagnostic gives exact versions/path, preserves user data, exits before backend or paid calls')
