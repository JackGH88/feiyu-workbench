"""Publishing preview isolation, source precedence and first-frame cache invalidation."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
import app.main as main
from app.media_compat import ensure_publish_preview_poster
from app.publisher import PublishAssetsStore
from app.workspace import WorkspaceStore


class PublishPreviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = WorkspaceStore(self.root / 'workspace', self.root / 'downloads')
        account = self.store.create_account('预览测试', 'both')
        self.script = self.store.create_blank_script(account['id'], '预览')['id']
        self.other = self.store.create_blank_script(account['id'], '另一个脚本')['id']
        self.assets = PublishAssetsStore(self.root / 'workspace', self.root / 'downloads')
        self.directory = self.assets._safe_asset_dir(self.script, create=True)
        for target, value in [('workspace_store', self.store), ('publish_assets_store', self.assets)]:
            patcher = patch.object(main, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = TestClient(main.app)
        self.url = f'/api/scripts/{self.script}/publish-assets/preview/'

    def bind(self, kind, name, data):
        path = self.directory / name
        path.write_bytes(data)
        asset = {'name': name, 'path': f'scripts/{self.script}/publish-assets/{name}'}
        assets = self.store.get_publish_assets(self.script)
        if kind == 'video':
            assets['video'] = asset
        else:
            assets.setdefault('covers', {})[kind] = asset
        self.store.save_publish_assets(self.script, assets)
        return path

    def test_bound_cover_precedence_replacement_and_isolation(self):
        self.bind('3:4', 'cover.png', b'first')
        response = self.client.get(self.url + 'portrait')
        self.assertEqual(response.content, b'first')
        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.bind('3:4', 'cover.png', b'replacement')
        self.assertEqual(self.client.get(self.url + 'portrait').content, b'replacement')
        self.assertEqual(self.client.get(self.url.replace(self.script, self.other) + 'portrait').status_code, 404)
        self.assertEqual(self.client.get(self.url + 'unknown').status_code, 404)
        self.assertEqual(self.client.get(self.url + 'landscape').status_code, 404)

    def test_generated_default_and_manual_priority(self):
        downloads = self.root / 'downloads'
        downloads.mkdir(exist_ok=True)
        (downloads / 'generated.png').write_bytes(b'generated')
        state = {'results': [{'aspect': '3:4', 'status': 'success', 'imageUrl': '/api/files/generated.png'}]}
        with patch.object(self.store, 'get_cover_state', return_value=state):
            self.assertEqual(self.client.get(self.url + 'portrait').content, b'generated')
            self.bind('3:4', 'manual.png', b'manual')
            self.assertEqual(self.client.get(self.url + 'portrait').content, b'manual')

    def test_missing_and_symlink_rejected(self):
        path = self.bind('3:4', 'cover.png', b'cover')
        path.unlink()
        self.assertEqual(self.client.get(self.url + 'portrait').status_code, 404)
        outside = self.root / 'private.png'
        outside.write_bytes(b'private')
        path.symlink_to(outside)
        self.assertEqual(self.client.get(self.url + 'portrait').status_code, 404)
        state = {'results': [{'aspect': '4:3', 'status': 'success', 'localPath': str(outside)}]}
        with patch.object(self.store, 'get_cover_state', return_value=state):
            self.assertEqual(self.client.get(self.url + 'landscape').status_code, 404)

    def test_video_cache_changes_with_source_and_failure_is_safe(self):
        source = self.bind('video', 'video.mp4', b'first')
        def extract(src, dst):
            dst.write_bytes(b'frame-' + src.read_bytes())
        with patch('app.media_compat._extract_preview_frame', side_effect=extract) as mocked:
            self.assertEqual(self.client.get(self.url + 'video').content, b'frame-first')
            self.assertEqual(self.client.get(self.url + 'video').content, b'frame-first')
            self.assertEqual(mocked.call_count, 1)
            source.write_bytes(b'other')
            os.utime(source, ns=(source.stat().st_atime_ns, source.stat().st_mtime_ns + 1000000))
            self.assertEqual(self.client.get(self.url + 'video').content, b'frame-other')
            self.assertEqual(mocked.call_count, 2)
            source.write_bytes(b'different size')
            self.assertEqual(self.client.get(self.url + 'video').content, b'frame-different size')
        source.write_bytes(b'broken')
        with patch('app.media_compat._extract_preview_frame', side_effect=subprocess.TimeoutExpired('ffmpeg', 60)):
            self.assertEqual(self.client.get(self.url + 'video').status_code, 503)
        self.assertFalse(list(self.directory.glob('*.partial.jpg')))

    def test_video_playback_ranges_and_isolation(self):
        self.bind('video', 'video.mp4', b'0123456789')
        url = self.url + 'video?playback=true'
        response = self.client.get(url, headers={'Range': 'bytes=2-5'})
        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.content, b'2345')
        self.assertEqual(response.headers['content-range'], 'bytes 2-5/10')
        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.assertEqual(response.headers['content-type'], 'video/mp4')
        self.assertEqual(self.client.head(url).headers['content-length'], '10')
        self.assertEqual(self.client.get(url, headers={'Range': 'bytes=-3'}).content, b'789')
        self.assertEqual(self.client.get(url, headers={'Range': 'bytes=20-30'}).status_code, 416)
        self.assertEqual(self.client.get(url.replace(self.script, self.other)).status_code, 404)

    def test_source_changed_during_extraction_is_not_cached(self):
        source = self.bind('video', 'video.mp4', b'first')
        def replace(src, dst):
            dst.write_bytes(b'old frame')
            src.write_bytes(b'new source')
        with patch('app.media_compat._extract_preview_frame', side_effect=replace):
            with self.assertRaises(OSError):
                ensure_publish_preview_poster(source)
        self.assertFalse(list(self.directory.glob('.publish-preview-*.jpg')))


if __name__ == '__main__':
    unittest.main()
