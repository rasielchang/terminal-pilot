"""Execute only Pilot's exact native window operation."""
from brain_service import ACTIVE, running, waiting


class ContinuationActions:
    def __init__(self, owner):
        self.o = owner

    def preview_close(self, grant):
        if not self.o.close_work: raise ValueError('此平台沒有精確關窗入口。')
        preview = self.o.close_work({'session': grant['session'], 'binding': grant['binding']}, preview=True)
        if preview.get('bindings') != [grant['binding']]:
            raise ValueError('原視窗包含其他工作或分頁；請先處理，保留視窗。')

    def __call__(self, grant, action, check):
        if action['scope']['kind'] != 'close_work':
            raise ValueError('Pilot 接續只執行精確關窗。')
        report = grant.get('reportPlan')
        if report and action.get('progress', {}).get('submitted'):
            if report.get('independent'):
                check()
            proof = self.o.closure_status(grant)
            if (proof.get('reliable') and proof.get('absent') and proof.get('generation') == grant['generation']):
                return self.close_receipt(grant, proof, action['progress'].get('native'))
            raise OSError('原關窗已送出，等待精確世代的關閉證據；沒有重送。')
        _, session = check()
        if running(session) or waiting(session) or any(j['session'] == session['id'] and j['state'] in ACTIVE for j in self.o._rows('jobs')):
            raise ValueError('工作仍在執行、等待正式核准或尚有交辦；保留視窗。')
        self.preview_close(grant)
        _, session = check()
        if running(session) or waiting(session): raise ValueError('關窗前工作狀態已改變；沒有關閉。')
        data = {'requestID': action['id'], 'session': grant['session'],
                'binding': grant['binding'], 'bindings': [grant['binding']]}
        if report:
            self.o.continuations.checkpoint(grant['id'], action['id'], {'submitted': True})
            data.update(generation=grant['generation'], thread=grant['workerThread'])
        try:
            result = self.o.close_work(data)
        except (OSError, ValueError) as error:
            if report and report.get('independent'):
                failure = getattr(error, 'diagnostic', {})
                if failure.get('delivery') == 'not_started':
                    self.o.continuations.checkpoint(grant['id'], action['id'], {})
                raise OSError(str(error)) from error
            raise
        if report:
            if result.get('closed') is not True:
                raise OSError('原關窗未取得可靠完成證據；沒有重送。')
            self.o.continuations.checkpoint(grant['id'], action['id'], {'submitted': True, 'native': result})
            proof = self.o.closure_status(grant)
            if not (proof.get('reliable') and proof.get('absent') and proof.get('generation') == grant['generation']):
                raise OSError('關窗後仍待精確世代回讀；沒有重送。')
            return self.close_receipt(grant, proof, result)
        return self.close_receipt(grant, None, result)

    @staticmethod
    def close_receipt(grant, proof, native):
        return {'verified': bool(proof or native and native.get('closed') is True), 'native': native,
                'closureProof': proof, 'session': grant['session'], 'thread': grant['workerThread'],
                'generation': grant['generation']}
