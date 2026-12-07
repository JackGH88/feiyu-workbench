"""One-command local macOS packaging; never publishes or edits version control."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import json
import os
from pathlib import Path
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import time
import traceback
import uuid

from prepare_runtime import ROOT, HERE, CACHE, sha, fingerprint, ensure_runtime, clean_env
from build_media import ensure_media, toolchain_info
from build import build
from payload import payload_files

OUT = ROOT/'downloads/macos'


def atomic_json(path, value):
    path = Path(path)
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temporary.open('w') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write('\n'); stream.flush(); os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def project_lock(cache=None):
    cache = Path(cache or CACHE)
    cache.mkdir(parents=True, exist_ok=True)
    with (cache/'package.lock').open('a+') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('已有打包任务正在运行，请等待完成后再试。')
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def preflight(archs):
    if platform.system() != 'Darwin':
        raise RuntimeError('打包需要在 macOS 上执行。')
    if sys.version_info < (3, 9):
        raise RuntimeError('入口需要 Python 3.9 或以上，请更新 Python 3。')
    for name in ['xcrun','xcode-select','clang','make','git','codesign','hdiutil','sips','iconutil','lipo','otool']:
        if not shutil.which(name):
            raise RuntimeError('缺少工具 '+name+'，请先安装 Xcode Command Line Tools。')
    try:
        subprocess.run(['xcrun','--find','swiftc'],check=True,stdout=subprocess.DEVNULL)
        subprocess.run(['xcrun','--sdk','macosx','--show-sdk-path'],check=True,stdout=subprocess.DEVNULL)
    except subprocess.CalledProcessError as exc:
        raise RuntimeError('Xcode Command Line Tools 不可用，请先完成安装和配置。') from exc
    for arch in archs:
        result = subprocess.run(['/usr/bin/arch','-'+arch,'/usr/bin/true'],capture_output=True)
        if result.returncode:
            message = '无法运行 '+arch+' 目标程序。'
            message += ' Apple 芯片构建 Intel 包需要先安装 Rosetta。' if arch == 'x86_64' else ' Intel Mac 请使用 --arch x86_64；Apple 芯片版需在 Apple 芯片 Mac 构建和验证。'
            raise RuntimeError(message)


def source_inputs():
    files = {name: sha(ROOT/name) for name in payload_files()}
    for name in ['packaging/macos','scripts/package_macos.sh','VERSION','docs/packaging/安装与更新说明.md']:
        root = ROOT/name
        paths = root.rglob('*') if root.is_dir() else [root]
        for path in paths:
            if any(part in {'__pycache__','.DS_Store','previews'} for part in path.parts) or path.suffix in {'.pyc','.map'}:
                continue
            if path.is_file():
                files[str(path.relative_to(ROOT))] = sha(path)
    return files


def git_info():
    def git(*args):
        return subprocess.check_output(['git',*args],cwd=ROOT,text=True).strip()
    return {'commit':git('rev-parse','HEAD'), 'dirty':bool(git('status','--porcelain','--untracked-files=all'))}


def run_step(label, log, function):
    print('▶ '+label, flush=True)
    start = time.monotonic()
    offset = log.tell()
    sys.stdout.flush(); sys.stderr.flush()
    descriptors = [os.dup(1),os.dup(2)]
    try:
        os.dup2(log.fileno(),1); os.dup2(log.fileno(),2)
        print('\n=== '+label+' ===', flush=True)
        result = function()
        sys.stdout.flush();sys.stderr.flush()
    finally:
        sys.stdout.flush();sys.stderr.flush()
        os.dup2(descriptors[0],1);os.dup2(descriptors[1],2)
        for descriptor in descriptors:os.close(descriptor)
    with Path(log.name).open() as reader:
        reader.seek(offset)
        for line in reader:
            if line.startswith(('复用', '准备独立 Python', '编译媒体工具')):
                print('  '+line.strip(), flush=True)
    print('✓ '+label+'（%.1f 秒）' % (time.monotonic()-start), flush=True)
    return result


def run_command(args):
    subprocess.run([str(v) for v in args],cwd=ROOT,env=clean_env(),check=True)


def disk_images():
    return plistlib.loads(subprocess.check_output(
        ['hdiutil','info','-plist'],cwd=ROOT,env=clean_env()))


def verify_dmg(path):
    """Release only this build's image; never force-detach or bypass verification."""
    path=Path(path)
    for attempt in range(3):
        images=[image for image in disk_images().get('images',[])
                if image.get('image-path') and Path(image['image-path']).resolve()==path.resolve()]
        if not images:
            break
        devices={entity.get('dev-entry') for image in images
                 for entity in image.get('system-entities',[])
                 if entity.get('content-hint')=='GUID_partition_scheme'}
        if len(images)!=1 or len(devices)!=1 or not re.fullmatch(r'/dev/disk[0-9]+',next(iter(devices)) or ''):
            raise RuntimeError('无法唯一识别本次 DMG 的残留设备，停止校验：'+str(path))
        device=next(iter(devices))
        print('释放本次 DMG 残留挂载：'+device,flush=True)
        try:
            run_command(['hdiutil','detach',device])
            break
        except subprocess.CalledProcessError:
            if attempt==2:
                raise
            time.sleep(1)
    run_command(['hdiutil','verify',path])


def new_run(version, out=None):
    out = Path(out or OUT)
    if not re.fullmatch(r'\d+\.\d+\.\d+',version):
        raise ValueError('VERSION 必须为 X.Y.Z 格式，打包不会自动修改版本号。')
    stamp = datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d-%H%M%S')
    run = out/version/(stamp+'-'+uuid.uuid4().hex[:8])
    run.mkdir(parents=True,exist_ok=False)
    return run


def publish_success(run, manifest, out=None):
    out = Path(out or OUT)
    # Call only after every check and artifact collection succeeds.
    atomic_json(run/'status.json',{'status':'success','version':manifest['version'],'architectures':manifest['architectures']})
    atomic_json(out/'latest-success.json',{
        'version':manifest['version'], 'architectures':manifest['architectures'],
        'directory':str(run.relative_to(out)), 'manifest':'build-manifest.json',
    })


def package(archs):
    with project_lock():
        version = (ROOT/'VERSION').read_text().strip()
        run = new_run(version)
        print('版本：'+version+'；架构：'+', '.join(archs), flush=True)
        print('日志：'+str(run/'build.log'), flush=True)
        atomic_json(run/'status.json',{'status':'building'})
        with (run/'build.log').open('a',buffering=1) as log:
            try:
                run_step('检查构建环境',log,lambda:preflight(archs))
                initial = source_inputs()
                run_step('入口脚本清单回归检查',log,lambda:run_command([sys.executable,'-B',HERE/'test_payload.py']))
                provenance = git_info()
                source_key = fingerprint(initial)
                toolchain = run_step('读取编译工具版本',log,toolchain_info)
                manifest = {'version':version, 'architectures':archs, 'source':provenance,
                    'sourceFingerprint':source_key, 'sourceFiles':initial, 'toolchain':toolchain,
                    'host':{'architecture':platform.machine(),'macOS':platform.mac_ver()[0]},
                    'builtAt':datetime.now(timezone(timedelta(hours=8))).isoformat(),
                    'caches':{}, 'artifacts':[], 'checks':[], 'verificationScope':'自动检查通过不等于人工安装验收'}
                runtimes = {}
                media = {}
                for arch in archs:
                    runtimes[arch], runtime_key = run_step('准备 Python 与固定依赖：'+arch,log,lambda a=arch:ensure_runtime(a))
                    media[arch], media_key = run_step('准备媒体工具与许可证：'+arch,log,lambda a=arch:ensure_media(a,toolchain))
                    manifest['caches'][arch] = {'runtime':runtime_key,'media':media_key}
                native_python = runtimes.get(platform.machine(),runtimes[archs[0]])/'bin/python3.12'
                for name in ['test_plugin_import_ui.py','test_desktop_styles.py','test_installer.py','test_installer_ui.py','test_startup_diagnostics.py','test_window_shortcuts.py','test_quit_bundle.py','test_window_lifecycle.py','test_process_ownership.py','test_restart_lifecycle.py','test_startup_port.py','test_plugin_restart_bridge.py']:
                    run_step('原生检查：'+name,log,lambda n=name:run_command([native_python,'-I','-B',HERE/n]))
                    manifest['checks'].append({'name':name,'status':'passed'})
                work = run/'.work'
                for arch in archs:
                    bundle = run_step('构建应用与安装包：'+arch,log,lambda a=arch:build(a,out=work,runtime=runtimes[a],media=media[a],provenance={'sourceFingerprint':source_key,**manifest['caches'][a]}))
                    run_step('隔离后端与媒体检查：'+arch,log,lambda b=bundle:run_command([native_python,'-I','-B',HERE/'verify_bundle.py',b]))
                    dmg = work/('FeiyuWorkbench-'+version+'-'+arch+'.dmg')
                    run_step('校验 DMG：'+arch,log,lambda p=dmg:verify_dmg(p))
                    manifest['checks'].append({'architecture':arch,'name':'binary-audit/codesign/backend/media/dmg','status':'passed'})
                    manifest['artifacts'].append({'architecture':arch,'file':dmg.name,'sha256':sha(dmg),'downloadBytes':dmg.stat().st_size,
                        'installedFileBytes':sum(p.stat().st_size for p in bundle.rglob('*') if p.is_file() and not p.is_symlink())})
                    shutil.copy2(work/arch/'binary-audit.json',run/('binary-audit-'+arch+'.json'))
                if source_inputs() != initial or git_info() != provenance:
                    raise RuntimeError('打包期间源文件或 Git 状态发生变化，本次不更新成功索引。请停止修改后重试。')
                collect(run,work,manifest)
                publish_success(run,manifest)
            except BaseException as exc:
                traceback.print_exc(file=log)
                atomic_json(run/'status.json',{'status':'failed','error':str(exc)})
                print('打包失败：'+str(exc)+'\n完整日志：'+str(run/'build.log'),file=sys.stderr,flush=True)
                raise
        print('打包完成：'+str(run),flush=True)
        for item in manifest['artifacts']:
            print('  '+item['file']+'（%.1f MB）' % (item['downloadBytes']/1e6),flush=True)
        print('自动检查已通过；真实安装、旧系统及人工交互仍需试装验证。',flush=True)
        return run


def collect(run, work, manifest):
    for item in manifest['artifacts']:
        source = work/item['file']
        if sha(source) != item['sha256']:
            raise RuntimeError('安装包在校验后发生变化：'+item['file'])
        source.rename(run/item['file'])
    (run/'SHA256SUMS.txt').write_text(''.join(item['sha256']+'  '+item['file']+'\n' for item in manifest['artifacts']))
    shutil.copy2(ROOT/'docs/packaging/安装与更新说明.md',run/'安装与更新说明.md')
    components = run/'components';components.mkdir()
    for name in ['requirements.lock','downloads.json','media-sources.json']:
        shutil.copy2(HERE/name,components/name)
    atomic_json(run/'build-manifest.json',manifest)
    (run/'自动验证报告.md').write_text('# 飞鱼工作台 '+manifest['version']+' 自动打包报告\n\n'
        '本目录安装包通过原生生命周期、子进程、二进制审计、签名完整性、隔离后端与媒体、DMG 校验。详情见 build-manifest.json。\n\n'
        '构建架构：'+', '.join(manifest['architectures'])+'。\n\n'
        '人工验收待完成：实际安装、窗口拖动与交互、旧系统、真实登录与计费、外部助手。\n\n'
        '没有 Apple Developer ID 签名或公证。构建不修改 VERSION、不提交或推送代码。组件版本与校验清单见 components，许可证及对应媒体源码在应用包 ThirdParty 目录。\n')
    shutil.rmtree(work)


def main():
    parser = argparse.ArgumentParser(description='飞鱼工作台一键打包；沿用 VERSION，不发布到远程')
    parser.add_argument('--arch',choices=['arm64'],default='arm64',help='仅生成 Apple 芯片（arm64）安装包')
    args = parser.parse_args()
    try:
        package([args.arch])
    except (Exception,KeyboardInterrupt) as exc:
        print('未完成打包：'+str(exc),file=sys.stderr)
        return 1
    return 0

if __name__ == '__main__':
    sys.exit(main())
