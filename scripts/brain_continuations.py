"""Finite closeout under the owner's local-machine trust policy.

The existing Pilot work location and current instruction define scope.
Worker, dispatch and tool content remain evidence. Prior receipts remain
readable without promotion or replay.
"""
import copy
import hashlib
import math
import threading
from brain_observer import digest
from brain_report_closeout import ReportCloseout, WorkerNotIdle, report_source
from brain_context import report_input
from brain_service import ACTIVE, running, waiting


class Continuations:
    def __init__(self, owner, execute=None):
        self.o, self.execute = owner, execute
        self.report_closeout = ReportCloseout(self)
        self.run_lock = threading.Lock()
        self.window_lock = threading.Lock()
        with owner.lock, owner.db:
            owner.db.execute('CREATE TABLE IF NOT EXISTS continuations(id TEXT PRIMARY KEY,data TEXT NOT NULL)')
            if owner._get('localContinuationSince') is None:
                owner._set('localContinuationSince', owner.clock())
            for g in owner._rows('continuations'):
                if g['state'] in {'needs_confirmation', 'confirming'}:
                    g.update(state='blocked', error='此舊提案沒有既有授權；請依原工作較新的指令重新處理。')
                    owner._save('continuations', g)

    def get(self, identity):
        g = next((g for g in self.o._rows('continuations') if g['id'] == identity), None)
        if not g: raise ValueError('找不到接續收據。')
        return g

    def status(self, identity):
        with self.o.lock, self.o.db:
            g = self.get(identity)
            remote = self.o.backend.data.get('requests', {}).get(g.get('executionTurn', identity), {}) if self.o.backend else {}
            g['brainTurn'] = g.get('brainTurn') or remote.get('turn', '')
            if g.get('brainTurn') and g.get('modelDone') and not g.get('summary'):
                page = self.o._timeline()
                if page.get('thread') == g['brainThread']:
                    final = next((m for m in reversed(page.get('messages', [])) if
                        m.get('turn') == g['brainTurn'] and m.get('role') == 'assistant' and
                        m.get('phase') == 'final_answer' and m.get('text', '').strip()), None)
                    if final: g['summary'] = {k: final.get(k) for k in ('id', 'turn', 'cursor')}
            self.o._save('continuations', g)
            g.update(self.lane_status(g))
            return copy.deepcopy(g) | {'delivered': bool(g['brainTurn']), 'summarized': bool(g.get('summary')),
                'receiptURL': '/continuation.html#' + identity}

    @staticmethod
    def action_status(action):
        return {k: action[k] for k in ('state', 'error', 'receipt') if k in action}

    @staticmethod
    def legacy_archive(g):
        return next((a for a in g['actions'] if a['scope']['kind'] in
                     {'archive_report', 'asana_complete_existing', 'complete_brain_card'}), None)

    def lane_status(self, g):
        result = {}
        if window := next((a for a in g['actions'] if a['scope']['kind'] == 'close_work'), None):
            result['window'] = self.action_status(window)
        if 'brainArchive' in g:
            result['archive'] = g['brainArchive']
        elif archive := self.legacy_archive(g):
            result['archive'] = self.action_status(archive)
        return result

    @staticmethod
    def actions(values):
        if values not in ([{'kind': 'verify_delivery'}],
                          [{'kind': 'verify_delivery'}, {'kind': 'close_work'}]):
            raise ValueError('Pilot 接續接受核對交付及精確關窗。歸檔交由 Brain。')

    def fresh(self, g, *, after_close=False):
        o = self.o
        if o.clock() >= g['expires']: raise ValueError('接續授權已到期。')
        if not o.backend or o.backend.data.get('thread') != g['brainThread']:
            raise ValueError('原 Brain thread 已改變。')
        window = g['actions'][-1]
        if after_close and (window['state'] == 'done' or self.close_readback(g)):
            r = next((r for r in o.observer.records() if r['id'] == g['work'] and r['active']), None)
            if not r:
                raise ValueError('原工作沒有可接續的來源。')
            o.observer._read(r, o.get_state())
            if (r['coverage'] == 'current' and r.get('runtimeCoverage') == 'confirmed_closed' and
                    r.get('bindingGeneration') == g['generation'] and r.get('binding') == g['binding']):
                s = None
            elif window['state'] != 'done':
                try:
                    r, s = o._report_work(g['session'], g['workerThread'])
                except ValueError as error:
                    raise WorkerNotIdle('原視窗待精確世代回讀。') from error
            else:
                raise ValueError('原工作來源或關窗世代尚未確認。')
        else:
            r, s = o._report_work(g['session'], g['workerThread'])
        if (r['id'] != g['work'] or r['sourceRevision'] != g['sourceRevision'] or
                s and (s['bindingGeneration'] != g['generation'] or s.get('binding') != g['binding'])):
            raise ValueError('原工作、來源版本或精確綁定已改變。')
        if r.get('instruction', {}).get('event') != g['instruction']:
            raise ValueError('原工作有較晚指令；舊接續停止，保留視窗。')
        # Any later Brain human turn fences a grant too. Do not guess whether a
        # new instruction is a cancellation by matching a phrase.
        if self.brain_fence() != g['brainFence']:
            raise ValueError('Brain 有較晚本人決定；舊接續停止。')
        return r, s

    def brain_fence(self, active_report=None):
        o = self.o
        latest = max((row[0] for row in o.db.execute("SELECT id FROM messages WHERE role='user'")), default=0)
        requests = o.backend.data.get('requests', {}) if o.backend else {}
        known = {requests.get(t['id'], {}).get('turn'): '[Pilot 工作事件 ' + t['id'] + '] ' +
                 t['trigger'].get('title', '工作') + '有新的回報，請統整原任務結果。'
                 for t in o._rows('turns') if t['trigger']['kind'] != 'user'}
        known_digests = {r['turn']: r['inputDigest'] for r in requests.values() if r.get('turn') and r.get('inputDigest')}
        if active_report:
            turn, delivery = active_report
            record = requests.get(delivery, {})
            if record.get('inputDigest'): known_digests[turn] = record['inputDigest']
        page = o._timeline()
        decisions = [m for m in page.get('messages', []) if m.get('role') == 'user' and
                     not (m.get('text') == known.get(m.get('turn')) or
                          digest(m.get('text', '')) == known_digests.get(m.get('turn')))]
        thread = o.backend.data.get('thread') if o.backend else ''
        previous = o._get('continuationBrainDecision', {})
        if previous.get('thread') != thread: previous = {'thread': thread, 'cursor': -1}
        if decisions:
            last = decisions[-1]
            if last.get('cursor', 0) >= previous['cursor']:
                previous = {'thread': thread, 'cursor': last.get('cursor', 0),
                            'event': last.get('id'), 'textHash': digest(last.get('text', ''))}
                o._set('continuationBrainDecision', previous)
        # A human event falling outside the bounded latest page is not a new
        # decision. Preserve its watermark across long output and restart.
        return digest([latest, previous])

    def propose(self, data, *, report=None):
        keys = {'requestID', 'session', 'thread', 'work', 'generation', 'instruction', 'sources', 'when', 'actions', 'expiresIn'}
        if not isinstance(data, dict) or set(data) != keys: raise ValueError('接續提案欄位不正確。')
        if any(not isinstance(data[k], str) or not data[k] for k in keys - {'sources', 'actions', 'expiresIn'}):
            raise ValueError('接續識別不正確。')
        if data['when'] not in {'now', 'result'} or type(data['expiresIn']) is not int or not 60 <= data['expiresIn'] <= 604800:
            raise ValueError('接續時機或有效秒數不正確（60 至 604800）。')
        if not isinstance(data['sources'], list) or len(data['sources']) > 12 or any(not isinstance(s, str) for s in data['sources']) or len(set(data['sources'])) != len(data['sources']) or (data['when'] == 'now' and not data['sources']):
            raise ValueError('立即接續須引用原結果；等待結果的授權可不帶來源。')
        o = self.o
        with o.lock, o.db:
            fingerprint, old = o._receipt(data)
            if old: return self.status(old['id'])
            identity = 'continuation:' + digest([data['work'], data['instruction']])[:40]
            previous = next((g for g in o._rows('continuations') if g['id'] == identity), None)
            scope = {k: v for k, v in data.items() if k != 'requestID'}
            if previous:
                if previous['proposal'] != scope: raise ValueError('此原訊息已有接續提案；不能改範圍或重複執行。')
                return o._record(data, fingerprint, self.status(identity))
            self.actions(data['actions'])
            explicit = next((d for d in o._rows('work_deliveries') if d.get('explicit') and
                             d.get('work') == data['work'] and d.get('instruction') == data['instruction']), None)
            if explicit and 'closeout' in explicit and (not report or report['id'] != explicit['id']):
                raise ValueError('此原指令已提交正式回報；待原 Brain 回合核對收尾。')
            r, s = o._report_work(data['session'], data['thread'])
            event = o.observation_source(data['work'], data['instruction'])['event']
            if (r['id'] != data['work'] or s['bindingGeneration'] != data['generation'] or
                    event['kind'] != 'instruction' or event.get('partial') or
                    event['source'].get('provenance') not in {None, 'user'} or
                    event['source'].get('thread') != data['thread'] or
                    event['source'].get('revision') != r['sourceRevision'] or
                    r.get('instruction', {}).get('event') != data['instruction']):
                raise ValueError('必須引用目前原工作完整指令；派工、工具、文件與專員文字不能充當本人。')
            if not self.current_instruction(event):
                raise ValueError('原工作指令的來源時間缺失或已過期；請核對原對話。')
            evidence = self.evidence(r, data['sources'])
            brain = o.backend.data.get('thread') if o.backend else None
            if not brain: raise ValueError('尚無原 Brain thread。')
            g = {'id': identity, 'proposal': copy.deepcopy(scope), 'requestID': data['requestID'],
                'state': 'authorized', 'work': r['id'], 'session': s['id'], 'binding': s['binding'],
                'workerThread': data['thread'], 'generation': data['generation'], 'instruction': event['id'],
                'sourceRevision': r['sourceRevision'], 'original': event, 'evidence': evidence,
                'actions': [{'scope': copy.deepcopy(a), 'state': 'pending', 'id': identity + ':' + str(i)} for i, a in enumerate(data['actions'])],
                'brainThread': brain, 'brainFence': report['brainFence'] if report else self.brain_fence(), 'created': o.clock(),
                'expires': o.clock() + data['expiresIn'], 'baselineResult': r.get('result', {}).get('event'),
                'sourceTrust': 'owner_local_machine_policy', 'error': ''}
            g['digest'] = digest({k: g[k] for k in ('id', 'proposal', 'original', 'binding', 'brainThread', 'brainFence', 'expires')})
            if report:
                g.update(report=report['id'], reportPlan=copy.deepcopy(report['closeout']))
                if g['reportPlan'].get('brainArchives'):
                    mapping, issue = self.archive_mapping(r, s['id'])
                    g['reportPlan'].update(mapping=mapping, mappingIssue=issue)
            g['authorization'] = {'id': 'grant:' + g['digest'], 'digest': g['digest'],
                'verifiedAt': o.clock(), 'method': 'local_user_instruction',
                'scope': g['proposal']['actions'], 'source': g['instruction'],
                'humanIdentityVerified': False}
            o._save('continuations', g)
            if report:
                report['continuation'] = identity
                report['closeout'] = {**report['closeout'], 'state': 'proposed'}
                o._save('work_deliveries', report)
            return o._record(data, fingerprint, self.status(identity))

    def current_instruction(self, event):
        created = event['source'].get('created')
        return (type(created) in (int, float) and math.isfinite(created) and
                self.o._get('localContinuationSince') <= created <= self.o.clock() + 5 and
                self.o.clock() - created <= 86400)

    def link_existing_report(self, d):
        identity = 'continuation:' + digest([d['work'], d['instruction']])[:40]
        g = next((g for g in self.o._rows('continuations') if g['id'] == identity), None)
        if g:
            d['continuation'] = identity

    def evidence(self, record, ids):
        events = [self.o.observation_source(record['id'], e)['event'] for e in ids]
        if any(e['kind'] not in {'result', 'progress', 'error'} or e['source'].get('provenance') not in {None, 'assistant'} or e['source'].get('thread') != record['target']['thread'] or
               e['source'].get('revision') != record['sourceRevision'] for e in events):
            raise ValueError('結果不是此工作目前來源版本的專員證據。')
        return events

    def revoke(self, identity):
        with self.o.lock, self.o.db:
            g = self.get(identity)
            if g['state'] != 'completed':
                g.update(state='revoked', error='已停止接續；已完成動作不會反向重做。')
                if g.get('brainArchive', {}).get('state') == 'pending':
                    g['brainArchive'].update(state='revoked', error='原 Brain 已停止接續。')
                if g.get('reportPlan', {}).get('independent'):
                    for action in g['actions'][1:]:
                        if action['scope']['kind'] == 'close_work' and action['state'] == 'pending':
                            action.update(state='revoked', error='原 Brain 已停止接續。')
                self.o._save('continuations', g)
            return self.status(identity)

    def archive_mapping(self, record, session):
        try:
            mapping, _ = self.o.today_cards.closeout_card(record, session)
            return mapping, ''
        except (ValueError, OSError) as error:
            return None, str(error)

    def handoff_archive(self, g):
        if 'brainArchive' in g:
            return
        legacy = self.legacy_archive(g)
        plan = g.get('reportPlan', {})
        if legacy and legacy['state'] == 'done' and legacy.get('receipt', {}).get('verified') is True:
            return
        if not legacy and not plan.get('brainArchives'):
            return
        g['brainArchive'] = {'owner': 'brain', 'state': 'pending', 'turnRequest': 'archive:' + g['id'],
                             'mapping': plan.get('mapping'), 'error': plan.get('mappingIssue', ''),
                             'sources': [e['id'] for e in g['evidence']], 'created': self.o.clock()}
        if legacy:
            g['brainArchive']['legacyAction'] = legacy['id']
            if not plan.get('mapping'):
                scope = legacy.get('progress', {}).get('scope') or legacy['scope']
                g['brainArchive']['mapping'] = {k: scope[k] for k in ('card', 'task', 'project', 'section', 'month')
                                                 if k in scope} or None

    def stage_archives(self):
        o = self.o
        with o.lock, o.db:
            for g in o._rows('continuations'):
                legacy = self.legacy_archive(g)
                if (legacy and (g.get('authorization') or {}).get('scope') == g['proposal']['actions']
                        and g['state'] not in {'revoked', 'needs_confirmation', 'confirming'}
                        and g['evidence']):
                    verified = (g['actions'][0]['state'] == 'done' or legacy['state'] == 'attempting'
                                or bool(legacy.get('progress')))
                    if verified or (g['state'] == 'blocked' and g['proposal']['when'] == 'now'):
                        self.handoff_archive(g)
                        if not verified and 'brainArchive' in g:
                            g['brainArchive']['reviewRequired'] = True
                archive = g.get('brainArchive')
                if not archive or archive['state'] != 'pending':
                    continue
                identity = archive['turnRequest']
                if o.db.execute('SELECT 1 FROM turns WHERE id=?', (identity,)).fetchone():
                    continue
                o._save('continuations', g)
                o._save('turns', {'id': identity, 'goal': 0, 'topic': '', 'state': 'queued',
                    'brainThread': g['brainThread'], 'trigger': {'kind': 'brain_archive', 'continuation': g['id']}})
                o._set('enabled', True)

    def pending_archives(self, thread):
        return [{'continuation': g['id'], 'work': g['work'], **g['brainArchive']}
                for g in self.o._rows('continuations') if g.get('brainThread') == thread
                and g.get('brainArchive', {}).get('state') == 'pending']

    def record_archive(self, data):
        keys = {'thread', 'turn', 'contextID', 'continuation', 'requestID', 'state', 'evidence'}
        if (set(data) != keys or any(not isinstance(v, str) or not v.strip() for v in data.values())
                or data['state'] not in {'pending', 'completed'} or len(data['evidence']) > 4000):
            raise ValueError('歸檔紀錄需要原 Brain 回合、精確收據與讀回證據或待辦。')
        o = self.o
        with o.lock, o.db:
            g = self.get(data['continuation'])
            archive = g.get('brainArchive')
            if not archive or not o.backend or o.backend.data.get('thread') != data['thread'] or g['brainThread'] != data['thread']:
                raise ValueError('歸檔須由原 Brain 處理。')
            fingerprint, old = o._receipt(data)
            if old:
                return copy.deepcopy(archive)
            context = next((v for v in o._rows('action_contexts') if v['id'] == data['contextID']), {})
            active = o.backend.current_turn()
            trigger = context.get('turn', {}).get('trigger', {})
            inputs = [item for item in active.get('items', []) if item.get('type') == 'userMessage']
            own_archive = (trigger.get('kind') == 'brain_archive' and trigger.get('continuation') == g['id']
                           and len(inputs) == 1 and not o._human_text(active))
            human = o._human_text(active)
            direct = (trigger.get('kind') == 'user' and bool(human)
                      and hashlib.sha256(human.encode()).hexdigest() == context.get('humanFingerprint'))
            if (context.get('thread') != data['thread'] or context.get('turnID') != data['turn']
                    or active.get('id') != data['turn'] or active.get('status') != 'inProgress'
                    or not (own_archive or direct) or o._get('paused', False)):
                raise ValueError('需要此待辦的原 Brain 歸檔回合或原 Brain 本人接續回合。')
            if archive['state'] == 'completed':
                return copy.deepcopy(archive)
            if archive['state'] != 'pending':
                raise ValueError('此歸檔待辦已停止。')
            archive.update(state=data['state'], error=data['evidence'] if data['state'] == 'pending' else '',
                           outcome={'turn': data['turn'], 'evidence': data['evidence'],
                                    'recordedBy': 'brain', 'at': o.clock()})
            o._save('continuations', g)
            return o._record(data, fingerprint, copy.deepcopy(archive))

    def verified_report(self, g):
        report = next((d for d in self.o._rows('work_deliveries') if d['id'] == g['report']), {})
        remote = self.o.backend.data.get('requests', {}).get(g['report'], {})
        if (report.get('continuation') != g['id'] or report.get('closeout', {}).get('state') != 'proposed' or
                remote.get('verifiedInputDigest') != digest(report_input(report_source(report)))):
            return None
        return report

    def window_check(self, identity):
        o = self.o
        with o.lock, o.db:
            g = self.get(identity)
            if (g['state'] not in {'authorized', 'queued'} or o._get('paused', False) or
                    not self.verified_report(g) or g['authorization']['scope'] != g['proposal']['actions']):
                raise ValueError('沒有有效的原回報及精確關窗授權。')
            if self.close_readback(g):
                return None
            active = o.backend.current_turn()
            if active.get('status') == 'inProgress':
                inputs = [i for i in active.get('items', []) if i.get('type') == 'userMessage']
                content = inputs[0].get('content', []) if len(inputs) == 1 else []
                requests = o.backend.data.get('requests', {})
                if (len(content) != 1 or content[0].get('type') != 'text' or
                        not any(entry.get('turn') == active['id'] and
                                entry.get('inputDigest') == digest(content[0].get('text', ''))
                                for entry in requests.values())):
                    raise WorkerNotIdle('Brain 原回合仍待核對；關窗尚未送出。')
            record, session = self.fresh(g)
            self.report_closeout.idle(session)
            self.report_closeout.delivered_result(record, g['proposal']['sources'], g['original'],
                                                  g['report'], defer_claude=True)
            if [e['id'] for e in self.report_closeout.followups(record, g)] != g.get('reviewedResults', []):
                raise WorkerNotIdle('後續正文待原 Brain 核對。')
            return record, session

    def advance_windows(self):
        """An authorized idle window does not wait for the archive turn or network."""
        o = self.o
        if not self.window_lock.acquire(blocking=False):
            return
        try:
            with o.lock:
                candidates = [g['id'] for g in o._rows('continuations') if
                    g.get('reportPlan', {}).get('independent') and g['state'] == 'authorized' and
                    g['actions'][-1]['state'] not in {'done', 'blocked'} and g.get('retryAt', 0) <= o.clock()]
            for identity in candidates:
                try:
                    verified = self.window_check(identity)
                except (ValueError, OSError) as error:
                    with o.lock, o.db:
                        g = self.get(identity)
                        if g['state'] == 'authorized':
                            g['actions'][-1]['error'] = str(error)
                            o._save('continuations', g)
                    continue
                with o.lock, o.db:
                    g = self.get(identity)
                    if g['state'] != 'authorized':
                        continue
                    if verified is not None and g['actions'][0]['state'] != 'done':
                        g['actions'][0].update(state='done', receipt={'verified': True,
                            'sources': g['proposal']['sources'], 'reviewedResults': g.get('reviewedResults', [])})
                    if verified is not None:
                        self.handoff_archive(g)
                    o._save('continuations', g)
                self.independent_step(g, -1, lambda: self.window_check(identity))
        finally:
            self.window_lock.release()

    def stage(self):
        self.advance_windows()
        self.stage_archives()
        o = self.o
        with o.lock, o.db:
            for g in o._rows('continuations'):
                if g['state'] != 'authorized': continue
                try:
                    if g.get('retryAt', 0) > o.clock(): continue
                    if g.get('retryCount') and any(t['id'] == g.get('executionTurn') and
                            t['state'] in {'queued', 'codex_wait'} for t in o._rows('turns')):
                        continue
                    if g.get('report'):
                        report = next((d for d in o._rows('work_deliveries') if d['id'] == g['report']), {})
                        if report.get('state') != 'done' or not report.get('brainTurn'): continue
                        if g.get('reportPlan') and (report.get('continuation') != g['id'] or
                                report.get('closeout', {}).get('state') != 'proposed'):
                            raise ValueError('正式回報與收尾授權無法配對；保留原工作。')
                    independent = g.get('reportPlan', {}).get('independent')
                    readback = self.close_readback(g)
                    if independent:
                        if not self.verified_report(g):
                            continue
                        r, session = self.fresh(g, after_close=True)
                        if session:
                            try:
                                self.report_closeout.idle(session)
                            except WorkerNotIdle as error:
                                g['actions'][-1]['error'] = str(error)
                                o._save('continuations', g)
                                continue
                        self.report_closeout.delivered_result(r, g['proposal']['sources'], g['original'],
                                                             g['report'], defer_claude=True)
                        g['followups'] = self.report_closeout.followups(r, g)
                        if r.get('result', {}).get('event') not in g['proposal']['sources']:
                            g['latestWorkerResult'] = r.get('result')
                        if self.fully_verified(g):
                            g.update(state='completed', error='')
                            self.handoff_archive(g)
                            o._save('continuations', g)
                            continue
                    elif not readback:
                        r, session = self.fresh(g)
                        if g.get('reportPlan'):
                            try: self.report_closeout.idle(session)
                            except ValueError as error:
                                g['error'] = str(error); o._save('continuations', g)
                                continue
                        elif running(session) or waiting(session) or any(j.get('session') == g['session'] and j['state'] in ACTIVE for j in o._rows('jobs')):
                            continue
                        if g.get('reportPlan') and r.get('result', {}).get('event') not in g['proposal']['sources']:
                            g['latestWorkerResult'] = r.get('result')
                    if g['proposal']['when'] == 'result':
                        result = r.get('result', {}).get('event')
                        if not result or result == g['baselineResult']: continue
                        g['evidence'] = self.evidence(r, [result])
                    turn_id = g['id'] + ':retry:' + str(g['retryCount']) if g.get('retryCount') else g['id']
                    g.update(state='queued', executionTurn=turn_id, brainTurn='', modelDone=False, summary=None)
                    o._save('continuations', g)
                    o._save('turns', {'id': turn_id, 'goal': 0, 'topic': '', 'state': 'queued',
                        'brainThread': g['brainThread'], 'trigger': {'kind': 'authorized_continuation', 'continuation': g['id']}})
                    o._set('enabled', True)
                except (WorkerNotIdle, OSError) as error:
                    if g.get('reportPlan', {}).get('independent'):
                        g['error'] = str(error)
                        o._save('continuations', g)
                    continue
                except ValueError as error:
                    g.update(state='blocked', error=str(error))
                    if g.get('reportPlan', {}).get('independent'):
                        for action in g['actions'][1:]:
                            if action['scope']['kind'] == 'close_work' and action['state'] != 'done':
                                action.update(state='blocked', error=str(error))
                    o._save('continuations', g)
                    if g.get('jobOutcome') or g.get('report'):
                        turn_id = g['id'] + ':blocked'
                        g.update(executionTurn=turn_id, brainTurn='', modelDone=False, summary=None)
                        o._save('continuations', g)
                        o._save('turns', {'id': turn_id, 'goal': 0, 'topic': '', 'state': 'queued',
                            'brainThread': g['brainThread'], 'trigger': {'kind': 'authorized_continuation', 'continuation': g['id']}})

    def claim_outcome(self, job):
        """One verified grant owns the job outcome notification as well."""
        from brain_observer import observer_id
        if not job.get('target') or not self.o.observer: return ''
        work = observer_id(self.o.observer.normalize(job['target']))
        for g in self.o._rows('continuations'):
            if g['work'] != work or g['state'] not in {'authorized', 'queued'}: continue
            try: self.fresh(g)
            except ValueError: continue
            g['jobOutcome'] = job['id']; self.o._save('continuations', g)
            return g['id']
        return ''

    def allowed(self, turn, state):
        g = self.get(turn['trigger']['continuation'])
        if turn['trigger']['kind'] == 'brain_archive' and turn['state'] == 'queued':
            if g['brainArchive']['state'] != 'pending':
                turn['state'] = 'done'
                self.o._save('turns', turn)
                return False
        return bool(self.o.backend and self.o.backend.data.get('thread') == g['brainThread'] and
                    self.o.backend.snapshot(state.get('sessions', []))['connected'])

    def source(self, turn):
        g = self.get(turn['trigger']['continuation'])
        archive_turn = turn['trigger']['kind'] == 'brain_archive'
        return {'requestID': g['brainArchive']['turnRequest'] if archive_turn else g.get('executionTurn', g['id']), 'brainThread': g['brainThread'], 'scopeBound': True,
            'scope': {'id': '', 'title': '本人有限收尾', 'goal': ''}, 'userGoal': '',
            'trigger': turn['trigger'], 'continuation': self.status(g['id']), 'reportOnly': False,
            'archiveOnly': archive_turn,
            'continuationOnly': True, 'works': [], 'topics': [], 'jobs': [], 'sessions': [], 'targets': [],
            'dispatchBudget': 0, 'releasableJobs': [], 'busySessions': [], 'busyTargets': [],
            'natural': True, 'conversation': [], 'memory': []}

    def update(self, turn, state, error=''):
        identity = turn['trigger'].get('continuation')
        if not identity: return
        g = self.get(identity)
        if turn['trigger']['kind'] == 'brain_archive':
            archive = g['brainArchive']
            if state in {'done', 'failed'}:
                archive['brainTurn'] = turn.get('brainTurn', '')
                if archive['state'] == 'pending' and not archive.get('outcome'):
                    archive['error'] = error or 'Brain 歸檔回合未保存完成證據；待接續。'
                self.o._save('continuations', g)
            return
        if turn['id'] != g.get('executionTurn', identity): return
        if state == 'done':
            for job in self.o._rows('jobs'):
                if job['id'] == g.get('jobOutcome'):
                    job.update(review='reported', reviewTurn=turn['brainTurn']); self.o._save('jobs', job)
            g.update(brainTurn=turn['brainTurn'], modelDone=True)
            if g['state'] == 'queued':
                self.interrupted(g, 'Brain 已結束回合；接續尚無完整回讀。')
        elif state == 'failed' and g['state'] == 'queued':
            self.interrupted(g, error)
        self.o._save('continuations', g)
        if state == 'done': self.status(identity)

    def checkpoint(self, identity, action_id, progress):
        with self.o.lock, self.o.db:
            g = self.get(identity)
            action = next(a for a in g['actions'] if a['id'] == action_id)
            action['progress'] = copy.deepcopy(progress)
            self.o._save('continuations', g)

    @staticmethod
    def close_readback(g):
        return g.get('reportPlan') and any(a['scope']['kind'] == 'close_work' and a['state'] != 'done' and
                                          a.get('progress', {}).get('submitted') for a in g['actions'])

    def defer_retry(self, g, reason):
        attempts = g.get('retryCount', 0)
        independent = g.get('reportPlan', {}).get('independent')
        if g.get('reportPlan') and (attempts < 2 or independent) and self.o.clock() < g['expires']:
            delay = 2 ** min(attempts + 1, 10)
            g.update(state='authorized', retryCount=attempts + 1, retryAt=self.o.clock() + delay,
                     error=reason)
        else:
            g.update(state='blocked', error=reason)

    @staticmethod
    def fully_verified(g):
        return all(a['state'] == 'done' and a.get('receipt', {}).get('verified') is True
                   for a in g['actions'] if a['scope']['kind'] in {'verify_delivery', 'close_work'})

    def interrupted(self, g, reason):
        if self.fully_verified(g):
            g.update(state='completed', error='')
        elif g.get('reportPlan', {}).get('independent') or any(a['state'] == 'attempting' for a in g['actions']):
            self.defer_retry(g, reason)
        else:
            g.update(state='blocked', error=reason)

    def execution_check(self, identity, *, readback=False, after_close=False):
        o = self.o
        with o.lock, o.db:
            g = self.get(identity)
            if (g['state'] != 'queued' or not g.get('authorization') or
                    g['authorization']['scope'] != [a['scope'] for a in g['actions']]):
                raise ValueError('接續已停止或沒有有效授權。')
            if o._get('paused', False): raise ValueError('Brain 已暫停；沒有接續。')
            active = o.backend.current_turn()
            expected = o.backend.data.get('requests', {}).get(g.get('executionTurn', identity), {}).get('turn')
            if not expected or active.get('id') != expected or active.get('status') != 'inProgress':
                raise ValueError('原 Brain 接續回合已改變或中止；沒有執行下一個動作。')
            inputs = [i for i in active.get('items', []) if i.get('type') == 'userMessage']
            if o._human_text(active) or g.get('reportPlan') and len(inputs) != 1:
                raise ValueError('Brain 本輪收到較晚本人輸入；即使逐字稿尚未保存，也停止舊接續。')
            if readback:
                if not self.close_readback(g): raise ValueError('沒有可回讀的原關窗送出收據。')
                return None
            independent = g.get('reportPlan', {}).get('independent')
            record, session = self.fresh(g, after_close=after_close and independent)
            if independent:
                self.report_closeout.delivered_result(record, g['proposal']['sources'], g['original'],
                                                     g['report'], defer_claude=True)
                if [e['id'] for e in self.report_closeout.followups(record, g)] != g.get('reviewedResults', []):
                    raise WorkerNotIdle('原專員有尚待 Brain 核對的後續正文。')
                if session:
                    self.report_closeout.idle(session)
                return record, session
            if g.get('reportPlan'):
                self.report_closeout.idle(session)
                self.report_closeout.delivered_result(record, g['proposal']['sources'], g['original'], g['report'])
            if running(session) or waiting(session) or any(j.get('session') == g['session'] and j['state'] in ACTIVE for j in o._rows('jobs')):
                raise ValueError('工作仍執行、等待正式核准或有未完成交辦；沒有執行收尾。')
            return record, session

    def run(self, data):
        if set(data) - {'reviewedResults'} != {'thread', 'turn', 'continuation'}: raise ValueError('接續執行只接受原 Brain turn 與收據。')
        o = self.o
        with o.lock, o.db:
            g = self.get(data['continuation'])
            remote = o.backend.data.get('requests', {}).get(g.get('executionTurn', g['id']), {})
            active = o.backend.current_turn()
            early_match = not remote.get('turn') and remote.get('inputDigest') and any(
                i.get('type') == 'userMessage' and i.get('clientId') == g.get('executionTurn', g['id']) and
                len(i.get('content', [])) == 1 and i['content'][0].get('type') == 'text' and
                digest(i['content'][0].get('text', '')) == remote['inputDigest']
                for i in active.get('items', []))
            if (data['thread'] != g['brainThread'] or data['thread'] != o.backend.data.get('thread') or
                    active.get('id') != data['turn'] or active.get('status') != 'inProgress' or
                    (remote.get('turn') != data['turn'] and not early_match)):
                raise ValueError('不是此授權接續的原 Brain 執行回合。')
            if g['state'] == 'completed': return self.status(g['id'])
            if g['state'] != 'queued' or not g.get('authorization'): raise ValueError('接續沒有有效授權。')
            independent = g.get('reportPlan', {}).get('independent')
            if not independent and 'reviewedResults' in data:
                raise ValueError('舊接續無法接受後續正文判讀。')
            reviewed = data.get('reviewedResults', [])
            if independent and reviewed != [e['id'] for e in g.get('followups', [])]:
                raise ValueError('Brain 須逐筆核對本輪全部後續正文。')
        if not self.run_lock.acquire(blocking=False): return self.status(g['id'])
        try:
            if independent:
                return self.run_independent(g['id'], reviewed)
            for index in range(len(g['actions'])):
                with o.lock, o.db:
                    g = self.get(data['continuation'])
                    action = g['actions'][index]
                    if action['state'] == 'done': continue
                    if action['scope']['kind'] not in {'verify_delivery', 'close_work'}:
                        self.handoff_archive(g)
                        o._save('continuations', g)
                        continue
                    if action['state'] == 'attempting' and not g.get('reportPlan'):
                        raise ValueError('上次動作送達不確定；保留收據，不自動重送。')
                    self.execution_check(g['id'], readback=bool(self.close_readback(g)))
                    if action['scope']['kind'] != 'verify_delivery' and not self.execute:
                        raise ValueError('此安裝版沒有接續動作執行器。')
                    action.update(state='attempting', authorization=g['authorization']['id'], started=o.clock())
                    o._save('continuations', g)
                # Never hold the authority lock during network/native IO. A
                # newer stop/keep decision must fence the next write/action.
                if action['scope']['kind'] == 'verify_delivery':
                    result = {'verified': True, 'sources': [e['id'] for e in g['evidence']],
                              'meaning': '精確來源已核對；業務正確性仍由 Brain 依證據判斷。'}
                else:
                    result = self.execute(copy.deepcopy(g), copy.deepcopy(action), lambda: self.execution_check(g['id']))
                if result.get('verified') is not True: raise ValueError('動作尚無可核對完成證據。')
                with o.lock, o.db:
                    current = self.get(g['id'])
                    current['actions'][index].update(state='done', receipt=result, finished=o.clock())
                    if current['state'] == 'queued' and self.fully_verified(current):
                        current.update(state='completed', error='')
                    o._save('continuations', current)
                    if current['state'] != 'queued': return self.status(g['id'])
            with o.lock, o.db:
                current = self.get(g['id'])
                if current['state'] == 'queued' and self.fully_verified(current):
                    current.update(state='completed', error=''); o._save('continuations', current)
        except Exception as error:
            with o.lock, o.db:
                current = self.get(g['id'])
                if current['state'] == 'queued':
                    reason = str(error) if isinstance(error, (ValueError, OSError)) else '動作回應無法確認；收據已保存，沒有重送。'
                    if isinstance(error, (OSError, WorkerNotIdle)):
                        self.defer_retry(current, reason)
                    else:
                        current.update(state='blocked', error=reason)
                o._save('continuations', current)
        finally: self.run_lock.release()
        return self.status(g['id'])

    def independent_step(self, g, index, check):
        o = self.o
        identity = g['id']
        with o.lock, o.db:
            g = self.get(identity)
            action = g['actions'][index]
            if g['state'] not in {'authorized', 'queued'} or action['state'] in {'done', 'blocked'}:
                return action['state']
            action.update(state='attempting', authorization=g['authorization']['id'], started=o.clock())
            o._save('continuations', g)
        try:
            if index == 0:
                check()
                receipt = {'verified': True, 'sources': g['proposal']['sources'],
                           'reviewedResults': g.get('reviewedResults', [])}
            else:
                receipt = self.execute(g, action, check)
            if receipt.get('verified') is not True:
                raise ValueError('動作尚無可核對完成證據。')
            outcome = {'state': 'done', 'receipt': receipt, 'finished': o.clock(), 'error': ''}
        except (ValueError, OSError) as error:
            outcome = {'state': 'pending' if isinstance(error, (OSError, WorkerNotIdle)) else 'blocked',
                       'error': str(error)}
        with o.lock, o.db:
            current = self.get(identity)
            current['actions'][index].update(outcome)
            o._save('continuations', current)
        return outcome['state']

    def run_independent(self, identity, reviewed):
        o = self.o
        with o.lock, o.db:
            g = self.get(identity)
            if g['state'] != 'queued':
                return self.status(identity)
            g['reviewedResults'] = reviewed
            o._save('continuations', g)
        checked = lambda: self.execution_check(identity, after_close=True)
        if self.independent_step(g, 0, checked) == 'done':
            with o.lock, o.db:
                g = self.get(identity)
                try:
                    checked()
                except (ValueError, OSError) as error:
                    if isinstance(error, (WorkerNotIdle, OSError)):
                        self.defer_retry(g, str(error))
                    else:
                        g.update(state='blocked', error=str(error))
                    o._save('continuations', g)
                    return self.status(identity)
                self.handoff_archive(g)
                o._save('continuations', g)

            def check_window():
                with o.lock:
                    current = self.get(identity)
                    return self.execution_check(identity, readback=bool(self.close_readback(current)))
            with self.window_lock:
                self.independent_step(g, -1, check_window)
        with o.lock, o.db:
            g = self.get(identity)
            if g['state'] == 'queued':
                if self.fully_verified(g):
                    g.update(state='completed', error='')
                elif any(a['state'] in {'pending', 'attempting'} for a in (g['actions'][0], g['actions'][-1])) and g['actions'][0]['state'] != 'blocked':
                    self.defer_retry(g, '仍有接續動作待核對。')
                else:
                    g.update(state='blocked', error='請依個別收據核對待辦。')
                o._save('continuations', g)
        return self.status(identity)

    def notices(self):
        return {g.get('brainTurn'): {'notify': True, 'noticeID': g['id'], 'attentionIDs': [g['id']]}
                for g in self.o._rows('continuations') if g.get('brainTurn')}
