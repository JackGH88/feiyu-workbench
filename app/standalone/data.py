"""本机 TikHub 七类数据能力，保持现有采集页面的 page 契约。"""
import base64
import hashlib
import json
from urllib.parse import urlencode
from app.creation_data import PlatformDataError
from .clients import ProviderError
from .data_normalize import normalize

BASE = 'https://api.tikhub.io'
ENDPOINTS = {
 'profile': ('GET','/api/v1/douyin/app/v3/handler_user_profile'),
 'posts': ('GET','/api/v1/douyin/app/v3/fetch_user_post_videos'),
 'video': ('GET','/api/v1/douyin/app/v3/fetch_one_video'),
 'search': ('POST','/api/v1/douyin/search/fetch_video_search_v2'),
 'low_fans': ('POST','/api/v1/douyin/search/fetch_video_search_v3'),
 'trends': ('POST','/api/v1/douyin/billboard/fetch_hot_total_high_search_list'),
 'suggestions': ('POST','/api/v1/douyin/search/fetch_search_suggest'),
}

class StandaloneDataClient:
    def __init__(self, providers):
        self.providers=providers
        self.business_context={}

    async def query(self, capability, params=None, *, cursor=None):
        if capability not in ENDPOINTS:
            raise PlatformDataError('unsupported_input','不支持的数据能力。')
        params=dict(params or {})
        binding=hashlib.sha256(json.dumps([capability,params],sort_keys=True).encode()).hexdigest()
        if cursor:
            try:
                token=json.loads(base64.urlsafe_b64decode(cursor))
                if token['binding']!=binding:raise ValueError()
                extra=token['cursor']
                if capability=='posts':params['max_cursor']=extra
                elif capability=='search':
                    if not isinstance(extra,dict) or set(extra)-{'cursor','search_id','backtrace'}:raise ValueError()
                    params.update(extra)
            except (ValueError,KeyError,TypeError):
                raise PlatformDataError('invalid_cursor','分页条件已变化，请重新查询。') from None
        if capability=='posts':params.setdefault('max_cursor',0)
        if capability=='search':params={'cursor':0,'search_id':'','backtrace':'','filter_duration':'0','content_type':'1',**params}
        if capability=='low_fans':params={'query':params.get('keyword',''),'date_type':7,'label_type':1,'duration_type':0}
        method,path=ENDPOINTS[capability]
        try:
            _,_,key,_=await self.providers.resolve('data')
            url=BASE+path+('?' + urlencode(params) if method=='GET' else '')
            raw=await self.providers.request(method,url,key,params if method=='POST' else None)
            if raw.get('code') not in (None,200):raise ProviderError('upstream')
            page=normalize(capability,raw.get('data',raw))
            if page.pop('_invalid',False):raise ProviderError('upstream')
            upstream=page.pop('_upstreamCursor',None)
            page['cursor']=base64.urlsafe_b64encode(json.dumps({'binding':binding,'cursor':upstream}).encode()).decode() if page.get('hasMore') and upstream is not None else ''
            if not page['cursor']:page['hasMore']=False
            return {'page':page,'taskId':'','chargedPoints':'','frozenPoints':'','billingMode':'provider'}
        except ProviderError as exc:
            raise PlatformDataError(exc.code,exc.message,status_code=exc.status_code) from None
