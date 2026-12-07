import asyncio
import base64
import io
import json
from unittest.mock import patch
import httpx
import pytest
from PIL import Image
from app import main
from app.plugins.credentials import InMemoryCredentialStore
from app.standalone.config import ProviderConfigStore
from app.standalone.clients import DirectProviders, ProviderError
from app.standalone.images import StandaloneImageClient, MODEL_ID
from app.creation_image import CreationImageError


def png():
    result = io.BytesIO()
    Image.new('RGB', (32, 32), 'blue').save(result, format='PNG')
    return result.getvalue()


def setup(tmp_path, handler):
    store = ProviderConfigStore(tmp_path/'config', InMemoryCredentialStore())
    store.save('volcengine', {}, 'test-key')
    providers = DirectProviders(store, httpx.MockTransport(handler))
    return providers, StandaloneImageClient(providers, tmp_path)


def test_cover_both_ratios_references_recovery_and_download(tmp_path):
    calls=[]
    def respond(request):
        assert str(request.url)=='https://ark.cn-beijing.volces.com/api/v3/images/generations'
        body=json.loads(request.content);calls.append(body)
        assert body['model']==MODEL_ID
        assert 'sequential_image_generation' not in body
        assert body['response_format']=='b64_json'
        assert body['image'][0].startswith('data:image/png;base64,')
        return httpx.Response(200,json={'data':[{'b64_json':base64.b64encode(png()).decode()}]})
    providers,client=setup(tmp_path,respond)
    ref=tmp_path/'ref.png';ref.write_bytes(png())
    async def run():
        reference=await client.upload_reference(ref)
        tasks=await client.submit('封面', ['3:4','4:3'],reference_upload_ids=[reference])
        assert not calls
        for ratio,task in tasks.items():
            assert (await client.await_task(task,ratio))['images'][0]['ok']
            restarted=StandaloneImageClient(providers,tmp_path)
            await restarted.await_task(task,ratio)
            await restarted.download(task,0,tmp_path/(ratio.replace(':','x')+'.png'))
        assert len(calls)==2
        assert {x['size'] for x in calls}=={'1536x2048','2048x1536'}
        assert all('test-key' not in p.read_text() for p in (tmp_path/'image-jobs').glob('*.json'))
    asyncio.run(run())


def test_image_test_actually_generates_and_records_revision(tmp_path):
    providers,_=setup(tmp_path,lambda _:httpx.Response(200,json={'data':[{'b64_json':base64.b64encode(png()).decode()}]}))
    assert asyncio.run(providers.verify('image'))['providers']['volcengine']['status']=='ok'


def test_invalid_image_never_verified(tmp_path):
    providers,_=setup(tmp_path,lambda _:httpx.Response(200,json={'data':[]}))
    with pytest.raises(ProviderError):asyncio.run(providers.verify('image'))
    assert providers.store.view()['providers']['volcengine']['status']=='error'


def test_interrupted_submission_not_replayed(tmp_path):
    calls=[]
    def respond(request):
        calls.append(request)
        raise httpx.ReadTimeout('private upstream message')
    _,client=setup(tmp_path,respond)
    async def run():
        task=(await client.submit('封面',['3:4']))['3:4']
        for _ in range(2):
            with pytest.raises(CreationImageError):await client.await_task(task,'3:4')
        assert len(calls)==1
    asyncio.run(run())


def test_main_factory_uses_direct_adapter(tmp_path):
    providers,_=setup(tmp_path,lambda _:httpx.Response(500))
    with patch.object(main,'STANDALONE',True),patch.object(main,'direct_providers',providers,create=True),patch.object(main,'DATA_ROOT',tmp_path):
        assert isinstance(main._creation_image_client(),StandaloneImageClient)


def test_persisted_cover_workflow_reaches_local_assets(tmp_path):
    from app.workspace import WorkspaceStore
    from app.settings import AppSettings
    providers,client=setup(tmp_path,lambda _:httpx.Response(200,json={'data':[{'b64_json':base64.b64encode(png()).decode()}]}))
    store=WorkspaceStore(tmp_path/'workspace',tmp_path/'downloads')
    account=store.create_account('测试','both')
    sid=store.create_blank_script(account['id'],'封面直连')['id']
    store.start_cover_generation(sid,'job',['3:4','4:3'])
    with patch.object(main,'workspace_store',store),patch.object(main,'DOWNLOAD_DIR',tmp_path/'downloads'),patch.object(main,'_creation_image_client',return_value=client),patch.object(main,'_refresh_publish_assets_after_cover_completion'):
        asyncio.run(main.run_persisted_cover_generation(sid,'job','封面',[],AppSettings()))
    assert [x['status'] for x in store.get_cover_generation(sid,'job')['aspects']]==['success','success']
    assert len(list((tmp_path/'downloads'/'covers').rglob('*.png')))==2
