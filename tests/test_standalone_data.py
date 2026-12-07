import asyncio,json
from unittest.mock import patch
import httpx,pytest
from app.standalone.config import ProviderConfigStore
from app.plugins.credentials import InMemoryCredentialStore
from app.standalone.clients import DirectProviders
from app.standalone.data import StandaloneDataClient
from app.creation_data import PlatformDataError


def test_search_pages_normalized_and_bound(tmp_path):
    store=ProviderConfigStore(tmp_path,InMemoryCredentialStore());store.save('tikhub',{},'test-key')
    calls=[]
    def respond(request):
        body=json.loads(request.content);calls.append(body)
        assert request.url.host=='api.tikhub.io'
        return httpx.Response(200,json={'code':200,'data':{'business_data':[{'data':{'aweme_info':{'aweme_id':'1','desc':'文案','author':{'nickname':'测试'},'statistics':{'digg_count':10}}}}],'business_config':{'has_more':True,'next_page':{'cursor':20,'search_id':'abc'}}}})
    client=StandaloneDataClient(DirectProviders(store,httpx.MockTransport(respond)))
    async def run():
        first=await client.query('search',{'keyword':'测试'})
        assert first['page']['items'][0]['statistics']['digg_count']==10
        assert first['page']['items'][0]['statistics']['comment_count'] is None
        await client.query('search',{'keyword':'测试'},cursor=first['page']['cursor'])
        assert calls[1]['cursor']==20
        with pytest.raises(PlatformDataError):await client.query('search',{'keyword':'另一个'},cursor=first['page']['cursor'])
        assert len(calls)==2
    asyncio.run(run())


def test_plugin_snapshot_survives_credential_change(tmp_path):
    store=ProviderConfigStore(tmp_path,InMemoryCredentialStore())
    store.save('heygen',{},'old-key');ref=store.pin_plugin_credentials()
    store.save('heygen',{},'new-key')
    assert json.loads(store.pinned_plugin_credentials(ref))['providers']['heygen']['apiKey']=='old-key'
    assert 'old-key' not in store.path.read_text()
    assert ref not in json.dumps(store.view())


def test_shared_provider_verification_is_capability_specific(tmp_path):
    store=ProviderConfigStore(tmp_path,InMemoryCredentialStore());store.save('heygen',{},'key')
    rev=store.view()['providers']['heygen']['revision']
    store.record_verification('heygen',rev,capability='digital',level='credential')
    assert 'voice' not in store.view()['providers']['heygen']['verifications']
    store.save('heygen',{},'new-key')
    assert store.view()['providers']['heygen']['verifications']=={}


def test_generation_result_bound_to_snapshot_revision(tmp_path):
    store=ProviderConfigStore(tmp_path,InMemoryCredentialStore());store.save('heygen',{},'key')
    ref=store.pin_plugin_credentials()
    assert store.record_plugin_generation(ref,'heygen','digital')
    assert store.view()['providers']['heygen']['verifications']['digital']['level']=='generation'
    store.save('heygen',{},'new-key')
    assert not store.record_plugin_generation(ref,'heygen','voice')
    assert store.view()['providers']['heygen']['verifications']=={}
