"""Public reaction tracking invariants and frozen-prompt compatibility."""
import copy
import unittest
from unittest.mock import patch
from counselor.P3rs import runtime as base
from counselor.rs_variants import process, followup, process_ids
from counselor.rs_variants.runtime import freeze, RUNTIMES, validate_speech

PUBLIC=[{'role':'counselor','content':'작게 시작해 보면 어떨까요?'},
        {'role':'client','content':'해볼게요. 그런데 못하면 어떡하죠?'}]

def speech(**changes):
    result={'marker':{'found':False,'kind':'none','quote':''},'move':'explore','check_turn':0,'rupture_turn':0,
            'utterance':'작게 시작해 보면 어떨까요? 어떻게 들리세요?',
            'interventions':[{'kind':'suggest','quote':'작게 시작해 보면 어떨까요?'}],
            'reaction_check':{'kind':'none','target_turn':0},'followup_updates':[]}
    return {**result,**changes}

def event():return process.finish([],speech(),[])[0]

def update(e,**changes):
    result={'event_turn':e['event_turn'],'status':'answered','public_response':PUBLIC[1]['content'],
            'confirmed_response':'해볼 의사는 표현함','open_questions':e['open_questions'],
            'related_topics':[],'closed_questions':[],'next_action':'clarify',
            'evidence':[{'turn':1,'role':'client','quote':PUBLIC[1]['content']}]}
    return {**result,**changes}

class ProcessTests(unittest.TestCase):
    def test_composite_speech_records_intervention_independent_of_move(self):
        parsed=speech(reaction_check={'kind':'check_in','target_turn':1})
        validate_speech(parsed,[],process.speech_schema(base.SCHEMA))
        events=process.finish([],parsed,[])
        self.assertEqual(len(events),1)
        self.assertEqual(events[0]['status'],'asked')
        self.assertEqual(events[0]['interventions'][0]['kind'],'suggest')
        row,pending,unchecked=base.record(parsed,[],[],[])
        self.assertTrue(row['check']['is_check'])
        self.assertEqual(base.asked([row]),1)
        self.assertEqual(unchecked,[])
        self.assertEqual(row['move'],'explore')

    def test_unconfirmed_meaning_survives_public_answer_and_topic_change(self):
        e=event();u=update(e,related_topics=['아버지와의 경험'])
        result=process.apply_updates([e],[u],PUBLIC)
        self.assertEqual(result[0]['utterance'],e['utterance'])
        self.assertEqual(process.summary(result)[0]['open_questions'],e['open_questions'])
        self.assertEqual(e['public_response'],'')  # transactional copy
        with self.assertRaises(ValueError):
            process.apply_updates(result,[update(result[0],open_questions=['다른 주제'])],PUBLIC)

    def test_closing_question_requires_public_answer_and_reason(self):
        e=event();q=e['open_questions'][0]
        with self.assertRaises(ValueError):process.apply_updates([e],[update(e,open_questions=[])],PUBLIC)
        closure={'question':q,'reason':'공개 답변으로 충분히 확인함','evidence':[{'turn':1,'role':'client','quote':PUBLIC[1]['content']}]}
        result=process.apply_updates([e],[update(e,open_questions=[],closed_questions=[closure],next_action='finish')],PUBLIC)
        self.assertEqual(process.summary(result),[])
        self.assertEqual(result[0]['closed_questions'],[closure])
        closure['evidence']=[{'turn':1,'role':'counselor','quote':PUBLIC[0]['content']}]
        with self.assertRaises(ValueError):process.apply_updates([e],[update(e,open_questions=[],closed_questions=[closure],next_action='finish')],PUBLIC)

    def test_deferred_question_not_deleted_and_no_forced_disclosure(self):
        e=event();result=process.apply_updates([e],[update(e,status='deferred',next_action='defer')],PUBLIC)
        self.assertEqual(process.summary(result)[0]['open_questions'],e['open_questions'])
        self.assertEqual(result[0]['status'],'deferred')

    def test_required_update_covers_answer_to_old_event_check(self):
        e=event();e.update(last_question_turn=3,updated_after_client_turn=2)
        public=PUBLIC*3
        self.assertEqual(process.required_updates([e],public),[1])
        e['updated_after_client_turn']=3
        self.assertEqual(process.required_updates([e],public),[])

    def test_followup_plan_must_reference_actual_open_question(self):
        e=event();p={'priority':'followup','event_turn':1,'reason':'공개 반응 미확인',
                     'next_focus':'의미 확인','open_question':e['open_questions'][0],'method':'clarify'}
        process.validate_plan(p,[e])
        with self.assertRaises(ValueError):process.validate_plan({**p,'open_question':'일반 개인사'},[e])
        process.validate_plan({**p,'priority':'new_work','event_turn':0,'open_question':'','method':'new_work'},[e])

    def test_tools_cannot_finish_before_update_and_failed_finalize_not_committed(self):
        e=event();snapshot=copy.deepcopy(e);seen=[]
        def run(config,payload,tool,*args):
            prep=config['_prepare_payload'];prep(payload,1)
            seen.append([x['function']['name'] for x in payload['tools']])
            with self.assertRaises(ValueError):tool.call('finish_counselor_utterance',speech())
            u=update(e);del u['open_questions'];del u['closed_questions']
            u.update(question_updates=[],question_closures=[],new_questions=[])
            tool.call('update_event',u)
            prep(payload,2);seen.append([x['function']['name'] for x in payload['tools']])
            tool.call('finish_counselor_utterance',speech(interventions=[]))
        class Backend:upstream=None;stream_events=None;inspect_prompt=None
        builder=lambda config,body,definitions,flag:{'tools':definitions,'messages':body['messages']}
        with patch('counselor.rs_variants.runtime.run_turn',side_effect=run):
            parsed,events,_,_=RUNTIMES['P3rs_tools'].tools_turn({'generation':{}},{'counselor_system_prompt':process.REVISION},
                {'public_dialogue':PUBLIC},{'user':'{{input}}'},[e],PUBLIC,Backend(),builder,lambda *a,**k:None,
                lambda:False,process_ids.speech_schema(base.SCHEMA),True,True)
        self.assertEqual(seen,[['update_event'],['finish_counselor_utterance']])
        self.assertEqual(e,snapshot)
        self.assertEqual(events[0]['confirmed_response'],'해볼 의사는 표현함')

    def test_followup_adjustment_can_revise_original_proposal_with_review(self):
        runtime=RUNTIMES['P3rs_followup'];e=event();seen=[]
        session={'public_dialogue':PUBLIC,'settings':{'counselor_version':'P3rs_followup',
            'counselor_system_prompt':runtime.specification()['system_prompt']},
            'counselor_checkpoint':{'version':'P3rs_followup','events':[e]}}
        def call(config,backend,builder,emit,cancelled,system,user,schema,phase,**kwargs):
            seen.append(phase)
            values={'ledger':{'updates':[]},
                'followup':{'priority':'followup','event_turn':1,'reason':'제안 부담 조정',
                    'next_focus':'부담을 낮추는 기존 제안 조정','question_id':'q1_1','method':'adjust'},
                'main':speech(move='suggest',utterance='시도 범위를 더 작게 정해도 괜찮겠어요.',
                    interventions=[{'kind':'suggest','quote':'시도 범위를 더 작게 정해도 괜찮겠어요.'}]),
                'focus_review':{'decision':'keep','reason':'기존 제안 부담을 조정함','correction':''}}
            return values[phase],{}
        with patch('counselor.rs_variants.runtime.call',side_effect=call):
            text,checkpoint,usage=runtime.run({},session,None,None,lambda *a,**k:None,lambda:False,None)
        self.assertEqual(seen,['ledger','followup','main','focus_review'])
        self.assertEqual(checkpoint['records'][-1]['focus_review']['decision'],'keep')
        self.assertEqual(checkpoint['records'][-1]['pipeline']['llm_calls'],4)
        self.assertEqual(session['counselor_checkpoint']['events'],[e])

    def test_old_frozen_followup_bundle_does_not_require_new_review(self):
        request={'counselor_version':'P3rs_followup','rs_prompt_bundle':{k:'old' for k in ['system','user','ledger','followup']}}
        freeze(request)
        self.assertNotIn('focus_review',request['rs_prompt_bundle'])
        self.assertNotIn('interventions',followup.speech_schema(base.SCHEMA)['properties'])
        request['rs_prompt_bundle']['system']=process.REVISION
        with self.assertRaises(ValueError):freeze(request)

if __name__=='__main__':unittest.main()
