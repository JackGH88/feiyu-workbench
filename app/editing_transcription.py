"""Task-bound speech bridge. Provider credentials never leave the workbench."""
from __future__ import annotations
import asyncio
import json
import math
import os
import uuid
from decimal import Decimal, InvalidOperation
from pathlib import Path
from . import workbench
from .audio import extract_mp3, AudioPreparationError
from .subscription import SubscriptionError


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temp.open('x', encoding='utf-8') as f:
            if os.name != 'nt': os.chmod(temp, 0o600)
            json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)
        os.replace(temp, path)
    finally: temp.unlink(missing_ok=True)


def read(path):
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}


class EditingTranscription:
    def __init__(self, subscription_factory):
        self.factory = subscription_factory
        self.locks = {}
        self.running = {}

    @staticmethod
    def public(state):
        keys = ('status', 'stage', 'errorCode', 'message', 'estimatedPoints', 'chargedPoints',
                'durationSeconds', 'wordCount', 'resultPath', 'wordTimestampsPath', 'platformTaskId')
        return {k: state[k] for k in keys if k in state}

    def identity(self, sub, state):
        if not sub.session_view().get('loggedIn'):
            raise SubscriptionError('unauthorized', '请先在工作台登录账号。', status_code=401)
        owner = sub.payment_owner()
        if state.get('owner') and state['owner'] != owner:
            raise SubscriptionError('unauthorized', '账号已切换，请使用发起识别的工作台账号继续查询。', status_code=401)
        return owner

    async def enough(self, sub, quoted):
        try:
            amount = Decimal(str(quoted.get('pointsAmount')))
            balance = Decimal(str((await sub.balance()).get('available')))
            if not amount.is_finite() or amount < 0 or not balance.is_finite(): raise ValueError()
        except (ValueError, InvalidOperation, TypeError):
            raise SubscriptionError('upstream_unavailable', '无法确认本次识别报价或可用积分，请稍后重试。', status_code=502)
        if balance < amount:
            raise SubscriptionError('insufficient_points', '工作台积分不足，请补充积分后重试。', status_code=402)
        return str(amount)

    async def handle(self, editing, tid, token, *, start=False):
        task = editing.verify_task(tid, token)
        from .runtime import STANDALONE
        if STANDALONE:
            return {'status': 'needs_word_timing', 'errorCode': 'word_timing_unavailable', 'message': '独立版千问目前仅支持文案提取，尚未接入逐词时间对齐。请使用拆解文案，不会自动调用平台转写。'}
        directory = editing.task_dir(tid) / 'analysis' / 'speech'
        path = directory / 'state.json'; key = str(path.resolve())
        async with self.locks.setdefault(key, asyncio.Lock()):
            state = read(path); sub = self.factory(); owner = self.identity(sub, state)
            if not state and not start: return {'status': 'not_started'}
            if not state:
                data = editing.read(); source = data['sources'].get(task['sourceId'])
                if not source or source['scriptId'] != task['scriptId']:
                    raise SubscriptionError('unsupported_input', '任务原视频不可用。', status_code=400)
                source_path = (editing.root / 'media' / source['file']).resolve()
                if not source_path.is_relative_to((editing.root / 'media').resolve()) or not source_path.is_file():
                    raise SubscriptionError('unsupported_input', '任务原视频不存在。', status_code=400)
                # Free preflight. Exact server-verified duration is quoted again before submission.
                client = sub.bound_business_client(owner)
                quoted = await workbench.quote(client, workbench.SPEC_AUDIO_TRANSCRIPTION, workbench.transcription_quantity(source['duration']))
                estimate = await self.enough(sub, quoted); self.identity(sub, {'owner': owner})
                state = {'owner': owner, 'source': str(source_path), 'sourceId': source['id'],
                         'status': 'running', 'stage': 'extracting', 'idempotencyKey': uuid.uuid4().hex,
                         'estimatedPoints': estimate, 'localTaskId': tid, 'accountId': editing.context.account_id,
                         'scriptId': task['scriptId']}
                save(path, state)
            if state.get('status') in ('blocked', 'needs_word_timing') and start:
                state.update(status='running', errorCode='', message=''); save(path, state)
            if state.get('status') in ('running', 'pending') and key not in self.running:
                self.running[key] = asyncio.create_task(self.execute(path, owner))
                self.running[key].add_done_callback(lambda _f: self.running.pop(key, None))
            return self.public(state)

    async def execute(self, path, owner):
        state = read(path); sub = self.factory(); directory = path.parent
        def persist(**values):
            state.update(values); save(path, state)
        def check(): self.identity(sub, {'owner': owner})
        try:
            check(); client = sub.bound_business_client(owner)
            if not state.get('platformTaskId'):
                if not state.get('uploadId'):
                    audio = directory / 'audio.mp3'
                    await asyncio.to_thread(extract_mp3, Path(state['source']), audio)
                    check(); persist(stage='uploading')
                    # Bound service proxy ensures upload uses this identity even after account switch.
                    class Bound:
                        def business_client(inner):
                            check(); return client
                    upload = await workbench.upload_audio(Bound(), audio)
                    check(); persist(uploadId=upload['uploadId'], durationSeconds=upload['durationSeconds'])
                if not state.get('submitStarted'):
                    check(); quoted = await workbench.quote(client, workbench.SPEC_AUDIO_TRANSCRIPTION, workbench.transcription_quantity(state['durationSeconds']))
                    amount = await self.enough(sub, quoted); check()
                    if not quoted.get('quoteId'): raise SubscriptionError('upstream_unavailable')
                    # Persist the exact immutable submission BEFORE touching the paid endpoint.
                    persist(stage='submitting', estimatedPoints=amount, submitStarted=True,
                            submitBody={'quote_id': quoted['quoteId'], 'upload_id': state['uploadId'],
                                'max_charge_points': amount, 'local_task_id': state['localTaskId'],
                                'business_context': {'feature': 'video_editing', 'action': 'transcribe_audio',
                                    'accountId': state['accountId'], 'scriptId': state['scriptId']},
                                'idempotency_key': state['idempotencyKey']})
                check()
                created = await client.audio_transcription(**state['submitBody'])
                platform_id = workbench.task_id_of(created)
                if not platform_id: raise SubscriptionError('upstream_unavailable')
                persist(platformTaskId=platform_id, stage='recognizing', status='running')
            for _ in range(600):
                check(); view = await client.task(state['platformTaskId']); check()
                if view.get('status') == 'succeeded': break
                if view.get('status') in ('failed', 'canceled', 'cancelled', 'expired'):
                    persist(status='failed', stage='failed', errorCode='transcription_failed',
                            message='语音识别未完成，请查看工作台任务记录；本接口不会自动重复扣费。', chargedPoints=view.get('chargedPoints', '0'))
                    return
                await asyncio.sleep(2)
            else:
                persist(status='pending', message='识别仍在处理，继续查询此任务即可，不会重新扣费。'); return
            check(); raw = await client.task_result(state['platformTaskId']); check()
            result = raw.get('result') or {}
            duration = float(result.get('durationSeconds') or state.get('durationSeconds') or 0)
            words = result.get('words') or []
            valid = []
            for item in words:
                if not isinstance(item, dict) or not isinstance(item.get('word'), str) or not item['word'].strip(): continue
                a, b = item.get('start'), item.get('end')
                if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) for v in (a,b)): continue
                if not (0 <= a < b <= duration + .1): continue
                valid.append(item)
            valid.sort(key=lambda w: (w['start'], w['end']))
            result_file = directory / 'transcript.json'; save(result_file, result)
            words_file = directory / 'word-timestamps.json'
            save(words_file, {'source':'workbench_asr', 'unit':'seconds', 'text':result.get('text',''),
                             'word_segments':valid, 'segments':result.get('segments',[]), 'durationSeconds':duration,
                             'invalidWordCount':len(words)-len(valid), 'interpolated':False})
            persist(status='succeeded' if valid else 'needs_word_timing', stage='complete',
                    errorCode='' if valid else 'word_timestamps_unavailable',
                    message='识别完成。' if valid else '识别完成，但服务未返回真实逐词时间戳；已保存句段，不自动重扣积分。',
                    wordCount=len(valid), durationSeconds=duration, resultPath=str(result_file),
                    wordTimestampsPath=str(words_file), chargedPoints=raw.get('chargedPoints', view.get('chargedPoints')))
        except asyncio.CancelledError:
            persist(status='pending', message='工作台重启或任务暂停，恢复后查询同一任务。'); raise
        except SubscriptionError as exc:
            code=exc.code
            retryable=code not in ('insufficient_points','unauthorized','account_disabled','session_revoked','platform_mode_required')
            persist(status='pending' if retryable else 'blocked', errorCode=code,
                    message=exc.message, httpStatus=exc.status_code)
        except AudioPreparationError as exc:
            persist(status='blocked', errorCode=exc.code, message=exc.message)
        except Exception:
            persist(status='pending', errorCode='transcription_unavailable', message='识别暂时不可用，请查询原任务；不会自动创建新的扣费任务。')

    async def stop(self):
        tasks=list(self.running.values())
        for task in tasks: task.cancel()
        if tasks: await asyncio.gather(*tasks, return_exceptions=True)
