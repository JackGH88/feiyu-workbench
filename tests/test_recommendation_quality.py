
from text_transport import make_text_client
import json
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock, patch
from app.text_service import TextClient, TextServiceError


class QualityTest(unittest.IsolatedAsyncioTestCase):
    async def recommend(self, works, selections, source='monitor'):
        entries = [dict(sourceWorkId=i, relevance=rel, reason='主题直接涉及制作流程，适合作为待验证选题。', angle='结合自己的流程记录', evidence='仅据标题和采集指标判断', reviewEvidence='暂无复盘支持', priority='primary', references=[], reviewReferences=[]) for i,rel in selections]
        response = Mock()
        response.json.return_value = {'choices':[{'message':{'content':json.dumps({'items':entries})}}]}
        client = make_text_client()
        with patch.object(client,'_post',AsyncMock(return_value=response)) as post:
            result = await getattr(client,'suggest_'+source+'_topics')({source+'Works':works,'businessPositioning':'短视频制作','targetAudience':'视频创作者'})
        return result, json.loads(post.call_args.kwargs['json']['messages'][1]['content'])

    async def test_weak_topic_removed_even_with_high_engagement_and_no_padding(self):
        for source in ('monitor','radar'):
            result,_ = await self.recommend([{'id':'job','title':'找工作','metrics':{'likes':10000}}, {'id':'ai','title':'视频制作','metrics':{'likes':57}}], [('job','weak'),('ai','direct')],source)
            self.assertEqual([x['sourceWorkId'] for x in result],['ai'])

    async def test_direct_relevance_first_and_uncertain_data_cannot_be_primary(self):
        works=[{'id':'adj','title':'附近主题','metrics':{'likes':10000}}, {'id':'missing','title':'直接相关','metrics':{}}, {'id':'zero','title':'直接相关','metrics':{'likes':0,'comments':0}}]
        result,_=await self.recommend(works,[('adj','adjacent'),('zero','direct'),('missing','direct')])
        self.assertEqual([x['sourceWorkId'] for x in result],['missing','zero','adj'])
        self.assertTrue(all(x['priority']!='primary' for x in result))

    async def test_payload_uses_snapshot_age_not_now_and_never_invents_zero(self):
        works=[{'id':'x','title':'视频制作','publishedAt':'2026-10-01T00:00:00Z','statsUpdatedAt':'2026-10-01T01:00:00Z','metrics':{'likes':0,'comments':None}}]
        _,sent=await self.recommend(works,[('x','direct')])
        signal=sent['monitorWorks'][0]['performance']
        self.assertEqual(signal['ageAtCollectionHours'],1)
        self.assertEqual(signal['missingMetrics'],['comments','collects','shares'])
        self.assertEqual(signal['stage'],'early')
        self.assertNotEqual(signal['engagement'],'zero')

    async def test_relative_performance_same_author_comparable_age_only(self):
        works=[{'id':str(i),'title':'视频制作','bloggerId':'a','publishedAt':'2026-10-01T00:00:00Z','statsUpdatedAt':'2026-10-03T00:00:00Z','metrics':{'likes':v,'comments':1,'collects':1,'shares':1}} for i,v in enumerate([100,10,10,10])]
        works += [{'id':'foreign','title':'视频制作','bloggerId':'b','metrics':{'likes':999999}}]
        _,sent=await self.recommend(works,[('0','direct')])
        signal=sent['monitorWorks'][0]['performance']
        self.assertEqual(signal['peerSampleCount'],3)
        self.assertEqual(signal['relativeLikes'],10)
        self.assertIsNone(sent['monitorWorks'][-1]['performance']['relativeLikes'])

    async def test_all_weak_results_are_valid_empty(self):
        result,_ = await self.recommend([{'id':'x','title':'求职'}],[('x','weak')])
        self.assertEqual(result,[])
        with self.assertRaises(TextServiceError):
            await self.recommend([{'id':'x','title':'求职'}],[('x','invented')])

    async def test_fresh_mature_positive_data_can_support_primary(self):
        from datetime import timedelta
        now=datetime.now(timezone.utc)
        works=[{'id':'x','title':'视频制作','publishedAt':(now-timedelta(days=2)).isoformat(),'statsUpdatedAt':now.isoformat(),'metrics':{'likes':100,'comments':3,'collects':8,'shares':2}}]
        result,_=await self.recommend(works,[('x','direct')])
        self.assertEqual(result[0]['priority'],'primary')
        works[0]['metrics']={key:0 for key in ('likes','comments','collects','shares')}
        result,_=await self.recommend(works,[('x','direct')])
        self.assertEqual(result[0]['priority'],'backup')
        self.assertIn('尚无互动表现支持',result[0]['evidence'])

    def test_stores_supply_real_collection_time_and_author_identity(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from app.monitor import MonitorStore
        from app.radar import RadarStore
        for cls in (MonitorStore,RadarStore):
            with TemporaryDirectory() as temp:
                store=cls(Path(temp)); data=store._read()
                data['works']={'x':{'id':'x','title':'视频制作','bloggerId':'b','authorId':'b','statsUpdatedAt':'2026-10-12T00:00:00Z','sources':{'k':{}}}}
                if cls is MonitorStore:
                    data['bloggers']={'b':{'id':'b','follows':{'a':{}}}}
                    data['accounts']={'a':{'follows':{'b':{}}}}
                else:
                    data['keywords']={'k':{'accountId':'a'}}
                store._write(data)
                works=store.recommendation_works('a')
                self.assertEqual(works[0]['statsUpdatedAt'],'2026-10-12T00:00:00Z')
                self.assertEqual(works[0].get('bloggerId') or works[0].get('authorId'),'b')
