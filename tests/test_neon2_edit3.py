"""Regressions for the three 1125 variant contracts at the generation boundary."""
import json
import time
import unittest
from collections import Counter
from unittest.mock import patch
from urllib.request import urlopen

from client.Q4_neon2 import runtime as client
from counselor.P4_neon2 import runtime as debate
from counselor.rs_variants import runtime as variants
from runtime import neon_harness as nh, profile_batch
from test_cm_rs_variants import sample
from test_lab import close, fixture, post


class RevisedPipelineTests(unittest.TestCase):
    def test_edit3_retries_only_invalid_speech_and_keeps_secondary_check(self):
        runtime = variants.RUNTIMES['P4_edit3']
        calls = Counter()

        def answer(config, backend, build, event, cancel, system, user, schema, stage, **kwargs):
            calls[stage] += 1
            v = sample(schema)
            if stage in ('draft','revision'):
                self.assertNotIn('followup_updates',schema['properties'])
                self.assertNotIn('events',kwargs['feedback_data'])
                v.update(move='explore', check_turn=2, rupture_turn=2,
                         reaction_check={'kind':'check_in', 'target_turn':2},
                         marker={'found':False,'quote':'','kind':'none'},
                         followup_updates=[{'open_questions':['obsolete id']}], open_questions=['obsolete id'])
                v['selection_reason']['choice']='other_independent'
                if calls[stage] == 1:
                    v['reaction_check']['target_turn'] = 200
                else:
                    self.assertIn('validation_feedback',kwargs['feedback_data'])
            if stage == 'review':
                v['decision'] = 'revise'
            return v, {}
        public = [{'role':r,'content':'공개 발화'} for _ in range(2) for r in ('counselor','client')]
        settings = dict(counselor_version='P4_edit3',counselor_system_prompt=runtime.specification()['system_prompt'])
        with patch.object(variants,'call',answer):
            _, state, _ = runtime.run({},dict(settings=settings,public_dialogue=public),None,None,
                                      lambda *a,**kw:None,lambda:False,None)
        self.assertEqual(calls,dict(working_board=1,attunement=1,progress=1,plan=1,draft=2,review=1,revision=2))
        row = state['records'][0]
        self.assertEqual((row['raw']['check_turn'],row['raw']['rupture_turn']), (0,0))
        self.assertEqual(row['reaction_check'],{'kind':'check_in','target_turn':2})
        self.assertEqual(row['followup_updates'],[])
        self.assertTrue(state['working_board'])

    def test_review_and_trigger(self):
        common = dict(turn=1, inner={'private_position':'비밀'}, episodic_index={
            'private_gist':'긴장을 느꼈던 순간에 관한 자세한 내용'*8, 'tags':['오랫동안 누적된 감정과 부담'], 'status':'partial'})
        ctx = {'records':[common], 'saved':{}, 'profile':{}}
        public = [{'role':'client','content':'네.','turn':1}, {'role':'counselor','content':'오늘은 어떠세요?', 'turn':2}]
        with patch('client.Q4_neon.runtime.inputs',return_value=({},[],[])):
            yes = client.sources(ctx,'provided',public)[0]['episodic_index'][0]
            no = client.sources(ctx,'withheld',public)[0]['episodic_index'][0]
        self.assertEqual(len(yes['private_gist']),35)
        self.assertLessEqual(len(yes['tags'][0]),8)
        self.assertEqual(no,{'turn':1,'public_gist':'네.'})
        draft = {'utterance':'저는 여기까지요.', 'private_position':{'intended_message':'이 생각만요.'}}
        data = client.review_input(draft,public,2)
        self.assertEqual(data['latest_counselor_utterance'],public[-1]['content'])
        self.assertEqual(data['client_draft_utterance'],draft['utterance'])
        for bad in ('거의 움직이지 않고 계셨군요.',public[-1]['content']):
            with self.assertRaises(ValueError):
                client.check_review({'decision':'revise','issue':'범위 왜곡','replacement':bad}, public[-1]['content'])
        good={'decision':'revise','issue':'범위 왜곡','replacement':'저는 이 생각만 잠깐 멈추고 싶어요.'}
        self.assertEqual(client.check_review(good, public[-1]['content']),good)

    def test_signal_rules_and_korean_prose(self):
        dialogues = [{'role':r,'content':t} for _ in range(2) for r,t in
                     [('counselor','많이 답답하셨군요.'),('client','그렇기도 해요.')]]
        public = nh.public_turns(dialogues)
        board={'conversation_mode':'in_session_meta','consecutive_mode_turns':2}
        signals=debate.signals_for(public,board,8,30)
        self.assertEqual({s['kind'] for s in signals},{'meta_loop','no_active_proposal','repeated_reflection'})
        client_first = nh.public_turns([{'role':role,'content':line} for line in
                       ('회사 복도에서 멈췄습니다.', '집에서는 손을 계속 씻었습니다.') for role in ('client', 'counselor')])
        self.assertIn('repeated_reflection', {s['kind'] for s in debate.signals_for(client_first,{},3,30)})
        for text in ('말하기 어려웠겠어요.','저도 그냥 여기 있어요.','반영·질문·제안 모두 없이 짧은 말로 끝낸다'):
            with self.assertRaises(ValueError):
                debate.check_position(dict(strategy='속도에 맞추기',public_basis='공개 대화',
                                      utterance_direction=text,forward_action='범위 협의'),'progress')
        with self.assertRaises(ValueError):
            nh.validate(dict(risk='미세',condition='권장',opponent_detail='단순'),debate.CRITIQUE)

    def test_internal_and_public_language_thresholds(self):
        critique = dict(risk='turn 1에서 서두르면 premature 수용을 유도할 수 있습니다.',
                        opponent_detail='alliance 안은 앞서 정한 범위를 확인합니다.',
                        condition='progress 제안에서 공개 범위만 좁힙니다.')
        self.assertEqual(debate.korean_fields(critique, debate.CRITIQUE), critique)
        board = sample(debate.BOARD)
        board['open_followups'] = ['turn 2에 나온 CBT 기록을 확인한다.']
        debate.korean_fields(board, debate.BOARD)
        for text in ('this contains no Korean', '근거는 we should ask about that again tomorrow', '보류한 이유 必須重新確認'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                debate.korean_fields({**critique, 'risk':text}, debate.CRITIQUE)
        args = dict(strategy='alliance 관점', debate_synthesis='progress 제안을 조정합니다.')
        debate.check_commit(dict(args,utterance='CBT나 ADHD라는 표현 중 어느 게 익숙하세요?'), [], [])
        for speech in ('지금 心情을 돌아보세요.', '괜찮다면 could you explain this again?', 'Only English.'):
            with self.subTest(speech=speech), self.assertRaises(ValueError):
                debate.check_commit(dict(args,utterance=speech), [], [])

    def test_commit_validates_the_spoken_turn_when_signaled(self):
        args = dict(strategy='범위 확인', debate_synthesis='내담자가 정한 범위에서 묻는다.')
        signals = [{'kind':'meta_loop','count':2}]
        speech = '기록 중에서 오늘 함께 볼 부분만 골라 보실래요?'
        previous = [{'role':'counselor','content':speech},{'role':'client','content':'잘 모르겠어요.'}]
        debate.check_commit(dict(args,utterance='네.'), [], previous)
        for bad in ('네.', '그 장면을 말하는 것 자체가 많이 답답하고 어려우셨군요.', speech):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                debate.check_commit(dict(args,utterance=bad), signals, previous)
        debate.check_commit(dict(args,utterance='함께 보는 건 미루고, 혼자 적을 때의 부담만 말씀해 주시겠어요?'), signals, previous)

    def test_batch_fork_and_judge_local_recovery(self):
        server,model,temp = fixture()
        self.addCleanup(close,server,model,temp)
        messages=[]
        action='오늘 회사에서 어느 순간부터 부담스러웠는지 하나만 골라 보실래요?'
        actions = {2: action, 3:'이번 주에 혼자 기록할 수 있는 범위를 같이 정해 볼까요?',
                   4:'공유가 부담스러우면 보여주는 건 미루고 오늘 이야기할 부분만 골라 볼까요?',
                   5:'어제 퇴근하기 직전에 마음에 걸린 장면을 하나 떠올릴 수 있으세요?',
                   6:'오늘 나온 생각 가운데 다음에 다시 다루고 싶은 부분이 있으세요?'}
        commit_modes = set()
        def model_step(h, stage, payload, capture=None):
            user=json.loads(next(m['content'] for m in payload['messages'] if m['role']=='user'))
            messages.append((h.audience,stage,payload))
            names={t['function']['name']:t['function']['parameters'] for t in payload.get('tools',[])}
            if not names:
                schema=payload['structured_outputs']['json']
                v=sample(schema)
                if stage=='review':
                    return dict(decision='keep',issue='없음',replacement='')
                if stage=='progress':
                    v['utterance_direction']=action
                if stage.endswith('critique'):
                    v={k:'상대가 제안한 직장 상황을 구체적으로 함께 점검합니다.' for k in schema['properties']}
                return v
            if stage.startswith('client'):
                if 'inspect_private_turn' in names and user['current_turn']>1 and stage=='client_1':
                    return 'inspect_private_turn',{'turns':[1]}
                name='commit_client_turn'
                v=sample(names[name])
                v['private_position']['withheld_content']='PRIVATE_DETAIL'
                v['episodic_index']['private_gist']='PRIVATE_TRIGGER'
                v['utterance']='네.'
            elif 'update_working_board' in names:
                name='update_working_board'
                v=sample(names[name])
                v['conversation_mode']='in_session_meta'
            else:
                name='commit_counselor_turn'
                v=sample(names[name])
                self.assertEqual(set(names[name]['properties']), {'strategy','debate_synthesis','utterance'})
                self.assertNotIn('forward_clause', payload['messages'][0]['content'])
                signaled = bool(user.get('[RUNTIME_SIGNAL]'))
                commit_modes.add(signaled)
                v['utterance'] = actions[user['current_turn']] if signaled and 'validation_feedback' in user else '네.'
            return name,v
        def get(url):
            with urlopen(f'http://127.0.0.1:{server.server_port}'+url) as response:
                return json.load(response)
        options=get('/api/profile_batch/options')
        self.assertTrue({'P4_edit3','P4_neon2'} <= {r['id'] for r in options['counselors']})
        self.assertIn('Q4_neon2',{r['id'] for r in options['compare']['versions']})
        with patch.object(nh.Harness,'invoke',model_step):
            req=dict(profile_directory=profile_batch.DEFAULT_DIRECTORY,filenames=['gold_ccd_profile_001.json'],
                     mode='compare',compare_version='Q4_neon2',counselor_version='P4_neon2',
                     turns=6,compare_design='fork',fork_turn=2,retries=0,concurrency=1)
            req['counselor_system_prompt'] = debate.specification()['system_prompt'].replace(
                debate.SIGNAL_INSTRUCTION, debate.OLD_SIGNAL_INSTRUCTION)
            job=json.loads(post(server,'/api/profile_batch/create',req))
            post(server,'/api/profile_batch/start',{'id':job['id']})
            end=time.monotonic()+40
            while time.monotonic()<end:
                job=get('/api/profile_batch/job?id='+job['id'])
                if job['status'] not in ('running','stopping'):break
                time.sleep(.1)
        self.assertEqual(job['status'],'completed',job['rows'])
        self.assertEqual(commit_modes, {False, True})
        for r in job['rows']:
            if r['branch']=='common': continue
            detail=get('/api/profile_batch/detail?id='+job['id']+'&session_id='+r['session_id'])
            cp=detail['session']['counselor_checkpoint']
            self.assertEqual(cp['playbook_version'],'gen0')
            self.assertEqual(cp['working_board']['consecutive_mode_turns'],5)
            trace=cp['records'][-1]['pipeline']
            self.assertIn('meta_loop',[s['kind'] for s in trace['runtime_signals']])
            self.assertEqual(trace['debate']['judge']['utterance'],actions[cp['records'][-1]['counselor_turn']])
            self.assertTrue(any(s.get('error') for s in trace['stages'] if s['stage'].startswith('judge')))
        private_read=False
        for role,stage,payload in messages:
            text=json.dumps(payload['messages'],ensure_ascii=False)
            if role in ('withheld','counselor'):
                self.assertNotIn('PRIVATE_',text)
                self.assertNotIn('inspect_private_turn',text)
                self.assertNotIn('inspect_private_turn',[t['function']['name'] for t in payload.get('tools',[])])
            elif stage.startswith('client_') and 'PRIVATE_DETAIL' in text:
                private_read=True
        self.assertTrue(private_read)
