import asyncio
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from app.radar import RadarStore, within_window, plan_collection
from app.creation_data import PlatformDataError

NOW = datetime(2026, 10, 6, 2, 37, tzinfo=timezone.utc)

class RepairStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = RadarStore(Path(self.tmp.name))
        self.key = self.store.add_keyword('a', 'AI')['id']

    def row(self, id='1', **extra):
        return {'id': id, 'publishedAt': (NOW-timedelta(hours=1)).isoformat(), 'title': 'AI作品', 'lowFans': True, 'metrics': {'likes': 10, 'comments': 2}, **extra}

    def test_future_dates_and_daily_page_limit(self):
        self.assertFalse(within_window(NOW+timedelta(hours=1), 'day', now=NOW))
        self.assertEqual(plan_collection({'collection': {'lastSuccessAt': NOW.isoformat()}}, now=NOW)['pages'], 3)

    def test_lowfans_rejects_wrong_tag_old_missing_and_future_dates(self):
        rows=[self.row(), self.row('2',lowFans=False),self.row('3',publishedAt=''),self.row('4',publishedAt=(NOW-timedelta(days=8)).isoformat()),self.row('5',publishedAt=(NOW+timedelta(hours=1)).isoformat())]
        r=self.store.upsert_works(self.key, rows, source='lowfans', collected_at=NOW.isoformat(),now=NOW)
        self.assertEqual(r['added'],1)
        self.assertEqual(r['invalidTag'],1)
        self.assertEqual(r['skipped'],3)

    def test_search_and_lowfans_survive_and_metrics_not_erased(self):
        self.store.upsert_works(self.key,[self.row()],source='search',collected_at=NOW.isoformat(),now=NOW)
        self.store.upsert_works(self.key,[self.row(metrics={'likes':12,'comments':None})],source='lowfans',collected_at=NOW.isoformat(),now=NOW)
        self.assertEqual(self.store.list_works('a',tab='latest',day='all')['total'],1)
        self.assertEqual(self.store.list_works('a',tab='lowfans',day='all')['total'],1)
        self.assertEqual(self.store._read()['works']['1']['metrics']['comments'],2)

    def test_new_keyword_association_is_not_a_new_video(self):
        b=self.store.add_keyword('a','AI工具')['id']
        self.store.upsert_works(self.key,[self.row()],source='search',collected_at=NOW.isoformat(),now=NOW)
        r=self.store.upsert_works(b,[self.row()],source='search',collected_at=NOW.isoformat(),now=NOW)
        self.assertEqual((r['added'],r['linked'],r['updated']),(0,1,1))

class RepairCollectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_old_first_page_continues_latest_filters_and_failure_keeps_page(self):
        import app.main as main
        calls=[]; stored=[]
        class Client:
            async def query(self, capability, params, cursor=None):
                calls.append((params,cursor))
                if len(calls)==3: raise PlatformDataError('upstream_unavailable','失败')
                t=NOW-timedelta(days=3) if len(calls)==1 else NOW
                return {'taskId':f'T-{len(calls)}','chargedPoints':'1.4','page':{'items':[{'id':str(len(calls)),'createTime':t.timestamp(),'desc':'AI'}], 'hasMore':True,'cursor':str(len(calls))}}
        async def on_page(rows,result): stored.extend(rows)
        r=await main._radar_search_works('AI',window='day',pages=3,data=Client(),on_page=on_page)
        self.assertEqual(len(stored),2)
        self.assertEqual(r['pages'],2)
        self.assertEqual(r['stopReason'],'request_failed')
        self.assertEqual(calls[0][0]['sort_type'],'2')
        self.assertEqual(calls[0][0]['publish_time'],'7')
        self.assertEqual(calls[0][0]['content_type'],'0')

    async def test_duplicate_page_stops_and_never_exceeds_three(self):
        import app.main as main
        class Client:
            calls=0
            async def query(self,*args,**kwargs):
                self.calls+=1
                return {'page':{'items':[{'id':'1','createTime':NOW.timestamp()}], 'hasMore':True,'cursor':str(self.calls)}}
        c=Client(); r=await main._radar_search_works('AI',window='week',pages=99,data=c)
        self.assertEqual(c.calls,2)
        self.assertEqual(r['stopReason'],'repeated_page')

class QuarantineTests(RepairStoreTests):
    def test_quarantine_idempotent_preserves_search_saved_and_restore_newer_data(self):
        from app.radar_repair import isolate_sources, restore_sources
        self.store.upsert_works(self.key,[self.row()],source='search',collected_at=NOW.isoformat(),now=NOW)
        self.store.upsert_works(self.key,[self.row()],source='lowfans',collected_at=NOW.isoformat(),now=NOW)
        before=self.store._read()
        candidates=[{'workId':'1','keywordId':self.key,'lastSeenAt':NOW.isoformat(),'taskId':'T-old'}]
        report=isolate_sources(self.store,candidates,'batch-1')
        self.assertEqual(report['isolated'],1)
        self.assertEqual(isolate_sources(self.store,candidates,'batch-1')['isolated'],0)
        self.assertEqual(self.store.list_works('a',tab='latest',day='all')['total'],1)
        self.assertEqual(self.store.list_works('a',tab='lowfans',day='all')['total'],0)
        self.assertEqual(restore_sources(self.store,'batch-1')['restored'],1)
        isolate_sources(self.store,candidates,'batch-2')
        newer=(NOW+timedelta(minutes=1)).isoformat()
        self.store.upsert_works(self.key,[self.row()],source='lowfans',collected_at=newer,now=NOW)
        self.assertEqual(restore_sources(self.store,'batch-2')['restored'],0)

    def test_isolated_only_source_not_ai_candidate_and_saved_remains_accessible(self):
        from app.radar_repair import isolate_sources
        self.store.upsert_works(self.key,[self.row()],source='lowfans',collected_at=NOW.isoformat(),now=NOW)
        data=self.store._read();data['accounts']['a']={'actions':{'1':{'saved':True}}};self.store._write(data)
        isolate_sources(self.store,[{'workId':'1','keywordId':self.key,'lastSeenAt':NOW.isoformat()}],'batch')
        self.assertEqual(self.store.recommendation_works('a'),[])
        self.assertEqual(self.store.list_works('a',tab='lowfans',day='all',work_filter='saved')['total'],1)
        self.assertEqual(self.store.list_works('a',tab='lowfans',day='all',work_filter='saved',keyword_id=self.key)['total'],1)
        self.assertIn('1',self.store._read()['works'])

class LabelTests(unittest.TestCase):
    def test_boolean_and_numeric_lowfans_labels(self):
        from app.radar import normalize_low_fans_work
        for raw,expected in [(True,True),(False,False),(1,True),(0,False),('1',True),('0',False)]:
            self.assertEqual(normalize_low_fans_work({'itemId':'x','isLowFansButHot':raw})['lowFans'],expected)

class EvidenceViewTests(RepairStoreTests):
    def test_isolated_lowfans_does_not_label_remaining_search_as_lowfans(self):
        from app.radar_repair import isolate_sources
        self.store.upsert_works(self.key,[self.row(lowFans=False)],source='search',collected_at=NOW.isoformat(),now=NOW)
        self.store.upsert_works(self.key,[self.row()],source='lowfans',collected_at=NOW.isoformat(),now=NOW)
        isolate_sources(self.store,[{'workId':'1','keywordId':self.key,'lastSeenAt':NOW.isoformat()}],'batch')
        view=self.store.list_works('a',day='all')['items'][0]
        self.assertFalse(view['lowFans'])
