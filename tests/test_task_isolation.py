"""Exercise actual action validation/journals using isolated workers, never real IO."""
import copy
import unittest
import test_brain_unified as fixture
from brain_work import BrainWork


class TaskIsolationTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.UnifiedTests();self.f.setUp()
    def tearDown(self):self.f.tearDown()
    def new_plan(self, tool='codex'):
        target=next(t for t in self.f.context()['targets'] if t['mode']=='new' and t['tool']==tool)
        return {'topics':[{'id':'new:feature','title':'Independent feature','goal':'Implement the separate feature','state':'open'}],
            'dispatches':[],'release':[], 'launches':[{'target':target['id'],'topic':'new:feature','title':'Independent feature','instruction':'Implement and test only this feature'}]}
    def test_new_task_cannot_resume_existing_conversation(self):
        p=self.new_plan();p['launches'][0]['target']=self.f.targets[0]['id']
        with self.assertRaisesRegex(ValueError,'新工作必須'):self.f.action(p)
        self.assertFalse(self.f.jobs());self.assertFalse(self.f.opened);self.assertFalse(self.f.h.sent)
    def test_different_existing_task_cannot_dispatch_to_another_thread(self):
        p=self.f.plan();p['dispatches'][0]['session']='two'
        with self.assertRaisesRegex(ValueError,'新工作必須'):self.f.action(p)
        self.assertFalse(self.f.jobs())
    def test_action_choices_exclude_unbound_conversations_but_keep_new_workspace(self):
        topic=self.f.brain._topic('fixture:one');topic['workTargets']=[];self.f.brain._save('topics',topic)
        c=self.f.context();schema=c['actionSchema']['properties']
        self.assertNotIn('one',schema['dispatches']['items']['properties']['session']['enum'])
        self.assertNotIn(self.f.targets[0]['id'],schema['launches']['items']['properties']['target']['enum'])
        self.assertTrue(any(t.startswith('workspace:') for t in schema['launches']['items']['properties']['target']['enum']))
    def test_workspace_without_saved_project_can_launch_new_codex_and_claude(self):
        for tool in ['codex','claude']:
            p=self.new_plan(tool);self.assertTrue(p['launches'][0]['target'].startswith('workspace:'))
            receipt=self.f.action(p,request=tool)
            self.f.brain.tick();self.f.brain.tick()
            self.assertEqual(self.f.opened[-1]['mode'],'new');self.assertEqual(self.f.opened[-1]['sessionID'],'')
            job=next(j for j in self.f.jobs() if j['id']==receipt['jobs'][0])
            self.assertTrue(job['thread'].startswith('new-thread-'))
            self.assertIn(job['target']['id'],self.f.brain._topic(job['topic'])['workTargets'])
    def test_known_workspace_can_launch_the_other_agent_with_no_local_history(self):
        for original, selected in [('codex', 'claude'), ('claude', 'codex')]:
            with self.subTest(original=original, selected=selected):
                old = next(s for s in self.f.h.sessions if s['tool'] == original)
                directory = old['directory']
                plan = self.new_plan(original)
                action = plan['launches'][0]
                self.assertEqual(
                    {t['tool'] for t in self.f.targets if t['directory'] == directory}, {original})
                context = self.f.brain.action_context({
                    'thread': 'brain-thread', 'project': action['target'], 'view': 'dispatch'})
                fields = context['actionSchema']['properties']['launches']['items']['properties']
                self.assertIn(action['target'], fields['target']['enum'])
                self.assertIn(selected, fields['tool']['enum'])
                action['tool'] = selected
                receipt = self.f.action(plan, request='select-' + selected, context=context)
                self.assertEqual(self.f.action(plan, request='select-' + selected, context=context), receipt)
                opening_id, = receipt['openings']
                self.f.brain.close()
                self.f.make()
                self.f.brain.tick()
                self.f.brain.tick()
                launch = self.f.opened[-1]
                self.assertEqual((launch['launchID'], launch['directory'], launch['tool'], launch['mode'], launch['sessionID']),
                                 (opening_id, directory, selected, 'new', ''))
                job = next(j for j in self.f.jobs() if j['id'] == receipt['jobs'][0])
                self.assertEqual(job['topic'], receipt['topics']['new:feature'])
                self.assertEqual((job['session'], job['target']['tool'], job['thread']),
                                 (opening_id, selected, 'new-thread-' + opening_id))
                self.assertEqual(self.f.brain._topic(job['topic'])['workTargets'], [job['target']['id']])
                self.assertEqual(self.f.h.sent[-1]['session'], opening_id)
                self.assertNotIn(old['id'], [send['session'] for send in self.f.h.sent])
        self.assertEqual(len(self.f.opened), 2)

    def test_exact_resume_cannot_switch_agent(self):
        old = self.f.h.sessions.pop(0)
        plan = self.f.plan(('one',))
        plan['dispatches'] = []
        action = {'target': self.f.targets[0]['id'], 'topic': 'fixture:one',
                  'title': '原工作', 'instruction': '接續原工作'}
        plan['launches'] = [{**action, 'tool': 'claude'}]
        with self.assertRaisesRegex(ValueError, '沿用原對話的專員類型'):
            self.f.action(plan)
        self.assertFalse(self.f.jobs())
        self.assertFalse(self.f.opened)
        plan['launches'] = [action]
        receipt = self.f.action(plan)
        self.f.brain.tick()
        self.f.brain.tick()
        launch, = self.f.opened
        self.assertEqual((launch['mode'], launch['tool'], launch['sessionID']),
                         ('specific', 'codex', old['codexThreadID']))
        job, = self.f.jobs()
        self.assertEqual((job['id'], job['thread'], job['target']['id']),
                         (receipt['jobs'][0], old['codexThreadID'], self.f.targets[0]['id']))

    def test_new_launch_ignores_empty_thread_and_unrelated_conflicts(self):
        state=self.f.h.state
        self.f.brain.get_state=lambda:{**state(),'bindingConflicts':[{'tool':'codex','thread':''},{'tool':'codex','thread':'thread1'}]}
        p=self.new_plan();self.f.action(p);self.f.brain.tick();self.f.brain.tick()
        self.assertEqual(len(self.f.opened),1);self.assertEqual(self.f.opened[0]['mode'],'new')
        self.assertEqual(len(self.f.h.sent),1)
        self.assertTrue(BrainWork._binding_conflict(self.f.targets[0],self.f.brain.get_state()))
    def test_new_launch_returning_old_thread_is_blocked(self):
        launch=self.f.launch
        def wrong(data):
            result=launch(data);self.f.h.sessions[-1]['codexThreadID']='thread1';return result
        self.f.brain.launch_work=wrong
        self.f.action(self.new_plan());self.f.brain.tick();self.f.brain.tick()
        self.assertEqual(self.f.jobs()[0]['state'],'blocked');self.assertFalse(self.f.h.sent)
    def test_uncertain_new_launch_cannot_fall_back_to_old_thread_after_restart(self):
        def lost(data):self.f.opened.append(data);raise OSError('lost')
        self.f.brain.launch_work=lost
        receipt=self.f.action(self.new_plan());self.f.brain.tick()
        self.f.brain.close();self.f.make()
        topic=receipt['topics']['new:feature']
        p={'topics':[],'dispatches':[],'release':[],'launches':[{'target':self.f.targets[0]['id'],'topic':topic,'title':'Retry','instruction':'Do the original new feature'}]}
        with self.assertRaisesRegex(ValueError,'新工作必須'):self.f.action(p,request='fallback')
        self.f.brain.tick();self.assertEqual(len(self.f.opened),1);self.assertFalse(self.f.h.sent)
    def test_new_launch_receipt_replay_does_not_duplicate(self):
        p=self.new_plan();c=self.f.context()
        first=self.f.action(p,context=c);self.assertEqual(first,self.f.action(p,context=c))
        self.f.brain.tick();self.f.brain.tick();self.assertEqual(len(self.f.opened),1)
    def test_verified_work_remains_usable_when_unrelated_inventory_is_partial(self):
        self.f.h.sessions[0]['windowVerified']=True
        thread=self.f.brain.get_thread;state=self.f.h.state
        self.f.brain.get_thread=lambda sid:{**thread(sid),'snapshotReliable':False}
        self.f.brain.get_state=lambda:{**state(),'snapshotReliable':False}
        self.f.action(self.f.plan());self.f.brain.tick()
        self.assertEqual(len(self.f.h.sent),1)
    def test_unverified_retained_work_cannot_receive_dispatch(self):
        self.f.h.sessions[0]['windowVerified']=False
        with self.assertRaises(ValueError):self.f.action(self.f.plan())
        self.assertFalse(self.f.h.sent)

if __name__=='__main__':unittest.main()
