import asyncio
from contextlib import asynccontextmanager
import tempfile
from pathlib import Path
from fastapi import APIRouter, UploadFile, File, Request, HTTPException
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool
from .service import MAX_VIDEO


def build_router(context, service):
    router=APIRouter(); mutation=None

    @asynccontextmanager
    async def serialized():
        nonlocal mutation
        if mutation is None: mutation=asyncio.Lock()
        async with mutation:
            yield

    def notify(sid):
        # Older hosts retain low-frequency polling; notification must never fail a return.
        callback=getattr(context,'notify_script_changed',None)
        if callback: callback(sid)

    async def notify_return(result, before):
        callback=getattr(context,'notify_return',None)
        if callback:
            notice=await call(service.take_return_notice,result,before)
            if isinstance(notice,dict): callback(result['scriptId'],notice)

    def fail(exc):
        return HTTPException(getattr(exc,'status',400), detail={'code':getattr(exc,'code','ai_edit_invalid'),'message':str(exc)})

    async def call(fn,*args):
        try: return await run_in_threadpool(fn,*args)
        except (ValueError,OSError) as exc: raise fail(exc) from None

    async def receive_file(file, consume):
        temp=None
        try:
            with tempfile.NamedTemporaryFile(dir=service.root,suffix='.upload',delete=False) as stream:
                temp=Path(stream.name); size=0
                while chunk:=await file.read(1024*1024):
                    size+=len(chunk)
                    if size>MAX_VIDEO: raise ValueError('视频不能超过 1 GB。')
                    await run_in_threadpool(stream.write,chunk)
                if size==0: raise ValueError('视频文件为空。')
            return await consume(temp)
        except (ValueError,OSError) as exc: raise fail(exc) from None
        finally:
            await file.close()
            if temp: temp.unlink(missing_ok=True)

    @router.get('/scripts/{sid}')
    async def state(sid:str): return await call(service.state,sid)

    @router.put('/scripts/{sid}/draft')
    async def draft(sid:str,request:Request):
        payload=await request.json()
        if not isinstance(payload,dict): raise fail(ValueError('草稿格式错误。'))
        async with serialized():
            result=await call(service.save_draft,sid,payload)
            notify(sid)
            return result

    @router.post('/scripts/{sid}/source')
    async def source(sid:str,file:UploadFile=File(...)):
        await call(service.script,sid); await call(service.active)
        async with serialized():
            return await receive_file(file,lambda temp:call(service.add_source,sid,temp,file.filename or 'video'))

    @router.post('/skills')
    async def skill(file:UploadFile=File(...)):
        try:
            raw=await file.read(24*1024*1024+1)
            async with serialized(): return await call(service.import_skill,file.filename or '',raw)
        finally: await file.close()

    @router.delete('/skills/{skill_id}')
    async def delete_skill(skill_id:str):
        async with serialized(): return await call(service.delete_skill,skill_id)

    @router.get('/environment')
    async def environment(): return await call(context.service('assistant')().environment)

    @router.post('/scripts/{sid}/tasks')
    async def create(sid:str,request:Request):
        # Loopback only, derive actual listening port; never trust a supplied callback URL.
        if not request.client or request.client.host not in ('127.0.0.1','::1','testclient'):
            raise HTTPException(403,detail={'message':'请在运行工作台的本机发起剪辑。'})
        port=request.scope.get('server',('127.0.0.1',18427))[1]
        endpoint=f'http://127.0.0.1:{port}/api/plugins/ai-edit'
        async with serialized():
            result=await call(service.create_task,sid,endpoint)
            notify(sid)
            return result

    @router.post('/tasks/{tid}/retry')
    async def retry(tid:str):
        async with serialized():
            result=await call(service.launch,tid)
            notify(result['scriptId'])
            return result

    @router.post('/tasks/{tid}/open-agent')
    async def open_agent(tid:str,request:Request):
        if not request.client or request.client.host not in ('127.0.0.1','::1','testclient'):
            raise HTTPException(403,detail={'message':'请在工作台本机打开助手。'})
        payload=await request.json()
        if not isinstance(payload,dict) or not isinstance(payload.get('scriptId'),str):
            raise fail(ValueError('缺少当前脚本信息。'))
        async with serialized(): return await call(service.open_agent,tid,payload['scriptId'])

    @router.post('/tasks/{tid}/refill-agent')
    async def refill_agent(tid:str,request:Request):
        if not request.client or request.client.host not in ('127.0.0.1','::1','testclient'):
            raise HTTPException(403,detail={'message':'请在工作台本机打开助手。'})
        payload=await request.json()
        if not isinstance(payload,dict) or not isinstance(payload.get('scriptId'),str):
            raise fail(ValueError('缺少当前脚本信息。'))
        async with serialized():
            result=await call(service.refill_agent,tid,payload['scriptId'])
            notify(payload['scriptId'])
            return result

    @router.post('/tasks/{tid}/return')
    async def returned(tid:str,request:Request,file:UploadFile=File(...)):
        token=request.headers.get('x-video-return-token','')
        await call(service.verify_task,tid,token)
        async with serialized():
            before=(await call(service.read))['results']
            result=await receive_file(file,lambda temp:call(service.receive,tid,token,temp,file.filename or 'video.mp4'))
            adopted=await service.adopt(result)
            notify(result['scriptId'])
            await notify_return(adopted,before)
            return adopted

    @router.post('/results/{rid}/adopt')
    async def adopt(rid:str):
        await call(service.active)
        async with serialized():
            await call(service.result_file,rid)
            before=(await call(service.read))['results']
            result=(await call(service.read))['results'][rid]
            adopted=await service.adopt(result)
            notify(result['scriptId'])
            await notify_return(adopted,before)
            return adopted

    @router.get('/results/{rid}/file')
    async def result_file(rid:str):
        return FileResponse(await call(service.result_file,rid),headers={'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff'})
    return router
