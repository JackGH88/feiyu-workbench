"""Offline orchestration and cache regressions; no compiler/network/real user data."""
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import prepare_runtime as runtime
import package as release
import build_media as media


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='飞鱼 打包测试 ')
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)

    def test_download_pinned_and_mismatch_never_published(self):
        source=self.root/'source';source.write_bytes(b'pinned')
        entry={'url':source.as_uri(),'sha256':runtime.sha(source)}
        cache=self.root/'cache'
        result=runtime.fetch_locked('archive',entry,cache)
        self.assertEqual(result.read_bytes(),b'pinned')
        source.unlink()
        self.assertEqual(runtime.fetch_locked('archive',entry,cache),result)
        result.write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError,'缓存校验失败'):runtime.fetch_locked('archive',entry,cache)
        source.write_bytes(b'wrong-download')
        with self.assertRaisesRegex(ValueError,'下载校验失败'):runtime.fetch_locked('other',entry,cache)
        self.assertFalse((cache/'other').exists())
        self.assertFalse(list(cache.glob('*.part')))
        with self.assertRaises(ValueError):runtime.fetch_locked('new',{'url':source.as_uri()},cache)

    def test_fingerprint_and_content_invalidation(self):
        target=self.root/'cache';target.mkdir();p=target/'bin';p.write_text('binary')
        runtime.seal_cache(target,'key')
        self.assertTrue(runtime.cache_valid(target,'key'))
        self.assertFalse(runtime.cache_valid(target,'new-recipe'))
        p.write_text('corrupt')
        self.assertFalse(runtime.cache_valid(target,'key'))
        self.assertNotEqual(runtime.fingerprint({'requirements':'a'}),runtime.fingerprint({'requirements':'b'}))

    def test_extract_rejects_external_paths(self):
        archive=self.root/'bad.tar'
        with tarfile.open(archive,'w') as tar:
            item=tarfile.TarInfo('../outside');item.size=3;tar.addfile(item,io.BytesIO(b'bad'))
        with self.assertRaises(ValueError):runtime.safe_extract(archive,self.root/'unpack')
        self.assertFalse((self.root/'outside').exists())

    def test_runtime_reuses_cache_and_removes_old_dependencies(self):
        here=self.root/'recipe';here.mkdir();cache=self.root/'cache';cache.mkdir()
        archive=cache/'python-arm64.tar.gz'
        with tarfile.open(archive,'w:gz') as tar:
            item=tarfile.TarInfo('python/bin/python3.12');item.mode=0o755;item.size=1;tar.addfile(item,io.BytesIO(b'x'))
        lock={'python-arm64.tar.gz':{'url':archive.as_uri(),'sha256':runtime.sha(archive)}}
        (here/'downloads.json').write_text(json.dumps(lock));requirements=here/'requirements.lock';requirements.write_text('old-dependency')
        calls=[]
        def install(args,**kw):
            target=Path(args[0]).parents[1]/'site-packages';target.mkdir()
            (target/requirements.read_text()).write_text('installed');calls.append(args)
        with patch.object(runtime,'CACHE',cache),patch.object(runtime,'HERE',here),patch.object(runtime.subprocess,'run',side_effect=install):
            first,k1=runtime.ensure_runtime('arm64')
            again,k2=runtime.ensure_runtime('arm64')
            self.assertEqual(first,again);self.assertEqual(k1,k2);self.assertEqual(len(calls),1)
            requirements.write_text('new-dependency')
            second,k3=runtime.ensure_runtime('arm64')
            self.assertNotEqual(k1,k3)
            self.assertFalse((second/'site-packages/old-dependency').exists())
            self.assertTrue((second/'site-packages/new-dependency').exists())
            self.assertEqual(json.loads((here/'downloads.json').read_text()),lock)


    def test_media_cache_survives_temporary_build_removal(self):
        here=self.root/'recipe';here.mkdir();cache=self.root/'cache';cache.mkdir()
        (here/'media-sources.json').write_text('{}')
        builds=[]
        def compile_media(arch,work,sources):
            builds.append(work)
            (work/'installed/bin').mkdir(parents=True)
            for name in ['ffmpeg','ffprobe']:(work/'installed/bin'/name).write_text('binary')
            (work/'ffmpeg-7.1.1').mkdir();(work/'ffmpeg-7.1.1/COPYING.GPLv2').write_text('license')
            x=work/'x264-b35605ace3ddf7c1a5d67a2eb553f034aef41d55';x.mkdir();(x/'COPYING').write_text('license')
            lame=work/'lame-3.100';lame.mkdir();(lame/'COPYING').write_text('LGPL license')
        with patch.object(media,'CACHE',cache),patch.object(media,'HERE',here),patch.object(media,'compile_media',side_effect=compile_media):
            first,key=media.ensure_media('arm64',{'sdk':'1'})
            self.assertFalse(builds[0].exists())
            self.assertEqual((first/"licenses/LAME-COPYING").read_text(), "LGPL license")
            again,_=media.ensure_media('arm64',{'sdk':'1'})
            self.assertEqual(first,again);self.assertEqual(len(builds),1)
            changed,_=media.ensure_media('arm64',{'sdk':'2'})
            self.assertNotEqual(first,changed);self.assertEqual(len(builds),2)

    def test_shell_entry_from_other_directory_with_spaces(self):
        project=self.root/'飞鱼 项目';(project/'scripts').mkdir(parents=True);(project/'packaging/macos').mkdir(parents=True)
        script=project/'scripts/package_macos.sh';script.write_bytes((release.ROOT/'scripts/package_macos.sh').read_bytes());script.chmod(0o755)
        (project/'packaging/macos/package.py').write_text('import sys; print("ENTRY", sys.argv[1:])')
        result=subprocess.check_output([str(script),'--arch','arm64'],cwd='/',text=True)
        self.assertIn("['--arch', 'arm64']",result)

    def test_progress_displays_media_cache_reuse(self):
        code = "import sys; from pathlib import Path; sys.path.insert(0,sys.argv[1]); import package; log=open(sys.argv[2],'a'); package.run_step('媒体缓存',log,lambda:print('复用媒体工具缓存：arm64',flush=True))"
        output=subprocess.check_output([sys.executable,'-B','-c',code,str(release.HERE),str(self.root/'step.log')],text=True)
        self.assertIn('复用媒体工具缓存：arm64',output)

    def test_missing_tool_gives_actionable_error(self):
        with patch.object(release.platform,'system',return_value='Darwin'),patch.object(release.shutil,'which',return_value=None):
            with self.assertRaisesRegex(RuntimeError,'Xcode Command Line Tools'):release.preflight(['arm64'])


class EntryTests(unittest.TestCase):
    def test_default_and_explicit_arm64_build_once(self):
        for args in [[], ['--arch', 'arm64']]:
            with self.subTest(args=args), patch.object(sys, 'argv', ['package.py', *args]), patch.object(release, 'package') as build:
                self.assertEqual(release.main(), 0)
                build.assert_called_once_with(['arm64'])

    def test_unsupported_architectures_never_start_build(self):
        for arch in ['both', 'x86_64']:
            with self.subTest(arch=arch), patch.object(sys, 'argv', ['package.py', '--arch', arch]), patch.object(release, 'package') as build, patch.object(sys, 'stderr', io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    release.main()
                self.assertEqual(error.exception.code, 2)
                build.assert_not_called()


class DmgTests(unittest.TestCase):
    def info(self, path, device='/dev/disk90'):
        return {'images':[{'image-path':str(path), 'system-entities':[{'dev-entry':device,'content-hint':'GUID_partition_scheme'}]}]}

    def test_only_target_is_detached_before_verify(self):
        path=Path('/tmp/current.dmg')
        data=self.info(path);data['images']+=self.info('/tmp/other.dmg','/dev/disk91')['images']
        with patch.object(release,'disk_images',return_value=data), patch.object(release,'run_command') as run:
            release.verify_dmg(path)
        self.assertEqual(run.call_args_list,[unittest.mock.call(['hdiutil','detach','/dev/disk90']), unittest.mock.call(['hdiutil','verify',path])])

    def test_busy_detach_is_bounded_and_never_forced(self):
        path=Path('/tmp/current.dmg')
        with patch.object(release,'disk_images',return_value=self.info(path)), patch.object(release,'run_command',side_effect=subprocess.CalledProcessError(1,['hdiutil'])) as run, patch.object(release.time,'sleep'):
            with self.assertRaises(subprocess.CalledProcessError):release.verify_dmg(path)
        self.assertEqual(run.call_count,3)
        self.assertTrue(all(c.args[0]==['hdiutil','detach','/dev/disk90'] for c in run.call_args_list))

    def test_transient_detach_failure_recovers(self):
        path=Path('/tmp/current.dmg')
        with patch.object(release,'disk_images',return_value=self.info(path)), patch.object(release,'run_command',side_effect=[subprocess.CalledProcessError(1,['hdiutil']),None,None]) as run, patch.object(release.time,'sleep'):
            release.verify_dmg(path)
        self.assertEqual(run.call_args_list[-1].args[0],['hdiutil','verify',path])

    def test_corrupt_dmg_still_fails(self):
        with patch.object(release,'disk_images',return_value={'images':[]}), patch.object(release,'run_command',side_effect=subprocess.CalledProcessError(1,['hdiutil'])) as run:
            with self.assertRaises(subprocess.CalledProcessError):release.verify_dmg(Path('/tmp/bad.dmg'))
        self.assertEqual(run.call_count,1)

    def test_ambiguous_device_is_not_detached(self):
        data=self.info('/tmp/current.dmg');data['images'][0]['system-entities']=[]
        with patch.object(release,'disk_images',return_value=data),patch.object(release,'run_command') as run:
            with self.assertRaises(RuntimeError):release.verify_dmg(Path('/tmp/current.dmg'))
        run.assert_not_called()


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='飞鱼 构建 ');self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.out=self.root/'downloads';self.here=self.root/'packaging';self.here.mkdir()
        (self.root/'VERSION').write_text('1.2.3\n')
        docs=self.root/'docs/packaging';docs.mkdir(parents=True);(docs/'安装与更新说明.md').write_text('安装')
        for name in ['requirements.lock','downloads.json','media-sources.json']:(self.here/name).write_text('{}')
        self.commands=[];self.archs=[]
        patches={
            'ROOT':self.root,'HERE':self.here,'OUT':self.out,'CACHE':self.root/'cache',
            'preflight':lambda a:None,'source_inputs':lambda:{'code':'hash'},'git_info':lambda:{'commit':'abc','dirty':True},
            'toolchain_info':lambda:{'sdk':'test'},'ensure_runtime':lambda a:(self.root/'python','runtime-'+a),
            'ensure_media':lambda a,t:(self.root/'media','media-'+a),
            'run_command':lambda args:self.commands.append(args),'build':self.build,
            'disk_images':lambda:{'images':[]},
        }
        for name,value in patches.items():
            p=patch.object(release,name,value);p.start();self.addCleanup(p.stop)

    def build(self,arch,**kw):
        self.archs.append(arch);out=kw['out'];bundle=out/arch/'飞鱼工作台.app';bundle.mkdir(parents=True)
        (bundle/'program').write_bytes(b'code');(bundle.parent/'binary-audit.json').write_text('[]')
        (out/('FeiyuWorkbench-1.2.3-'+arch+'.dmg')).write_bytes(arch.encode())
        return bundle

    def test_both_archs_and_repeat_version_preserves_previous(self):
        first=release.package(['arm64','x86_64']);second=release.package(['arm64'])
        self.assertNotEqual(first,second)
        self.assertTrue((first/'FeiyuWorkbench-1.2.3-x86_64.dmg').exists())
        self.assertEqual(self.archs,['arm64','x86_64','arm64'])
        index=json.loads((self.out/'latest-success.json').read_text())
        self.assertEqual(index['architectures'],['arm64'])
        self.assertEqual(index['directory'],str(second.relative_to(self.out)))
        self.assertEqual((self.root/'VERSION').read_text(),'1.2.3\n')
        manifest=json.loads((first/'build-manifest.json').read_text())
        self.assertEqual(len(manifest['artifacts']),2)
        for artifact in manifest['artifacts']:
            self.assertEqual(artifact['sha256'],runtime.sha(first/artifact['file']))
        self.assertEqual(len([cmd for cmd in self.commands if str(cmd[0])=='hdiutil']),3)

    def test_failures_do_not_replace_success_index(self):
        self.out.mkdir();index=self.out/'latest-success.json';index.write_text('{"old":true}')
        for stage in ['preflight','ensure_runtime','build','run_command']:
            with self.subTest(stage=stage),patch.object(release,stage,side_effect=RuntimeError('模拟失败')):
                with self.assertRaisesRegex(RuntimeError,'模拟失败'):release.package(['arm64'])
            self.assertEqual(index.read_text(),'{"old":true}')
        for status in self.out.glob('*/*/status.json'):
            self.assertEqual(json.loads(status.read_text())['status'],'failed')

    def test_verification_failure_after_build_does_not_publish(self):
        def verify_failure(args):
            if any('verify_bundle.py' in str(value) for value in args):
                raise RuntimeError('安装包验证失败')
        with patch.object(release,'run_command',side_effect=verify_failure):
            with self.assertRaisesRegex(RuntimeError,'安装包验证失败'):release.package(['x86_64'])
        self.assertEqual(self.archs,['x86_64'])
        self.assertFalse((self.out/'latest-success.json').exists())

    def test_source_change_rejects_release(self):
        with patch.object(release,'source_inputs',side_effect=[{'v':'a'},{'v':'b'}]):
            with self.assertRaisesRegex(RuntimeError,'发生变化'):release.package(['arm64'])
        self.assertFalse((self.out/'latest-success.json').exists())

    def test_unique_paths_version_validation_and_lock(self):
        self.assertNotEqual(release.new_run('1.2.3'),release.new_run('1.2.3'))
        with self.assertRaises(ValueError):release.new_run('../escape')
        with release.project_lock():
            with self.assertRaisesRegex(RuntimeError,'已有打包任务'):
                with release.project_lock():pass
        with release.project_lock():pass


if __name__=='__main__':unittest.main()
