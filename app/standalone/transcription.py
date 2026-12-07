"""拆解文案管道：本地提音频，分段直传千问，成功段落持久化后复用。"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

from app.audio import extract_mp3
from app.ffmpeg import ffmpeg_path, ffprobe_path
from .clients import ProviderError


def atomic_json(path, value):
    temporary = path.with_suffix('.tmp')
    fd = os.open(str(temporary), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as out:
        json.dump(value, out, ensure_ascii=False)
        out.flush()
        os.fsync(out.fileno())
    temporary.replace(path)


def prepare_chunks(audio, directory):
    try:
        result = subprocess.run([ffprobe_path(), '-v', 'error', '-show_entries', 'format=duration', '-of', 'default=noprint_wrappers=1:nokey=1', str(audio)], capture_output=True, text=True, check=True, timeout=30)
        duration = float(result.stdout.strip())
        if not 0 < duration <= 12 * 3600:
            raise ValueError()
        directory.mkdir(exist_ok=True)
        # 240 秒留足供应商 5 分钟上限余量；统一 64kbps，远小于 10MB。
        paths = []
        for index, start in enumerate(range(0, int(duration) + 1, 240)):
            if duration - start < 0.01:
                break
            path = directory / f'{index:04d}.mp3'
            if not path.is_file():
                temp = path.with_suffix('.partial.mp3')
                subprocess.run([ffmpeg_path(), '-y', '-ss', str(start), '-i', str(audio), '-t', str(min(240, duration - start)), '-vn', '-ac', '1', '-ar', '16000', '-codec:a', 'libmp3lame', '-b:a', '64k', str(temp)], capture_output=True, check=True, timeout=300)
                temp.replace(path)
            paths.append(path)
        return duration, paths
    except (subprocess.SubprocessError, OSError, ValueError):
        raise ProviderError('unsupported', '音频准备失败，请检查素材和本机 FFmpeg。') from None


async def run_pipeline(store, task, providers):
    directory = store._task_directory(task)
    speech_credentials = await providers.task_credentials('speech', directory)
    if task.source == 'upload':
        media = Path(task.media_path)
        if not media.is_file():
            raise ProviderError('unsupported', '本地素材已不可用，请重新选择文件。')
        await asyncio.to_thread(store._keep_local_video, media, directory / 'video.mp4')
    else:
        media = directory / 'video.mp4'
        if not media.is_file() or media.stat().st_size == 0:
            url = task.platform.get('mediaUrl')
            if not url:
                store._set_phase(task, 'parsing', '正在通过 SnapAny 解析链接')
                match = re.search(r'https://[^\s<>]+', task.share_text)
                if not match:
                    raise ProviderError('unsupported', '请提供完整 HTTPS 分享链接。')
                marker = directory / 'parse-submission.json'
                saved = json.loads(marker.read_text()) if marker.exists() else {}
                if saved.get('status') == 'submitting':
                    raise ProviderError('upstream', '原解析请求结果未知，请先核对服务商记录；未重复提交。')
                if saved.get('result'):
                    result = saved['result']
                else:
                    credentials = await providers.task_credentials('parse', directory)
                    atomic_json(marker, {'status': 'submitting'})
                    try:
                        result = await providers.parse(match.group().rstrip('，。；！）)'), credentials=credentials)
                    except ProviderError as exc:
                        if exc.kind not in ('network', 'upstream'):
                            marker.unlink(missing_ok=True)
                        raise
                    atomic_json(marker, {'status': 'complete', 'result': result})
                url = result['url']
                task.platform.update(mediaUrl=url, mediaTitle=result['title'])
                store._write_task(task)
            store._set_phase(task, 'downloading', '正在下载音视频')
            await providers.download(url, media)
    audio = directory / 'audio.mp3'
    if not audio.is_file() or not audio.stat().st_size:
        store._set_phase(task, 'extracting', '正在本机提取音频')
        await asyncio.to_thread(extract_mp3, media, audio)
    duration, chunks = await asyncio.to_thread(prepare_chunks, audio, directory / 'qwen-chunks')
    texts = []
    for index, chunk in enumerate(chunks):
        store._set_phase(task, 'transcribing', f'千问正在识别第 {index + 1}/{len(chunks)} 段')
        # 只复用同一段音频、同一已保存配置的成功结果。
        digest = await asyncio.to_thread(lambda: hashlib.sha256(chunk.read_bytes()).hexdigest())
        cache = chunk.with_suffix('.json')
        saved = json.loads(cache.read_text()) if cache.is_file() else {}
        identity = digest + ':' + speech_credentials[3]
        if saved.get('identity') == identity and isinstance(saved.get('text'), str):
            text = saved['text']
        else:
            if saved.get('status') == 'submitting':
                raise ProviderError('upstream', '原转写分段结果未知，请先核对服务商记录；未重复提交。')
            atomic_json(cache, {'identity': identity, 'status': 'submitting'})
            try:
                text = await providers.transcribe_chunk(chunk, credentials=speech_credentials)
            except ProviderError as exc:
                if exc.kind not in ('network', 'upstream'):
                    cache.unlink(missing_ok=True)
                raise
            atomic_json(cache, {'identity': identity, 'status': 'complete', 'text': text})
        if text:
            texts.append(text)
    text = '\n\n'.join(texts)
    if not text:
        raise ProviderError('unsupported', '音频中没有识别到可用文案。')
    (directory / 'transcript.txt').write_text(text, encoding='utf-8')
    atomic_json(directory / 'transcript.json', {'source': 'qwen3-asr-flash', 'text': text, 'segments': [], 'timestampsAvailable': False, 'durationSeconds': duration})
    atomic_json(directory / 'video.json', {'title': task.platform.get('mediaTitle') or task.media_name, 'duration_seconds': duration, 'source': 'local', 'metrics': {}})
    task.platform['verifiedDurationSeconds'] = duration
    store._write_task(task)
