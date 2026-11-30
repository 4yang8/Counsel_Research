"""Correction hints stay inside one actor/step/stage; no real model calls."""
import copy
from contextvars import copy_context
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import patch
from urllib.request import urlopen

from runtime import retry_feedback as rf,profile_batch
from storage import batch_store
from test_lab import fixture,close,post
from test_cm_rs_variants import VariantModel
from counselor.rs_variants import process_ids as process
from counselor.rs_variants.runtime import RUNTIMES,evidence_ok


def session(actor='counselor',step=3):return {'next_actor':actor,'steps':[{}]*(step-1)}
def payload():return {'messages':[{'role':'system','content':'기존 지침'},{'role':'user','content':'{"public_dialogue":[]}'}]}
def fail(stage,message):
    try:
        with rf.stage(stage):raise ValueError(message)
    except ValueError:pass


class RetryFeedbackTests(unittest.TestCase):
    def test_accumulate_deduplicate_and_append_without_changing_input(self):
        log=[];s=session();original=payload()
        with rf.bind(s,lambda *a,**k:log.append((a,k))) as ctx:
            fail('ledger','공개 반응 갱신 대상이 없거나 중복됐습니다.')
            fail('ledger','기존 미확인점을 삭제/변경할 때는 각 종료 근거가 필요합니다.')
            fail('ledger','공개 반응 갱신 대상이 없거나 중복됐습니다.')
            req=payload();rf.inject(req,'ledger',{'events':[],'public_dialogue':[]});rf.inject(req,'ledger')
            self.assertEqual(req['messages'][:2],original['messages']);self.assertEqual(len(req['messages']),3)
            self.assertEqual(len(ctx.snapshot()['stages']['ledger']),2)
            self.assertIn('closed_questions',req['messages'][-1]['content'])
            self.assertIn('updates=[]',req['messages'][-1]['content'])
            untouched=payload();rf.inject(untouched,'main');self.assertEqual(untouched,original)
        self.assertEqual(sum(a[0]=='retry_feedback_added' for a,k in log),2)
        outside=payload();rf.inject(outside,'ledger');self.assertEqual(outside,original)

    def test_actor_step_and_resume_isolation(self):
        s=session()
        with rf.bind(s,lambda *a,**k:None) as c:
            fail('main','선택한 후보와 최종 행동/대상이 다릅니다.')
            s[rf.FIELD]=c.snapshot()
        for actor,step,expected in [('counselor',3,3),('client',3,2),('counselor',4,2)]:
            other={**session(actor,step),rf.FIELD:s[rf.FIELD]}
            with rf.bind(other,lambda *a,**k:None):
                p=payload();rf.inject(p,'main');self.assertEqual(len(p['messages']),expected)

    def test_parallel_stages_and_sessions_do_not_leak(self):
        def worker(name):
            fail(name,'관찰 근거의 턴 또는 인용이 공개 대화와 다릅니다.')
            p=payload();rf.inject(p,name);return p
        with rf.bind(session(),lambda *a,**k:None) as ctx:
            with ThreadPoolExecutor(2) as ex:
                results=[ex.submit(copy_context().run,worker,n) for n in ('intervention','checking')]
                self.assertTrue(all(len(f.result()['messages'])==3 for f in results))
            self.assertEqual(set(ctx.snapshot()['stages']),{'intervention','checking'})
            def other_session():
                with rf.bind(session('client'),lambda *a,**k:None) as c:return c.snapshot()
            with ThreadPoolExecutor(1) as ex:self.assertEqual(ex.submit(other_session).result()['stages'],{})

    def test_nested_scope_keeps_real_stage_and_ignores_transport_storage(self):
        with rf.bind(session(),lambda *a,**k:None) as c:
            try:
                with rf.stage('main'):
                    with rf.stage('checking'):raise ValueError('관찰 근거의 턴 또는 인용이 공개 대화와 다릅니다.')
            except ValueError:pass
            self.assertEqual(set(c.snapshot()['stages']),{'checking'})
            for error in (OSError('disk full'),ValueError('Connection refused'),ValueError('vLLM 스트림이 완료 신호 없이 끊겼습니다.'),ValueError('cm 상태가 다른 실행에 의해 변경됐습니다.')):
                self.assertIsNone(rf.classify(error))

    def test_json_and_client_state_rules_do_not_invent_new_constraints(self):
        code,message=rf.classify(json.JSONDecodeError('bad json','{',1));self.assertEqual(code,'json')
        code,message=rf.classify(ValueError('상태 갱신은 기존 사건만 한 번씩 지정하세요: []'))
        self.assertEqual(code,'state_updates');self.assertIn('new_events',message)
        code,message=rf.classify(ValueError('배경 후보 목록에 있는 ID만 선택하세요.'))
        self.assertEqual(code,'router')

    def test_real_validator_still_rejects_and_ranges_use_current_input(self):
        with rf.bind(session(),lambda *a,**k:None) as c:
            with self.assertRaises(ValueError):rf.checked('checking',evidence_ok,[{'role':'client','turn':9,'quote':'made up'}],[{'role':'client','content':'안녕하세요'}])
            p=payload();rf.inject(p,'checking',{'public_dialogue':[{'role':'client','content':'안녕하세요'}]})
            self.assertIn('client 1~1턴',p['messages'][-1]['content']);self.assertNotIn('made up',p['messages'][-1]['content'])
            with self.assertRaises(ValueError):rf.checked('ledger',process.apply_updates,[],[{'event_turn':2}],[])


class RetryBatchTests(unittest.TestCase):
    def setUp(self):
        VariantModel.requests=[];VariantModel.fail_review=False;VariantModel.bad_reaction=None;VariantModel.reaction_attempts=0
        VariantModel.bad_inner=False;VariantModel.inner_attempts=0;VariantModel.fail_item_update_turn=0
        self.server,self.model,self.temp=fixture(model_handler=VariantModel)
    def tearDown(self):
        for w in self.server.batch_workers.values():w['flag'].set();w['thread'].join(10)
        close(self.server,self.model,self.temp)
    def job(self,client='Q3cm_state',counselor='P3rs_ledger',retries=0):
        return json.loads(post(self.server,'/api/profile_batch/create',{'profile_directory':profile_batch.DEFAULT_DIRECTORY,
          'filenames':['gold_ccd_profile_001.json'],'mode':'compare','compare_version':client,'counselor_version':counselor,
          'turns':3,'fork_turn':2,'concurrency':1,'retries':retries}))
    def start_wait(self,jid):
        post(self.server,'/api/profile_batch/start',{'id':jid})
        deadline=time.monotonic()+45
        while time.monotonic()<deadline:
            job=profile_batch.read(self.server,jid)
            if job['status'] not in ('running','stopping'):return job
            time.sleep(.03)
        self.fail('timeout')
    def docs(self,job):
        folder=profile_batch.directory(self.server,job['id'])
        return [batch_store.read_document(folder/r['dialogue_file']) for r in job['rows'] if r.get('session_id')]

    def test_manual_resume_persists_hints_and_success_resets_them(self):
        job=self.job();original=process.apply_updates;bad={'on':True}
        def reject(events,updates,public):
            if bad['on']:raise ValueError('기존 미확인점을 삭제/변경할 때는 각 종료 근거가 필요합니다.')
            return original(events,updates,public)
        with patch.object(process,'apply_updates',side_effect=reject):
            failed=self.start_wait(job['id']);self.assertEqual(failed['status'],'failed')
            common=self.docs(failed)[0];self.assertIn('ledger',common['session'][rf.FIELD]['stages'])
            prefix=copy.deepcopy(common['session']['public_dialogue']);settings=copy.deepcopy(common['session']['settings'])
            bad['on']=False
            done=self.start_wait(job['id']);self.assertEqual(done['status'],'completed',done['rows'])
        ds=self.docs(done);common=next(d for d in ds if d['session']['compare']['branch']=='common')
        self.assertEqual(common['session']['public_dialogue'][:len(prefix)],prefix)
        self.assertEqual(common['session']['settings'],settings)
        self.assertTrue(all(rf.FIELD not in d['session'] for d in ds))
        hinted=[c for d in ds for a in d['model_attempts'] for c in a['model_calls'] if any(m.get('role')=='user' and m.get('content','').startswith(rf.HEADER) for m in c['request']['messages'])]
        self.assertTrue(hinted);self.assertEqual({c['agent'] for c in hinted},{'ledger'})
        for d in ds:
            for a in d['model_attempts']:
                if a['actor']=='client':self.assertFalse(any(rf.HEADER in str(c['request']) for c in a['model_calls']))
        self.assertTrue(any(a.get('retry_feedback') for d in ds for a in d['model_attempts']))

    def test_outer_retries_accumulate_different_errors_only_for_ledger(self):
        job=self.job(retries=2);original=process.apply_updates;count=[0]
        def reject(events,updates,public):
            count[0]+=1
            if count[0]==1:raise ValueError('공개 반응 갱신 대상이 없거나 중복됐습니다.')
            if count[0]==2:raise ValueError('기존 미확인점을 삭제/변경할 때는 각 종료 근거가 필요합니다.')
            return original(events,updates,public)
        with patch.object(process,'apply_updates',side_effect=reject):done=self.start_wait(job['id'])
        self.assertEqual(done['status'],'completed',done['rows'])
        ds=self.docs(done);failed=[a for d in ds for a in d['model_attempts'] if a['status']=='failed']
        self.assertEqual(len(failed),2)
        notes=[m['content'] for d in ds for a in d['model_attempts'] for c in a['model_calls'] for m in c['request']['messages'] if m.get('role')=='user' and m.get('content','').startswith(rf.HEADER)]
        self.assertEqual(len(notes),2);self.assertIn('updates=[]',notes[1]);self.assertIn('closed_questions',notes[1])

    def test_client_local_repair_and_manual_resume_keep_stage_boundaries(self):
        VariantModel.bad_reaction='always'
        job=self.job(client='Q3cm_strict',counselor='P3rs_dual')
        failed=self.start_wait(job['id']);self.assertEqual(failed['status'],'failed')
        common=self.docs(failed)[0];self.assertEqual(set(common['session'][rf.FIELD]['stages']),{'reaction'})
        VariantModel.bad_reaction=None
        done=self.start_wait(job['id']);self.assertEqual(done['status'],'completed',done['rows'])
        ds=self.docs(done);hinted=[]
        for d in ds:
            self.assertNotIn(rf.FIELD,d['session'])
            for a in d['model_attempts']:
                for c in a['model_calls']:
                    if rf.HEADER in str(c['request']):hinted.append((a['actor'],c['agent']))
        self.assertTrue(hinted);self.assertEqual(set(hinted),{('client','reaction')})


    def test_dual_candidate_error_is_returned_to_that_agent_only(self):
        import counselor.rs_variants.runtime as rs
        job=self.job(counselor='P3rs_dual',retries=1);original=rs.evidence_ok;calls=[0]
        def reject(items,public,*,allow_close_quote=False):
            calls[0]+=1
            if calls[0]==1:raise ValueError('관찰 근거의 턴 또는 인용이 공개 대화와 다릅니다.')
            return original(items,public,allow_close_quote=allow_close_quote)
        with patch.object(rs,'evidence_ok',side_effect=reject):done=self.start_wait(job['id'])
        self.assertEqual(done['status'],'completed',done['rows'])
        hinted=[c['agent'] for d in self.docs(done) for a in d['model_attempts'] for c in a['model_calls'] if rf.HEADER in str(c['request'])]
        self.assertEqual(hinted,['intervention'])

    def test_tools_internal_repair_gets_accumulated_note_without_extra_outer_retry(self):
        job=self.job(counselor='P3rs_tools',retries=0);original=process.apply_updates;bad=[True]
        def reject(events,updates,public):
            if updates and bad[0]:
                bad[0]=False
                raise ValueError('기존 미확인점을 삭제/변경할 때는 각 종료 근거가 필요합니다.')
            return original(events,updates,public)
        with patch.object(process,'apply_updates',side_effect=reject):done=self.start_wait(job['id'])
        self.assertFalse(bad[0]);self.assertEqual(done['status'],'completed',done['rows'])
        ds=self.docs(done)
        self.assertFalse(any(a['status']=='failed' for d in ds for a in d['model_attempts']))
        notes=[e for d in ds for a in d['model_attempts'] for e in a.get('retry_feedback',[]) if e['type']=='retry_feedback_applied']
        self.assertTrue(notes);self.assertEqual({e['stage'] for e in notes},{'main_tools'})
        hinted=[c for d in ds for a in d['model_attempts'] for c in a['model_calls'] if rf.HEADER in str(c['request'])]
        self.assertTrue(hinted)
        for c in hinted:self.assertEqual(sum(m.get('role')=='user' and m.get('content','').startswith(rf.HEADER) for m in c['request']['messages']),1)
