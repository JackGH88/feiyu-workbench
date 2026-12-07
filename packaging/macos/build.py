"""Build architecture-specific unsigned/ad-hoc macOS apps and DMGs.
Run prepare_runtime.py and build_media.py first. Build on macOS with CLT.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
from prepare_runtime import ensure_runtime
from build_media import ensure_media, toolchain_info
from payload import payload_files

ROOT=Path(__file__).resolve().parents[2]
HERE=Path(__file__).resolve().parent
CACHE=ROOT/'.cache/macos-runtime'
OUT=ROOT/'downloads/macos'


def run(args, **kw): subprocess.run([str(a) for a in args],check=True,**kw)

def sha(path): return hashlib.sha256(path.read_bytes()).hexdigest()

def copytree(source,target):
    shutil.copytree(source,target,symlinks=True,ignore=shutil.ignore_patterns('__pycache__','*.pyc','.DS_Store','previews','*.map'))


def build(arch, dmg=True, out=None, runtime=None, media=None, provenance=None):
    out=Path(out or OUT)
    out.mkdir(parents=True,exist_ok=True)
    version=(ROOT/'VERSION').read_text().strip()
    stage=out/arch
    # Only delete this builder's own output directory, never user state.
    if stage.exists(): shutil.rmtree(stage)
    stage.mkdir()
    bundle=stage/'飞鱼工作台.app'; contents=bundle/'Contents'; resources=contents/'Resources'
    (contents/'MacOS').mkdir(parents=True);resources.mkdir()
    runtime=Path(runtime) if runtime else ensure_runtime(arch)[0]
    media=Path(media) if media else ensure_media(arch,toolchain_info())[0]
    copytree(runtime,resources/'python')
    # Rewrite generated entry points so moving the app never retains build paths.
    for entry in (resources/'python/bin').iterdir():
        if entry.name.endswith('-config'):
            entry.unlink(); continue
        if entry.is_symlink() or not entry.is_file() or macho(entry): continue
        lines=entry.read_text().splitlines(keepends=True)
        if not lines or not lines[0].startswith('#!'): continue
        if 'python' in lines[0]: body=''.join(lines[1:])
        elif len(lines)>2 and "exec'" in lines[1] and 'python' in lines[1]: body=''.join(lines[3:])
        else: continue
        entry.write_text("#!/bin/sh\n'''exec' \"$(dirname \"$0\")/python3.12\" -B \"$0\" \"$@\"\n' '''\n"+body)
    # Development headers and static archive are not runtime dependencies.
    shutil.rmtree(resources/'python/include',ignore_errors=True)
    for path in (resources/'python/lib').rglob('*.a'): path.unlink()
    workbench=resources/'workbench';workbench.mkdir()
    for name in payload_files():
        target = workbench/name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT/name, target)
    shutil.copy2(ROOT/'standalone-edition.json', workbench/'standalone-edition.json')
    shutil.copytree(ROOT/'plugin_dist', workbench/'plugin_dist')
    shutil.copy2(ROOT/'VERSION',workbench/'VERSION')
    shutil.copy2(HERE/'server.py',workbench/'server.py')
    shutil.copy2(HERE/'desktop.js',workbench/'static/desktop.js')
    shutil.copy2(HERE/'desktop.css',workbench/'static/desktop.css')
    index=workbench/'static/index.html'
    index.write_text(index.read_text().replace('</head>', '<link rel="stylesheet" href="/static/desktop.css?v=20261028-shadow-focus"></head>').replace('</body>','<script src="/static/desktop.js?v=20261028-shadow-focus"></script></body>'))
    commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()
    manifest={'version':version,'architecture':arch,'commit':commit,'distribution':'desktop',
              'buildIncludesUncommittedChanges':bool(subprocess.check_output(['git','status','--porcelain','--untracked-files=all'],cwd=ROOT,text=True).strip()), 'minimumMacOS':'12.0','platform':'https://api.qqtoken.cc/workbench/v1'}
    if provenance: manifest['buildInputs']=provenance
    (workbench/'desktop-release.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2))
    tools=resources/'tools';tools.mkdir()
    prefix=media
    for name in ('ffmpeg','ffprobe'):
        shutil.copy2(prefix/'bin'/name,tools/name)
        output=subprocess.check_output([tools/name,'-version'],text=True)
        if '--enable-nonfree' in output: raise RuntimeError('Nonfree media binary refused')
    run(['xcrun','swiftc','-O','-D','NATIVE_SEND','-target',f'{arch}-apple-macos12.0',
         HERE/'assistant/SendPolicy.swift',HERE/'assistant/NativeSender.swift',
         HERE/'main.swift','-o',contents/'MacOS/FeiyuWorkbench'])
    iconset=CACHE/f'Feiyu-{arch}.iconset';iconset.mkdir(exist_ok=True)
    for size in (16,32,128,256,512):
        for scale in (1,2):
            suffix='@2x' if scale==2 else ''
            run(['sips','-z',size*scale,size*scale,ROOT/'static/images/feiyu-logo.png','--out',iconset/f'icon_{size}x{size}{suffix}.png'],stdout=subprocess.DEVNULL)
    run(['iconutil','-c','icns',iconset,'-o',resources/'Feiyu.icns'])
    info={'CFBundleExecutable':'FeiyuWorkbench','CFBundleIdentifier':'cc.qqtoken.feiyu.workbench',
          'CFBundleName':'飞鱼工作台','CFBundleDisplayName':'飞鱼工作台','CFBundlePackageType':'APPL',
          'CFBundleShortVersionString':version,'CFBundleVersion':version,'CFBundleIconFile':'Feiyu',
          'LSMinimumSystemVersion':'12.0','LSMultipleInstancesProhibited':True,'NSHighResolutionCapable':True,
          'NSAppTransportSecurity':{'NSAllowsLocalNetworking':True},
          'NSHumanReadableCopyright':'飞鱼工作台；第三方组件许可详见 Resources/ThirdParty。'}
    (contents/'Info.plist').write_bytes(plistlib.dumps(info))
    third=resources/'ThirdParty';third.mkdir()
    for name in ('requirements.lock','downloads.json','media-sources.json','build_media.py','prepare_runtime.py'):
        shutil.copy2(HERE/name,third/name)
    for name in ('ffmpeg-7.1.1.tar.xz','x264-current.tar.bz2','lame-3.100.tar.gz'):shutil.copy2(CACHE/name,third/name)
    for license_file in (media/'licenses').iterdir():
        shutil.copy2(license_file,third/license_file.name)
    (third/'README.txt').write_text('FFmpeg 7.1.1 + x264: GPL，单独进程调用；本目录附完整对应源码及构建脚本。\nPython 3.12: PSF 及运行时附带许可。Python 包许可保留在各 dist-info 目录。\n源码构建禁用 nonfree、第三方自动探测和网络输入；仅链接系统框架、静态 x264 和 LAME 3.100（LGPL，许可见 LAME-COPYING）。\n')
    audit(bundle,arch)
    # Ad-hoc signing is required for locally built arm64 binaries; this is not Developer ID or notarization.
    for p in sorted(bundle.rglob('*'),key=lambda p:len(p.parts),reverse=True):
        if p.is_file() and not p.is_symlink() and macho(p):
            run(['codesign','--force','--sign','-',p],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    run(['codesign','--force','--sign','-',bundle])
    run(['codesign','--verify','--deep','--strict',bundle])
    shutil.copy2(ROOT/'docs/packaging/安装与更新说明.md',stage/'安装与更新说明.md')
    installer=stage/'安装飞鱼工作台.app'
    install_contents=installer/'Contents';install_resources=install_contents/'Resources'
    (install_contents/'MacOS').mkdir(parents=True)
    (install_resources/'Payload').mkdir(parents=True)
    shutil.copy2(resources/'Feiyu.icns',install_resources/'Feiyu.icns')
    payload=install_resources/'Payload/飞鱼工作台.app'
    shutil.move(str(bundle),str(payload))
    run(['xcrun','swiftc','-O','-target',f'{arch}-apple-macos12.0',
         HERE/'installer/InstallCore.swift',HERE/'installer/main.swift','-o',install_contents/'MacOS/FeiyuInstaller'])
    (install_contents/'Info.plist').write_bytes(plistlib.dumps({
        'CFBundleExecutable':'FeiyuInstaller','CFBundleIdentifier':'cc.qqtoken.feiyu.installer',
        'CFBundleName':'安装飞鱼工作台','CFBundleDisplayName':'安装飞鱼工作台','CFBundlePackageType':'APPL',
        'CFBundleShortVersionString':version,'CFBundleVersion':version,'CFBundleIconFile':'Feiyu',
        'LSMinimumSystemVersion':'12.0','NSHighResolutionCapable':True}))
    run(['codesign','--force','--sign','-',installer])
    run(['codesign','--verify','--deep','--strict',installer])
    audit(installer,arch)
    run([install_contents/'MacOS/FeiyuInstaller','--verify-payload'])
    bundle=payload
    if dmg:
        target=out/f'FeiyuWorkbench-{version}-{arch}.dmg'
        if target.exists():target.unlink()
        run(['hdiutil','create','-volname','飞鱼工作台','-srcfolder',stage,'-format','UDZO','-ov',target])
        (target.with_suffix('.dmg.sha256')).write_text(sha(target)+'  '+target.name+'\n')
        print('BUILT',target, 'bytes',target.stat().st_size)
    return bundle


def macho(path):
    with path.open('rb') as f: magic=f.read(4)
    return magic in (b'\xcf\xfa\xed\xfe',b'\xce\xfa\xed\xfe',b'\xca\xfe\xba\xbe',b'\xca\xfe\xba\xbf')

def audit(bundle,arch):
    forbidden={'.env','.git','.venv','workspace','downloads','plugin_dist','plugin_sources','.DS_Store'}
    report=[]
    for p in bundle.rglob('*'):
        if p.name in forbidden:raise RuntimeError('Forbidden payload: '+str(p))
        if p.is_symlink():
            if not p.resolve().is_relative_to(bundle.resolve()):raise RuntimeError('External symlink: '+str(p))
            if not p.exists():raise RuntimeError('Broken symlink: '+str(p))
        elif p.is_file() and macho(p):
            arches=subprocess.check_output(['lipo','-archs',p],text=True).strip()
            if arch not in arches.split():raise RuntimeError('Wrong architecture: '+str(p))
            deps=subprocess.check_output(['otool','-L',p],text=True)
            for line in deps.splitlines()[1:]:
                if not line.startswith('\t'): continue
                dep=line.strip().split(' (')[0]
                if dep.startswith('/') and not dep.startswith(('/usr/lib/','/System/Library/')):
                    raise RuntimeError('External linkage: '+str(p)+' -> '+dep)
            load=subprocess.check_output(['otool','-l',p],text=True).splitlines()
            minimum=[]
            for i,line in enumerate(load):
                if line.strip().startswith('minos '):minimum.append(line.split()[1])
                if 'cmd LC_VERSION_MIN_MACOSX' in line:minimum.append(load[i+2].split()[1])
            if any(tuple(map(int,v.split('.')[:2]))>(12,0) for v in minimum):raise RuntimeError('Requires newer macOS: '+str(p)+' '+str(minimum))
            report.append({'path':str(p.relative_to(bundle)),'architectures':arches,'minimumMacOS':minimum})
        elif p.is_file() and p.stat().st_size < 2*1024*1024:
            raw=p.read_bytes()
            if str(Path.home()).encode() in raw or str(ROOT).encode() in raw:
                raise RuntimeError('Developer path in payload: '+str(p))
    (bundle.parent/'binary-audit.json').write_text(json.dumps(report,indent=2))

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--arch',choices=['arm64','x86_64'],required=True);parser.add_argument('--no-dmg',action='store_true')
    parser.add_argument('--output-dir',type=Path,default=OUT)
    args=parser.parse_args();build(args.arch,not args.no_dmg,out=args.output_dir)
