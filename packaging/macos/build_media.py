"""Persistent, fingerprinted redistributable FFmpeg/x264/LAME build cache."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from prepare_runtime import CACHE, HERE, fetch_locked, sha, fingerprint, cache_valid, seal_cache, safe_extract


def toolchain_info():
    return {name: subprocess.check_output(command, text=True).strip() for name, command in {
        'sdk': ['xcrun', '--sdk', 'macosx', '--show-sdk-version'],
        'clang': ['xcrun', 'clang', '--version'],
        'swift': ['xcrun', 'swiftc', '--version'],
    }.items()}


def ensure_media(arch, toolchain):
    sources = json.loads((HERE/'media-sources.json').read_text())
    for name, entry in sources.items():
        fetch_locked(name, entry)
    key = fingerprint({'arch':arch, 'sources':sources, 'toolchain':toolchain, 'recipe':sha(Path(__file__))})
    target = CACHE/'media'/arch/key
    if cache_valid(target, key):
        print('复用媒体工具缓存：'+arch, flush=True)
        return target, key
    print('编译媒体工具（首次或输入变化）：'+arch, flush=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    # Compiler inputs live in a short path without spaces; only final runtime
    # binaries and licenses persist, so future runs never depend on this path.
    with tempfile.TemporaryDirectory(prefix='feiyu-media-', dir='/tmp') as tmp:
        work = Path(tmp)
        try:
            compile_media(arch, work, sources)
        finally:
            if (work/'build.log').exists():
                shutil.copy2(work/'build.log', target.parent/'last-build.log')
        with tempfile.TemporaryDirectory(prefix='.prepare-', dir=target.parent) as output:
            stage = Path(output)/'payload'; (stage/'bin').mkdir(parents=True)
            (stage/'licenses').mkdir()
            for name in ['ffmpeg', 'ffprobe']:
                shutil.copy2(work/'installed/bin'/name, stage/'bin'/name)
            for name in ['COPYING.GPLv2','COPYING.GPLv3','COPYING.LGPLv2.1','COPYING.LGPLv3','LICENSE.md']:
                path = work/'ffmpeg-7.1.1'/name
                if path.exists(): shutil.copy2(path, stage/'licenses'/name)
            shutil.copy2(work/'x264-b35605ace3ddf7c1a5d67a2eb553f034aef41d55/COPYING', stage/'licenses/x264-COPYING')
            shutil.copy2(work/'lame-3.100/COPYING', stage/'licenses/LAME-COPYING')
            seal_cache(stage, key)
            if target.exists(): shutil.rmtree(target)
            stage.rename(target)
    return target, key


def compile_media(arch, work, sources):
    prefix=work/'installed';prefix.mkdir(exist_ok=True)
    target=arch+'-apple-macos12.0'
    pkg=work/'pkg-config'
    pkg.write_text("#!/bin/sh\nif [ \"$1\" = --version ]; then echo 1.0.0; exit 0; fi\ncase \"$*\" in *x264*) ;; *) exit 1;; esac\ncase \"$*\" in *--cflags*) echo -I"+str(prefix/"include")+";; *--libs*) echo -L"+str(prefix/"lib")+" -lx264;; *--modversion*) echo 0.157.0;; esac\n")
    pkg.chmod(0o755)
    env={**os.environ,'MACOSX_DEPLOYMENT_TARGET':'12.0', 'CC':f'clang -target {target}',
         'PKG_CONFIG_PATH':str(prefix/'lib/pkgconfig')}
    with (work/'build.log').open('w') as log:
        def run(args,cwd):
            print(arch, args[0],flush=True)
            subprocess.run(args,cwd=cwd,env=env,stdout=log,stderr=subprocess.STDOUT,check=True)
        for name in sources:
            safe_extract(CACHE/name, work)
        x264=work/'x264-b35605ace3ddf7c1a5d67a2eb553f034aef41d55'
        run(['./configure',f'--prefix={prefix}','--enable-static','--disable-cli','--disable-asm','--disable-opencl','--host='+('aarch64' if arch=='arm64' else arch)+'-apple-darwin'],x264)
        run(['make','clean'],x264)
        run(['make','-j4'],x264);run(['make','install'],x264)
        lame=work/'lame-3.100'
        # Static library only: no host dylib or standalone CLI in the app.
        run(['./configure',f'--prefix={prefix}','--enable-static','--disable-shared',
             '--disable-frontend','--disable-decoder','--disable-asm',
             '--host='+('aarch64' if arch=='arm64' else arch)+'-apple-darwin'],lame)
        run(['make','-j4'],lame);run(['make','install'],lame)
        ffmpeg=work/'ffmpeg-7.1.1'
        run(['./configure',f'--prefix={prefix}',f'--cc=clang -target {target}',
             '--enable-cross-compile','--target-os=darwin',f'--arch={arch}',
             '--disable-autodetect','--enable-zlib','--disable-doc','--disable-debug','--disable-ffplay','--disable-network',
             '--disable-x86asm',f'--pkg-config={pkg}','--enable-gpl','--enable-libx264','--enable-libmp3lame',
             f'--extra-cflags=-I{prefix}/include -mmacosx-version-min=12.0',
             f'--extra-ldflags=-L{prefix}/lib -mmacosx-version-min=12.0'],ffmpeg)
        run(['make','-j4'],ffmpeg);run(['make','install'],ffmpeg)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description='构建并持久缓存媒体工具')
    parser.add_argument('--arch',choices=['both','arm64','x86_64'],default='both')
    args=parser.parse_args()
    toolchain=toolchain_info()
    for arch in (['arm64','x86_64'] if args.arch=='both' else [args.arch]):
        print(ensure_media(arch,toolchain)[0])
