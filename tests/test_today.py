import copy
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from brain_today import TAIPEI, TodayCards


class TodayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.now = datetime(2030, 5, 14, 12, tzinfo=TAIPEI).timestamp()
        self.view = TodayCards(self.root, lambda: self.now)
        self.base = {'title': '示範工作', 'status': 'in_progress', 'result': '樣本已保存', 'next_action': '核對樣本',
                     'updated_at': self.now - 60, 'agenda': {'date': '2030-05-14', 'rank': 1, 'reason': '本人安排'},
                     'thread': 'thread-a', 'session': 'session-a'}
        self.sessions = [{'id': 'session-a', 'codexThreadID': 'thread-a', 'directory': '/same'},
                         {'id': 'session-b', 'codexThreadID': 'thread-b', 'directory': '/same'}]
    def tearDown(self): self.temp.cleanup()
    def write(self, name='one', **fields):
        path = self.root / ('projects/demo/work-items/' + name + '.json')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({**self.base, **fields}), encoding='utf-8')
        return path
    def snapshot(self, records=()): return self.view.snapshot(self.sessions, records)
    def test_early_epoch_clock_is_supported_on_windows(self):
        self.write()
        self.now=1000
        self.assertRegex(self.snapshot()['date'], r'^19[67]\d-\d{2}-\d{2}$')
    def test_transition_and_completion_use_card_not_worker_text(self):
        self.write(result='已完成，請核准。')
        self.assertEqual(len(self.snapshot()['groups']['in_progress']), 1)
        self.write(waiting_on_user={'action': '核對樣本', 'source_at': self.now - 60, 'release_condition': '確認樣本'})
        self.assertEqual(len(self.snapshot()['groups']['needs_user']), 1)
        self.write(status='completed', completed_at=self.now, waiting_on_user={'action': '舊問題'})
        data=self.snapshot();self.assertEqual(len(data['groups']['completed']), 1);self.assertFalse(data['groups']['needs_user'])
        self.assertEqual(data['groups']['completed'][0]['releaseCondition'], '')
    def test_day_change_retains_unfinished_without_scheduling_tomorrow(self):
        self.write();self.write('done', status='completed', completed_at=self.now)
        self.now += 86400
        data=self.snapshot()
        self.assertFalse(data['groups']['in_progress']);self.assertFalse(data['groups']['completed'])
        self.assertEqual(data['tracking']['other'][0]['note'], '尚未排入今天')
        self.assertEqual(data['counts'], {'overdue':0,'today':0, 'tracking':1, 'completed':0})
    def test_legacy_unselected_and_actual_completion_date(self):
        self.write(agenda={});self.write('old', status='completed', updated_at=self.now, completed_on='2030-05-13')
        self.write('done', status='completed', agenda={}, completed_on='2030-05-14')
        data=self.snapshot();self.assertEqual(data['notScheduled'],1);self.assertEqual(len(data['groups']['completed']),1)
        self.assertEqual(data['tracking']['other'][0]['title'], '示範工作')

    def test_every_effective_card_maps_once_without_project_or_thread_merging(self):
        self.write('priority', waiting_on_user={'action':'核對'})
        self.write('small', agenda={}, due_on='2030-05-15')
        self.write('external', status='waiting_external', agenda={}, waiting_on='窗口', remind_on='2030-05-17')
        self.write('weekly', status='recurring', agenda={}, remind_on='2030-05-16', schedule='每週一次')
        self.write('today_wait', status='waiting_external')
        self.write('done', status='completed', completed_on='2030-05-14', agenda={})
        data=self.snapshot()
        rows=[r for group in (*data['groups'].values(),*data['tracking'].values()) for r in group]
        ids=[r['id'] for r in rows]
        self.assertEqual(len(ids),6);self.assertEqual(len(set(ids)),6)
        self.assertEqual(set(ids),set(self.view.read()[0]))
        self.assertEqual(data['counts'],{'overdue':0,'today':2,'tracking':3,'completed':1})
        self.assertEqual(data['notScheduled'],3)
        self.assertEqual(len(data['deadlines']),1) # Reference only, not another card.
        self.assertEqual(data['tracking']['scheduled'][0]['waitingFor'],'窗口')
        self.assertEqual(data['tracking']['recurring'][0]['schedule'],'每週一次')

    def test_stopped_cancelled_merged_and_historical_completions_stay_excluded(self):
        for status in ('ended_by_user','engineering_closed_by_user','cancelled','canceled','stopped','merged','completed','completed_closed','research_completed','paused'):
            self.write(status, status=status, agenda={}, completed_on='2030-05-13', due_on='2030-05-14')
        self.write('excluded', agenda={}, tracking='excluded_until_user_reopens')
        self.write('tracking_stopped', tracking={'state':'stopped'})
        self.write('user_owned', tracking_owner='user')
        self.write('active_pause', status='paused', tracking='active', agenda={})
        self.write('completed_today', status='completed', completed_on='2030-05-14', tracking_owner='user')
        data=self.snapshot()
        self.assertEqual(data['counts'],{'overdue':0,'today':0,'tracking':1,'completed':1})
        self.assertFalse(data['deadlines'])
        self.assertTrue(data['tracking']['scheduled'][0]['id'].endswith('/active_pause.json'))

    def test_future_agenda_and_unselected_survive_day_change_without_writes(self):
        path=self.write('future', agenda={'date':'2030-05-16','rank':1})
        legacy=self.write('unscheduled', agenda={})
        original={p:p.read_bytes() for p in (path,legacy)}
        data=self.snapshot();self.assertEqual(data['counts']['tracking'],2)
        self.now+=86400
        data=self.snapshot();self.assertEqual(data['counts']['tracking'],2)
        self.assertEqual(data['counts']['today'],0)
        self.now+=86400
        data=self.snapshot();self.assertEqual(data['counts']['today'],1)
        self.assertEqual(data['counts']['tracking'],1)
        for p,raw in original.items():self.assertEqual(p.read_bytes(),raw)

    def test_unscheduled_reply_resolution_and_completion_remove_old_wait(self):
        self.write(agenda={}, work='work-a', waiting_on_user={'action':'舊催辦','source_at':self.now-60})
        record={'id':'work-a','coverage':'current','instruction':{'source':{'created':self.now}},'target':{}}
        row=self.snapshot([record])['tracking']['other'][0]
        self.assertEqual(row['waitingFor'],'');self.assertTrue(row['unconfirmed'])
        self.write(agenda={}, status='needs_user', waiting_on_user=None, result='已回覆')
        row=self.snapshot()['tracking']['other'][0];self.assertEqual(row['waitingFor'],'')
        self.assertEqual(row['result'],'已回覆')
        self.write(agenda={}, status='completed', completed_on='2030-05-14')
        data=self.snapshot();self.assertEqual(data['counts'],{'overdue':0,'today':0,'tracking':0,'completed':1})

    def test_unknown_tracking_data_and_status_are_visible_not_inferred(self):
        self.write(agenda={}, status='waiting_external_but_unknown', result='已完成，停止追蹤', tracking=['unexpected'])
        row=self.snapshot()['tracking']['other'][0]
        self.assertTrue(row['unconfirmed']);self.assertEqual(row['status'],'waiting_external_but_unknown')

    def test_weekly_policy_groups_without_changing_policy_or_scheduling(self):
        path=self.write(agenda={}, status='application_preparation_pending', notification_policy={'frequency':'weekly','weekdays':[0],'daily':False})
        raw=path.read_bytes();row=self.snapshot()['tracking']['recurring'][0]
        self.assertFalse(row['scheduledToday']);self.assertEqual(path.read_bytes(),raw)
        self.write('phase_done', agenda={}, status='published_104', next_action='依新需求接續')
        self.assertEqual(len(self.snapshot()['tracking']['other']),1)
    def test_due_date_remains_visible_without_auto_selection(self):
        self.write(agenda={}, due_on='2030-05-15', asana={'url':'https://app.asana.com/0/example/example','verified_on':'2030-05-14'})
        data=self.snapshot();self.assertEqual(len(data['deadlines']),1);self.assertFalse(data['groups']['in_progress'])

    def test_overdue_projects_once_in_deadline_order_and_keeps_agenda_and_blocker(self):
        canonical = self.write('no-agenda', agenda=None, status='pending', due_on='2030-05-12',
                               asana={'due_on':'2030-05-19'})
        self.write('agenda', due_at='2030-05-14T02:00:00Z',
                   agenda={'date':'2030-05-14','rank':1,'priority':'optional'})
        self.write('external', agenda={}, status='waiting_external', waiting_on='等待客戶放行',
                   asana={'due_at':'2030-05-13T20:30:00-07:00','due_on':'2030-05-14'})
        self.write('today-blocker', agenda={}, status='waiting_external', due_on='2030-05-14')
        self.write('future', agenda={}, due_on='2030-05-15')
        self.write('no-due', agenda={})
        before = canonical.read_bytes()

        data = self.snapshot()
        rows = data['groups']['overdue']
        self.assertEqual([Path(row['id']).stem for row in rows], ['no-agenda','agenda','external'])
        self.assertFalse(rows[0]['scheduledToday'])
        self.assertTrue(rows[1]['scheduledToday'])
        self.assertEqual((rows[1]['priority'], rows[1]['activity']), ('optional','in_progress'))
        self.assertEqual((rows[2]['activity'], rows[2]['waitingFor']), ('blocked','等待客戶放行'))
        self.assertEqual(data['groups']['waiting'][0]['priority'], 'important')
        self.assertEqual(data['counts'], {'overdue':3,'today':1,'tracking':2,'completed':0})
        ids = [row['id'] for group in (*data['groups'].values(), *data['tracking'].values()) for row in group]
        self.assertCountEqual(ids, self.view.read()[0].keys())
        self.assertEqual({Path(row['id']).stem for row in data['deadlines']}, {'today-blocker','future'})
        self.assertEqual(canonical.read_bytes(), before)

    def test_taipei_midnight_and_timed_deadline_boundaries(self):
        self.write('calendar', agenda={}, due_on='2030-05-13')
        self.write('timed', agenda={}, due_at='2030-05-13T16:03:00Z', due_on='2030-05-13')
        self.write('local-time', agenda={}, asana={'due_at':'2030-05-14T00:02:00'})
        self.write('today', agenda={}, status='waiting_external',
                   due_at='invalid', asana={'due_on':'2030-05-14'})
        self.now = datetime.fromisoformat('2030-05-13T15:59:59+00:00').timestamp()
        self.assertEqual(self.snapshot()['date'], '2030-05-13')
        self.assertFalse(self.snapshot()['groups']['overdue'])
        self.now += 1
        self.assertEqual(self.snapshot()['date'], '2030-05-14')
        self.assertEqual([Path(r['id']).stem for r in self.snapshot()['groups']['overdue']], ['calendar'])
        self.now += 179
        self.assertEqual([Path(r['id']).stem for r in self.snapshot()['groups']['overdue']], ['calendar','local-time'])
        self.now += 1
        data = self.snapshot()
        self.assertEqual([Path(r['id']).stem for r in data['groups']['overdue']], ['calendar','local-time','timed'])
        self.assertEqual(data['groups']['waiting'][0]['priority'], 'important')

    def test_inactive_or_superseded_deadlines_do_not_resurface(self):
        cases = {
            'done': {'status':'completed','completed_on':'2030-05-14'},
            'stopped': {'tracking':{'state':'stopped'}},
            'owner': {'tracking_owner':'user'},
            'reminder': {'remind_on':'2030-05-16'},
            'deferred': {'status':'deferred'},
            'future-agenda': {'agenda':{'date':'2030-05-16'}},
            'resolved': {'status':'needs_user','waiting_on_user':{'status':'answered','action':'舊催辦'}},
            'cleared': {'status':'needs_user','waiting_on_user':None},
            'expired': {'status':'needs_user','waiting_on_user':{'action':'舊催辦','expires_at':self.now}},
            'new-reply': {'work':'work-a','waiting_on_user':{'action':'舊催辦','source_at':self.now-60}},
        }
        for name, fields in cases.items():
            self.write(name, **{'agenda':{}, 'due_on':'2030-05-13', **fields})
        record = {'id':'work-a','coverage':'current','instruction':{'source':{'created':self.now}},'target':{}}
        data = self.snapshot([record])
        self.assertFalse(data['groups']['overdue'])
        self.assertFalse(data['deadlines'])
        self.assertEqual(data['counts'], {'overdue':0,'today':0,'tracking':7,'completed':1})
        self.assertFalse(any(row['waitingFor'] for row in data['tracking']['other']))
    def test_exact_thread_not_same_project_or_reused_session(self):
        self.write();self.write('two', thread='thread-b', session='session-b')
        targets=[r['target']['session'] for r in self.snapshot()['groups']['in_progress']]
        self.assertEqual(set(targets), {'session-a','session-b'})
        self.sessions[0]['codexThreadID']='replacement'
        self.assertIsNone(self.snapshot()['groups']['in_progress'][0]['target'])
    def test_closed_card_keeps_exact_reopen_job(self):
        self.write(job='old-exact-job')
        data=self.view.snapshot([], [], [{'id':'old-exact-job','canOpen':True}])
        self.assertEqual(data['groups']['in_progress'][0]['target'], {'job':'old-exact-job'})
    def test_invalid_json_retains_last_known_result(self):
        path=self.write();self.snapshot();path.write_text('{')
        data=self.snapshot();row=data['groups']['in_progress'][0]
        self.assertTrue(row['stale']);self.assertEqual(row['result'],'樣本已保存');self.assertEqual(len(data['errors']),1)
    def test_disconnected_source_never_means_complete(self):
        self.write(work='work-a')
        row=self.snapshot([{'id':'work-a','coverage':'unavailable','target':{}}])['groups']['in_progress'][0]
        self.assertTrue(row['stale']);self.assertEqual(row['status'],'in_progress')
    def test_new_reply_suppresses_old_action_without_claiming_resolution(self):
        self.write(work='work-a', waiting_on_user={'action':'請回覆','source_at':self.now-60})
        record={'id':'work-a','coverage':'current','instruction':{'source':{'created':self.now}},'target':{}}
        data=self.snapshot([record]);self.assertFalse(data['groups']['needs_user'])
        row=data['groups']['waiting'][0];self.assertTrue(row['unconfirmed']);self.assertEqual(row['waitingFor'],'')
    def test_unknown_status_not_classified_by_substring(self):
        self.write(status='completed_but_actually_unknown')
        row=self.snapshot()['groups']['waiting'][0];self.assertTrue(row['unconfirmed'])
    def test_untrusted_link_and_symlink(self):
        self.write(asana_url='javascript:alert(1)')
        self.assertEqual(self.snapshot()['groups']['in_progress'][0]['reference'],'')
        path=self.root/'projects/demo/work-items/link.json'
        try: path.symlink_to(self.root/'outside.json')
        except OSError: self.skipTest('Symlinks unavailable')
        (self.root/'outside.json').write_text(json.dumps(self.base))
        self.assertIn('projects/demo/work-items/link.json', self.snapshot()['errors'])
    def test_formal_summary_updates_original_without_marking_done_or_moving_schedule(self):
        path=self.write(work='work-a');before=json.loads(path.read_text())
        result=self.view.sync_summary({'id':'work-a'}, {'result':'已完成本輪','next':'核對交付','blocker':'請驗收'}, 'pending', [{'id':'event-new','source':{'created':self.now}}])
        after=json.loads(path.read_text());self.assertEqual(result['state'],'updated')
        self.assertEqual(after['status'],'in_progress');self.assertEqual(after['agenda'],before['agenda'])
        self.assertEqual(after['waiting_on_user']['action'],'請驗收')
        self.now+=10
        self.view.sync_summary({'id':'work-a'}, {'result':'已核對','next':'繼續後續','blocker':''}, 'resolved', [{'id':'event-reply','source':{'created':self.now}}])
        self.assertFalse(self.snapshot()['groups']['needs_user'])
    def test_newer_decision_and_completed_card_win_over_older_summary(self):
        path=self.write(work='work-a', updated_at=self.now)
        before=path.read_bytes()
        data={'result':'舊進度','next':'舊動作','blocker':'舊問題'}
        result=self.view.sync_summary({'id':'work-a'},data,'pending',[{'id':'old','source':{'created':self.now-60}}])
        self.assertEqual(result['state'],'newer_card');self.assertEqual(path.read_bytes(),before)
        self.write(work='work-a',status='completed',completed_at=self.now)
        result=self.view.sync_summary({'id':'work-a'},data,'pending',[{'id':'new','source':{'created':self.now+60}}])
        self.assertEqual(result['state'],'terminal_card');self.assertFalse(self.snapshot()['groups']['needs_user'])
    def test_expired_action_and_missing_ordering_do_not_resurrect_wait(self):
        path=self.write(work='work-a', updated_at=None, status='needs_user', waiting_on_user={'action':'核對', 'expires_at':self.now-1})
        self.assertFalse(self.snapshot()['groups']['needs_user'])
        self.assertIn('過期', self.snapshot()['groups']['waiting'][0]['note'])
        before=path.read_bytes()
        result=self.view.sync_summary({'id':'work-a'}, {'result':'x','next':'y','blocker':'請回覆'},'pending',[{'id':'e','source':{'created':self.now}}])
        self.assertEqual(result['state'],'unverified_card');self.assertEqual(path.read_bytes(),before)
    def test_structured_approval_is_visible_without_worker_text_rules(self):
        self.write()
        self.sessions[0]['runtime']={'approvals':[{'id':'approval-fixture'}]}
        self.assertEqual(len(self.snapshot()['groups']['needs_user']),1)
    def test_ambiguous_thread_cannot_write_two_work_cards(self):
        self.write();self.write('two')
        result=self.view.sync_summary({'id':'work-a','target':{'thread':'thread-a'}},{'result':'x','next':'y','blocker':''},'unchanged',[{'id':'new','source':{'created':self.now}}])
        self.assertEqual(result['state'],'ambiguous')


class TodayHTTPTests(unittest.TestCase):
    def setUp(self):
        from test_web import WebTests
        WebTests.setUp(self)
        from brain_unified import UnifiedBrain
        from test_brain_unified import Backend
        self.backend=Backend()
        self.app.brain=UnifiedBrain(self.home/'store',self.app.state,self.app.thread,self.app.send,
            backend=self.backend,timeline=self.backend.timeline,memory_root=self.home/'cards')
        self.path=self.home/'cards/projects/demo/work-items/example.json';self.path.parent.mkdir(parents=True)
        self.path.write_text(json.dumps({'title':'隔離工作','status':'in_progress','updated_at':datetime.now(TAIPEI).timestamp(),
            'agenda':{'date':datetime.now(TAIPEI).date().isoformat()},'result':'本機資料'}))
    def tearDown(self):
        from test_web import WebTests
        WebTests.tearDown(self)
    def request(self,*a,**kw):
        from test_web import WebTests
        return WebTests.request(self,*a,**kw)
    def test_authenticated_real_read_chain_and_live_file_update(self):
        self.assertEqual(self.request('/api/brain/today',auth=False)[0],401)
        code,head,body=self.request('/api/brain/today');self.assertEqual(code,200);self.assertIn('no-store',head)
        self.assertEqual(json.loads(body)['groups']['in_progress'][0]['result'],'本機資料')
        card=json.loads(self.path.read_text());card.update(status='completed',completed_at=datetime.now(TAIPEI).isoformat());self.path.write_text(json.dumps(card))
        code,_,body=self.request('/api/brain');data=json.loads(body)
        self.assertEqual(code,200);self.assertEqual(len(data['today']['groups']['completed']),1)
        self.assertFalse(data['today']['groups']['in_progress']);self.assertFalse(self.backend.sources)
    def test_cross_origin_and_no_write_route(self):
        self.assertEqual(self.request('/api/brain/today',headers={'Origin':'https://outside.example'})[0],403)
        self.assertEqual(self.request('/api/brain/today',data={'status':'completed'})[0],404)
    def test_unscheduled_cards_and_later_stop_flow_through_real_http(self):
        card=json.loads(self.path.read_text());card.pop('agenda');card['status']='recurring'
        self.path.write_text(json.dumps(card))
        code,_,body=self.request('/api/brain/today');data=json.loads(body)
        self.assertEqual(code,200);self.assertEqual(data['counts'],{'overdue':0,'today':0,'tracking':1,'completed':0})
        self.assertEqual(data['tracking']['recurring'][0]['id'],'projects/demo/work-items/example.json')
        card['tracking']='excluded_until_user_reopens';self.path.write_text(json.dumps(card))
        _,_,body=self.request('/api/brain');data=json.loads(body)['today']
        self.assertEqual(data['counts'],{'overdue':0,'today':0,'tracking':0,'completed':0})
        self.assertFalse(self.backend.sources)
