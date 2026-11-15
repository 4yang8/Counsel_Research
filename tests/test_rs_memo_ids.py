"""Stable question identity, explicit adoption, and resumed frozen contracts."""
import copy
import json
import unittest
from unittest.mock import patch
from counselor.P3rs import runtime as base
from counselor.rs_variants import process_ids as ids
from counselor.rs_variants.runtime import RUNTIMES
from runtime import retry_feedback as rf
from runtime.experiment_schema import validate
from test_rs_process import PUBLIC, event, speech


def update(**kw):
    return {**{'event_turn':1,'status':'answered','public_response':PUBLIC[1]['content'],
               'confirmed_response':'해볼 의사는 표현함','related_topics':[],
               'question_updates':[],'question_closures':[],'new_questions':[],
               'next_action':'clarify','evidence':[{'turn':1,'role':'client','quote':PUBLIC[1]['content']}]}, **kw}


def candidates():
    return {'intervention':{'action':'suggest','target_turn':0},
            'checking':{'action':'none','target_turn':0,'response_assessment':{
                'event_turn':1,'unconfirmed_parts':['부담의 의미']}}}


def decision(**kw):
    return {'selected':'intervention','mode':'direct','reason':'현재 상황',
            'modification_reason':'','deferred_reason':'지금은 실행 부담을 낮출 필요',**kw}


class MemoIdTests(unittest.TestCase):
    def test_migrate_copy_idempotent_and_preserve_old_closures(self):
        old=event();old['closed_questions']=[{'question':'지난 질문','reason':'확인',
                                             'evidence':update()['evidence']}]
        original=copy.deepcopy(old);e=ids.normalize([old])[0]
        self.assertEqual(old,original);self.assertEqual(ids.normalize([e]),[e])
        self.assertEqual([q['question_id'] for q in e['question_items']],['q1_1','q1_2'])
        self.assertEqual([q['status'] for q in e['question_items']],['closed','open'])
        self.assertEqual(e['closed_questions'][0]['question'],'지난 질문')
        self.assertNotIn('question_items',old)

    def test_refinement_keeps_identity_without_closure(self):
        e=event();original=copy.deepcopy(e)
        result=ids.apply_updates([e],[update(question_updates=[{'question_id':'q1_1','text':'동의인지 부담인지'}])],PUBLIC)[0]
        self.assertEqual(result['open_questions'],['동의인지 부담인지'])
        self.assertEqual(result['closed_questions'],[])
        self.assertEqual(result['question_items'][0]['question_id'],'q1_1')
        self.assertEqual(result['question_items'][0]['history'][0]['text'],e['open_questions'][0])
        self.assertEqual(e,original)
        again=ids.apply_updates([result],[update()],PUBLIC)[0]
        self.assertEqual(again['question_items'],result['question_items'])
        self.assertNotIn('history',ids.summary([result])[0]['question_items'][0])

    def test_omission_does_not_delete_and_finish_requires_no_remaining(self):
        result=ids.apply_updates([event()],[update()],PUBLIC)
        self.assertEqual(result[0]['open_questions'],event()['open_questions'])
        with self.assertRaises(ValueError):ids.apply_updates(result,[update(next_action='finish')],PUBLIC)
        result=ids.apply_updates(result,[update(status='deferred',next_action='defer')],PUBLIC)
        self.assertEqual(ids.summary(result)[0]['question_items'][0]['status'],'open')

    def test_close_requires_client_evidence_and_ids_never_reused(self):
        closure={'question_id':'q1_1','reason':'공개 답변으로 확인','evidence':update()['evidence']}
        for change in ({'reason':''},{'evidence':[]},{'evidence':[{'turn':1,'role':'counselor','quote':PUBLIC[0]['content']}]}):
            with self.assertRaises(ValueError):ids.apply_updates([event()],[update(question_closures=[{**closure,**change}],next_action='finish')],PUBLIC)
        result=ids.apply_updates([event()],[update(question_closures=[closure],next_action='finish')],PUBLIC)
        self.assertEqual(ids.summary(result),[])
        self.assertEqual(result[0]['closed_questions'][0]['question_id'],'q1_1')
        result=ids.apply_updates(result,[update(new_questions=['새로 생긴 우려'])],PUBLIC)
        self.assertEqual(result[0]['question_items'][-1]['question_id'],'q1_2')
        for qid in ('q1_1','q2_1','absent'):
            with self.assertRaises(ValueError):ids.apply_updates(result,[update(question_updates=[{'question_id':qid,'text':'수정'}])],PUBLIC)

    def test_invalid_patch_is_atomic(self):
        old=ids.normalize([event()]);snapshot=copy.deepcopy(old)
        q={'question_id':'q1_1','text':'수정'}
        for kwargs in ({'question_updates':[q,q]},
                       {'question_updates':[q],'question_closures':[{'question_id':'q1_1','reason':'닫기','evidence':update()['evidence']}]},
                       {'new_questions':[old[0]['open_questions'][0]]}):
            with self.assertRaises(ValueError):ids.apply_updates(old,[update(**kwargs)],PUBLIC)
            self.assertEqual(old,snapshot)

    def test_new_event_finish_and_plan_use_stable_id(self):
        result=ids.finish([],speech(),[])
        self.assertEqual(result[0]['question_items'][0]['question_id'],'q1_1')
        p={'priority':'followup','event_turn':1,'reason':'현재 우려','next_focus':'반응',
           'question_id':'q1_1','method':'clarify'}
        ids.validate_plan(p,result)
        with self.assertRaises(ValueError):ids.validate_plan({**p,'question_id':'q1_2'},result)
        ids.validate_plan({**p,'priority':'new_work','event_turn':0,'question_id':'','method':'new_work'},result)

    def test_adoption_direct_modified_and_independent(self):
        cs=candidates();s=speech(move='suggest',selection_reason=decision())
        validate(s,ids.speech_schema(base.SCHEMA,True));ids.validate_decision(s,cs)
        with self.assertRaises(ValueError):ids.validate_decision({**s,'move':'task'},cs)
        modified={**s,'move':'task','selection_reason':decision(mode='modified',modification_reason='제안을 실천 과제로 구체화')}
        ids.validate_decision(modified,cs)
        with self.assertRaises(ValueError):ids.validate_decision({**modified,'selection_reason':decision(mode='modified')},cs)
        ids.validate_decision({**s,'move':'empathy','selection_reason':decision(selected='other',mode='independent')},cs)
        with self.assertRaises(ValueError):ids.validate_decision({**s,'selection_reason':decision(selected='checking',mode='modified',modification_reason='새 확인')},cs)

    def test_defer_is_based_on_actual_check_not_candidate_label(self):
        cs=candidates();cs['checking'].update(action='check_in',target_turn=1)
        s=speech(move='empathy',selection_reason=decision(selected='checking',mode='modified',
                    modification_reason='확인 대신 공감',deferred_reason=''))
        with self.assertRaises(ValueError):ids.validate_decision(s,cs)
        s['reaction_check']={'kind':'check_in','target_turn':1}
        ids.validate_decision(s,cs)

    def test_frozen_20261114_session_upgraded_only_on_new_commit(self):
        runtime=RUNTIMES['P3rs_ledger'];e=event();seen=[]
        # Explicit frozen bundle proves resume does not depend on reloading prompt files.
        settings={'counselor_version':'P3rs_ledger','counselor_system_prompt':'<!-- process_revision: 20261114 -->',
                  'rs_prompt_bundle':{'system':'old','user':'{{input}}','ledger':'기존 문구를 유지하세요.'}}
        session={'public_dialogue':PUBLIC,'settings':settings,
                 'counselor_checkpoint':{'version':'P3rs_ledger','events':[e],'records':[]}}
        snapshot=copy.deepcopy(session)
        def call(config,backend,builder,emit,cancelled,system,user,schema,phase,**kwargs):
            data=json.loads(user);seen.append((phase,system,data,schema))
            self.assertIn('20261115',system)
            if phase=='ledger':
                self.assertEqual(data['events'][0]['question_items'][0]['question_id'],'q1_1')
                return {'updates':[update(question_updates=[{'question_id':'q1_1','text':'실행 부담의 의미'}])]},{}
            self.assertEqual(data['events'][0]['open_questions'],['실행 부담의 의미'])
            return speech(interventions=[]),{}
        with patch('counselor.rs_variants.runtime.call',side_effect=call):
            _,cp,_=runtime.run({},session,None,None,lambda *a,**k:None,lambda:False,None)
        self.assertEqual(session,snapshot)
        self.assertEqual(cp['records'][-1]['process_revision'],'20261115')
        self.assertEqual(cp['events'][0]['question_items'][0]['text'],'실행 부담의 의미')
        self.assertEqual([x[0] for x in seen],['ledger','main'])

    def test_tool_update_returns_allocated_id_for_final_stage(self):
        seen=[]
        def run(config,payload,tool,*args):
            config['_prepare_payload'](payload,1)
            out=tool.call('update_event',update(new_questions=['실행 방식의 부담']))['structuredContent']
            seen.append(out)
            config['_prepare_payload'](payload,2)
            final=speech(interventions=[],followup_updates=[update(question_updates=[
                {'question_id':out['updated_event']['question_items'][-1]['question_id'],'text':'실행 시간의 부담'}])])
            tool.call('finish_counselor_utterance',final)
        class Backend:upstream=None;stream_events=None;inspect_prompt=None
        builder=lambda config,body,definitions,flag:{'tools':definitions,'messages':body['messages']}
        with patch('counselor.rs_variants.runtime.run_turn',side_effect=run):
            parsed,events,_,_=RUNTIMES['P3rs_tools'].tools_turn({'generation':{}},
                {'counselor_system_prompt':'process_revision: 20261114'}, {'public_dialogue':PUBLIC},
                {'user':'{{input}}'},ids.normalize([event()]),PUBLIC,Backend(),builder,
                lambda *a,**k:None,lambda:False,ids.speech_schema(base.SCHEMA),True,True)
        self.assertEqual(seen[0]['updated_event']['question_items'][-1]['question_id'],'q1_2')
        result=ids.finish(events,parsed,PUBLIC)
        self.assertEqual(result[0]['question_items'][-1]['text'],'실행 시간의 부담')
        self.assertEqual(len(result[0]['question_items']),2)

    def test_old_retry_advice_is_rendered_with_current_contract(self):
        s={'next_actor':'counselor','steps':[]}
        with rf.bind(s,lambda *a,**k:None):
            for message in ('기존 미확인점을 삭제/변경할 때는 각 종료 근거가 필요합니다.',
                            '선택한 후보와 최종 행동/대상이 다릅니다.'):
                try:
                    with rf.stage('main'):raise ValueError(message)
                except ValueError:pass
            p={'messages':[]};rf.inject(p,'main',{'memo_contract':'20261115'})
            note=p['messages'][0]['content']
            self.assertIn('question_updates',note);self.assertIn('mode=modified',note)
            self.assertNotIn('문구 구체화도 변경입니다',note)
            self.assertNotIn('수정했다면 selected=other',note)

if __name__=='__main__':unittest.main()
