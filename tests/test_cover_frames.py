import asyncio
import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from app.cover_frames import CoverFrameError, extract_cover_frame, frame_score
from app.ffmpeg import ffmpeg_path, ffprobe_path
from app.workspace import WorkspaceStore
import app.main as main


class CoverFramesTest(unittest.TestCase):
    def test_score_rejects_black_white_and_prefers_clear_detail(self):
        black = bytes(160 * 90)
        white = bytes([255]) * (160 * 90)
        flat = bytes([128]) * (160 * 90)
        detailed = bytes([60, 190] * (160 * 90 // 2))
        self.assertFalse(frame_score(black)[0])
        self.assertFalse(frame_score(white)[0])
        self.assertGreater(frame_score(detailed), frame_score(flat))
        self.assertGreater(frame_score(detailed), frame_score(white))

    def test_real_extraction_selects_nonblack_frame_and_preserves_dimensions(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            video = root / 'test.mp4'
            subprocess.run([ffmpeg_path(), '-v', 'error', '-f', 'lavfi', '-i', 'color=black:s=240x320:r=10:d=1',
                            '-f', 'lavfi', '-i', 'testsrc2=s=240x320:r=10:d=5',
                            '-filter_complex', '[0:v][1:v]concat=n=2:v=1:a=0[out]', '-map', '[out]',
                            '-c:v', 'mpeg4', str(video)], check=True, capture_output=True)
            image = root / 'refs' / 'selected.jpg'
            timestamp = extract_cover_frame(video, image)
            self.assertIn(timestamp, [1, 2, 3, 4])
            result = subprocess.run([ffprobe_path(), '-v', 'error', '-show_entries', 'stream=width,height',
                                     '-of', 'json', str(image)], check=True, capture_output=True)
            self.assertEqual(json.loads(result.stdout)['streams'][0], {'width': 240, 'height': 320})
            self.assertEqual(list(image.parent.iterdir()), [image])

    def test_real_subsecond_video_uses_first_frame(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            video = root / 'short.mp4'
            subprocess.run([ffmpeg_path(), '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=160x90:r=10:d=0.3',
                            '-c:v', 'mpeg4', str(video)], check=True, capture_output=True)
            self.assertEqual(extract_cover_frame(video, root / 'selected.jpg'), 0)

    def test_sampling_stops_before_five_seconds_and_ties_choose_earliest(self):
        with TemporaryDirectory() as folder:
            seen = []
            def run(command, **kwargs):
                if "-show_entries" in command:
                    return subprocess.CompletedProcess(command, 0, stdout=b'{"format":{"duration":"8"}}')
                if "-ss" in command:
                    second = int(command[command.index("-ss") + 1])
                    seen.append(second)
                    self.assertEqual(int(command[command.index("-t") + 1]), 5 - second)
                    Path(command[-1]).write_bytes(b'jpeg')
                    return subprocess.CompletedProcess(command, 0, stdout=b'')
                return subprocess.CompletedProcess(command, 0, stdout=bytes([60, 190] * 160))
            with patch('app.cover_frames.subprocess.run', side_effect=run):
                self.assertEqual(extract_cover_frame(Path('input.mp4'), Path(folder) / 'selected.jpg'), 0)
            self.assertEqual(seen, [0, 1, 2, 3, 4])

    def test_real_corrupt_video_reports_failure_without_candidates(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / 'bad.mp4'
            source.write_bytes(b'not a video')
            with self.assertRaises(CoverFrameError):
                extract_cover_frame(source, root / 'refs' / 'selected.jpg')
            self.assertFalse((root / 'refs' / 'selected.jpg').exists())

    def test_missing_tool_timeout_and_corrupt_video_have_safe_errors(self):
        for error, message in [(FileNotFoundError(), '未找到'),
                               (subprocess.TimeoutExpired('ffmpeg', 10), '超时'),
                               (subprocess.CalledProcessError(1, 'ffprobe', stderr=b'secret path'), '无法读取')]:
            with self.subTest(error=type(error)), patch('app.cover_frames.subprocess.run', side_effect=error):
                with self.assertRaisesRegex(CoverFrameError, message):
                    extract_cover_frame(Path('bad.mp4'), Path('unused.jpg'))

    def test_endpoint_and_reference_persistence(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            store = WorkspaceStore(root / 'workspace', root / 'downloads')
            account = store.create_account('测试', 'both')
            script = store.create_blank_script(account['id'], '封面')
            sid = script['id']
            with patch('app.main.workspace_store', store), patch('app.main.DOWNLOAD_DIR', root / 'downloads'):
                self.assertEqual(asyncio.run(main.cover_reference_from_video(sid)), {'reference': None})
                relative = f'scripts/{sid}/publish-assets/source.mp4'
                video = root / 'workspace' / relative
                video.parent.mkdir(parents=True)
                video.write_bytes(b'video')
                store.save_publish_assets(sid, {'video': {'path': relative, 'name': 'source.mp4'}, 'covers': {}})
                def extract(source, destination):
                    self.assertEqual(source, video.resolve())
                    destination.parent.mkdir(parents=True)
                    destination.write_bytes(b'jpeg')
                    return 2.0
                with patch('app.cover_frames.extract_cover_frame', side_effect=extract):
                    reference = asyncio.run(main.cover_reference_from_video(sid))['reference']
                self.assertEqual(reference['timestamp'], 2)
                self.assertEqual(reference['source'], 'publish-video')
                saved = asyncio.run(main.save_script_cover_state(sid, main.CoverStateRequest(
                    state={'prompt': '原稿', 'uploadedImages': [reference]})))
                self.assertEqual(saved['state']['uploadedImages'], [reference])
                async def start_title():
                    async def finish(job_id, title, **kwargs):
                        store.complete_cover_title_generation(sid, job_id, {'mainTitle': '主标题', 'subtitle': '副标题'})
                    with patch('app.main._cover_title_source', return_value='已确认发布标题'), patch(
                        'app.main._script_business_context', new=AsyncMock(return_value={})
                    ), patch('app.main.run_cover_title_job', side_effect=finish):
                        response = await main.generate_cover_title(sid, main.CoverTitleRequest(referenceId=reference['id']))
                        self.assertEqual(response.status_code, 202)
                        job_id = json.loads(response.body)['jobId']
                        await main._cover_title_job_tasks.pop(job_id)
                        main.cover_title_jobs.pop(job_id, None)
                        main.cover_title_jobs_by_script.pop(sid, None)
                asyncio.run(start_title())
                self.assertIn('@视频封面参考图（第1张参考图）', store.get_cover_state(sid)['prompt'])
                store.start_cover_title_generation(sid, 'job', reference_id=reference['id'])
                store.complete_cover_title_generation(sid, 'job', {'mainTitle': '主标题', 'subtitle': '副标题'})
                restored = WorkspaceStore(root / 'workspace', root / 'downloads').get_cover_state(sid)
                self.assertEqual(restored['uploadedImages'], [reference])
                self.assertIn('@视频封面参考图（第1张参考图）', restored['prompt'])
                with patch.object(store, 'get_publish_assets', return_value={'video': {'path': '/etc/passwd'}}):
                    with self.assertRaises(HTTPException) as error:
                        asyncio.run(main.cover_reference_from_video(sid))
                    self.assertEqual(error.exception.status_code, 422)
                def replace_video(source, destination):
                    result = extract(source, destination)
                    store.save_publish_assets(sid, {'video': None, 'covers': {}})
                    return result
                with patch('app.cover_frames.extract_cover_frame', side_effect=replace_video):
                    with self.assertRaises(HTTPException) as error:
                        asyncio.run(main.cover_reference_from_video(sid))
                    self.assertEqual(error.exception.status_code, 409)

    def test_title_completion_does_not_overwrite_edits(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            store = WorkspaceStore(root / 'workspace', root / 'downloads')
            account = store.create_account('测试', 'both')
            sid = store.create_blank_script(account['id'], '封面')['id']
            for edit in [{'prompt': '用户新稿'}, {'prompt': '', 'uploadedImages': [{'id': 'manual', 'url': 'manual.jpg'}]}]:
                store.save_cover_state(sid, {'prompt': '原稿', 'uploadedImages': []})
                store.start_cover_title_generation(sid, 'job')
                store.save_cover_state(sid, edit)
                store.complete_cover_title_generation(sid, 'job', {'mainTitle': '主标题', 'subtitle': '副标题'})
                self.assertEqual(store.get_cover_state(sid)['prompt'], edit['prompt'])
                self.assertFalse(store.get_cover_status(sid)['titleGeneration']['applied'])


if __name__ == '__main__':
    unittest.main()
