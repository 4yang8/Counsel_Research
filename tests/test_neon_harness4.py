"""Opt-in policies and a 30-turn independent batch through both counselor paths."""
import json
import time
import unittest
from unittest.mock import patch
from urllib.request import urlopen

from client.Q4_neon6_harness4.runtime import VOICE_FALLBACK, check_persona_voice, speech_input
from counselor.P4_neon7_harness3.runtime import DecisionCounselor as PreviousCounselor
from counselor.P4_neon7_harness4.runtime import DecisionCounselor
from counselor.clinical_skills.loader import load_skill, select_clinical_skill, skill_catalog
from counselor.proposal_routing import route
from counselor.rs_variants import runtime as rs
from runtime import harness_primitives as hp, neon_harness as nh, profile_batch
from runtime.session_farewell import check_early_goodbye
from storage import batch_store
from test_cm_rs_variants import VariantModel, sample
from test_lab import close, fixture, post


CLIENT = 'Q4_neon6_harness4'
EDIT = 'P4_edit7_harness3'
NEON = 'P4_neon7_harness4'
LONG = ('그 말을 먼저 꺼내기가 어려우셨겠어요. 퇴근하기 전에 두 분이 사무실에 '
        '함께 계셨을 때 어떤 이야기를 하고 싶으셨는지 떠오르는 만큼 들려주시겠어요?')
SENDOFF = ('지금 중요한 일정이 눈앞에 있으니 신경이 많이 쓰일 것 같아요. '
           '준비를 서두르다가 놓친 물건이 없는지 한번 살펴보시고, 촬영 잘 하고 오세요.')
TONE = '조금 까칠하게, 그래도 내 얘기부터 차분하게 꺼내고 상대가 대답할 때까지 기다렸다가 다시 단호하게 답하기'


class PolicyTests(unittest.TestCase):
    def test_gapless_compaction_and_legacy_projection(self):
        saved = {}
        for turn in range(15, 29):
            transcript = [dict(turn=i, role='counselor', content=str(i)) for i in range(1, turn+1)]
            previous = saved
            thread, saved, event = hp.public_thread(
                transcript, turn, previous, lambda _: dict(session_compaction='이전 공개 대화'), gapless_window=True)
            through = saved['compacted_through_turn']
            window = [r['turn'] for r in thread['[Recent Dialogue Window]']]
            self.assertEqual(list(range(1, through+1))+window, list(range(1, turn+1)))
            self.assertEqual(event['compaction_triggered'], turn in (15,21,27))
            legacy, _, _ = hp.public_thread(transcript, turn, saved)
            self.assertEqual(legacy['[Recent Dialogue Window]'], transcript[-10:])
        preview, _, _ = hp.public_thread(transcript, turn, {}, gapless_window=True)
        self.assertEqual(preview['[Recent Dialogue Window]'], transcript)

    def test_note_caps(self):
        for private, kind, prefix, cap, resolved_cap in (
            (True, 'boundary', 'N', 15, 6), (False, 'open_thread', 'C', 10, 3)
        ):
            with self.subTest(private=private):
                options = dict(private=private, protect_early_core=private,
                               cap_override=cap, resolved_cap_override=resolved_cap)
                notes = []
                for turn in range(1, cap+1):
                    notes, _, _ = hp.apply_note_ops(notes, [dict(op='add',kind=kind,content='마음')], turn, **options)
                self.assertEqual(len(notes), cap)
                self.assertEqual(notes[0]['id'], prefix+'1')
                for i in range(1, resolved_cap+2):
                    notes, _, _ = hp.apply_note_ops(notes, [dict(op='resolve',id=f'{prefix}{i}',resolution_note='부담이 줄었다')],
                                                    cap+i, **options)
                self.assertEqual(sum(n['status']=='resolved' for n in notes), resolved_cap)
                default, _, _ = hp.apply_note_ops(notes, [], 30, private=private)
                self.assertLessEqual(len(default), 8 if private else 6)

    def test_sendoff_only_opt_in(self):
        for speech in ('촬영 하고 오세요', '잘 다녀오세요.', '네, 가보세요', '촬영 하고 올게요', '다녀올게요'):
            check_early_goodbye(speech)
            with self.assertRaisesRegex(ValueError, '배웅'):
                check_early_goodbye(speech, include_sendoff=True)
        for speech in ('다녀오셔서 기분이 어땠어요?', '시간 날 때 생각해 보세요.',
                       '“촬영 하고 오세요.”라고 하셨어요.', '그때 가보세요라고 했어요.',
                       '이건 일단 두고 갈게요.', '내일 병원에 갈게요.'):
            check_early_goodbye(speech, include_sendoff=True)

    def test_clock_and_skill_defaults(self):
        prior = dict(active_proposals=[dict(status='accepted')])
        self.assertEqual(route([],prior,[],30,30)['route_reasons'], ['closing_window'])
        self.assertEqual(route([],prior,[],30,30,allow_closing=False)['route'], 'fast')
        decision = dict(current_turn=30, planned_turns=30, route='fast', route_reasons=[],runtime_stall_signals=[])
        self.assertEqual(select_clinical_skill(decision,''), 'delayed_disclosure_and_closing')
        skill = select_clinical_skill(decision,'',ongoing=True,deepening_v2=True)
        self.assertEqual(skill,'life_scene_deepening_v2')
        self.assertEqual(load_skill(skill,deepening_v2=True),
                         load_skill('life_scene_deepening',deepening_v2=True))
        self.assertIn('손 위치',load_skill(skill,deepening_v2=True))
        self.assertNotIn(skill,{row['id'] for row in skill_catalog()})
        self.assertNotIn('delayed_disclosure_and_closing',
                         {row['id'] for row in skill_catalog(ongoing=True,deepening_v2=True)})

    def test_signal_filters_preserve_real_work_and_four_turn_cooldown(self):
        agent = DecisionCounselor()
        saturation = dict(kind='proposal_tuning_saturated')
        revisit = dict(kind='revisit_opportunity')
        stale = dict(kind='decision_point_needed',unchanged_six_turns=True,no_substantive_work=False,mirrored_turns=0)
        records = [dict(counselor_turn=20,pipeline=dict(runtime_signals=[revisit]))]
        with patch.object(PreviousCounselor, 'extra_signals', return_value=[saturation,revisit,stale]):
            self.assertEqual(agent.extra_signals([],{},records,24),[saturation])
            self.assertEqual(agent.extra_signals([],{},records,25),[saturation,revisit])
        for reason in (dict(no_substantive_work=True),dict(mirrored_turns=4)):
            genuine = {**stale,**reason}
            with patch.object(PreviousCounselor, 'extra_signals', return_value=[saturation,genuine]):
                self.assertEqual(agent.extra_signals([],{},[],25),[saturation,genuine])

    def test_persona_and_tone_cue(self):
        for voice in ('방어기제를 쓴다.', '불신 스키마가 있다.', '천천히 말한다. 자신감도 있다.'):
            with self.assertRaises(ValueError):
                check_persona_voice(dict(persona_voice=voice))
        inner = dict(private_position=dict(intended_message='더 얘기한다',withheld_content=''),
                     response_plan=dict(action=TONE+'. 그다음은 별개다.'))
        data = {'session_progress':{}, '[Recent Dialogue Window]':[]}
        speech = speech_input({}, data, inner, '천천히 말한다.')
        self.assertEqual(speech['tone_cue'], TONE[:48].strip())
        self.assertIn(',',speech['tone_cue'])
        self.assertEqual(speech['persona_voice'], '천천히 말한다.')


class BatchTests(unittest.TestCase):
    def test_new_versions_through_matrix(self):
        server, model, temp = fixture(model_handler=VariantModel)
        self.addCleanup(close, server, model, temp)

        def get(path):
            with urlopen(f'http://127.0.0.1:{server.server_port}'+path) as response:
                return json.load(response)

        options = get('/api/profile_batch/options')
        self.assertIn(CLIENT, {r['id'] for r in options['compare']['versions']})
        self.assertTrue({EDIT,NEON} <= {r['id'] for r in options['counselors']})
        persona_inputs = []

        def observe_public(data):
            nh.public_only(data)
            self.assertNotIn('비밀표식', nh.encode(data))

        def observe_skill(data):
            if '[Active Clinical Skill]' in data:
                skill = data['[Active Clinical Skill]']
                self.assertNotEqual(skill['id'], 'delayed_disclosure_and_closing')
                self.assertNotEqual(skill['id'], 'life_scene_deepening')
                if skill['id'] == 'life_scene_deepening_v2':
                    self.assertIn('손 위치',skill['guidance'])
            if 'session_progress' in data:
                self.assertEqual(data['session_progress']['phase_hint'],'회기 진행 중')

        def board_result(schema):
            board = sample(schema)
            proposal = sample(schema['properties']['active_proposals']['items'])
            proposal.update(proposal='퇴근 전에 잠깐 기록하기', status='accepted', work_kind='실행 과제')
            board['active_proposals'] = [proposal]
            return board

        def invoke(h, stage, payload, capture=None):
            data = json.loads(payload['messages'][1]['content'])
            tools = {t['function']['name']: t['function']['parameters'] for t in payload.get('tools', [])}
            if h.audience != 'provided' or stage in ('compaction','persona_voice'):
                observe_public(data)
                self.assertNotIn('inspect_private_turn', tools)
            observe_skill(data)
            if stage.startswith('client_'):
                value = sample(tools['stage_client_inner'])
                value['response_plan']['action'] = TONE
                return 'stage_client_inner', value
            if stage.startswith('judge_'):
                self.assertIn('[Active Clinical Skill]', data)
                if 'load_clinical_skill' in tools:
                    self.assertNotIn('delayed_disclosure_and_closing',tools['load_clinical_skill']['properties']['skill_id']['enum'])
                if 'update_working_board' in tools:
                    return 'update_working_board', board_result(tools['update_working_board'])
                value = sample(tools['commit_counselor_turn'])
                value['utterance'] = {29:SENDOFF,30:'오늘 동료분에게 다시 말을 걸어 보셨는지 기억나세요?'}.get(data['current_turn'],LONG)
                return 'commit_counselor_turn', value
            value = sample(payload['structured_outputs']['json'])
            if stage == 'persona_voice':
                persona_inputs.append({k:v for k,v in data.items() if k!='validation_feedback'})
                value['persona_voice'] = '스키마를 억제한다.'
            elif stage == 'speech':
                self.assertEqual(data['persona_voice'],VOICE_FALLBACK)
                self.assertEqual(data['tone_cue'],TONE[:48].strip())
                turn = data['session_progress']['current_turn']
                value['utterance'] = '촬영 하고 올게요' if turn==30 else '혼자 보고 싶어요.'
            elif stage == 'review':
                value.update(decision='keep',issue='없음',replacement='')
            elif stage == 'state':
                turn = data['session_progress']['current_turn']
                value['episodic_index']['private_gist'] = '비밀표식'
                content = '의뢰인' if turn==2 and 'validation_feedback' not in data else '비밀표식'
                value['note_ops'] = [dict(op='add',kind='boundary' if turn<=4 else 'event_memory',content=content)]
            elif stage in ('intervention_designer','scope_negotiator'):
                value['utterance_direction'] = '퇴근 전에 어떤 일이 있었나요?'
            elif stage.endswith('_critique'):
                value = {key:'직장에서 겪은 구체적인 일을 더 살펴봅니다.' for key in value}
            return value

        def edit_call(config,backend,builder,event,cancel,system,user,schema,stage,**kwargs):
            data=kwargs['feedback_data']
            observe_public(data)
            observe_skill(data)
            if stage == 'working_board':
                return board_result(schema), {}
            value = sample(schema)
            if stage == 'draft':
                value.update(move='explore',marker=dict(found=False,kind='none',quote=''),
                             reaction_check=dict(kind='none',target_turn=0),
                             utterance=SENDOFF if data['current_turn']==30 else LONG)
            return value, {}

        body = dict(clients=[CLIENT],counselors=[EDIT,NEON],turns=30,compare_design='independent',concurrency=4,
                    retries=0,filenames=['gold_ccd_profile_001.json'],profile_directory=profile_batch.DEFAULT_DIRECTORY)
        group = json.loads(post(server,'/api/batch_matrix/create',body))
        with patch.object(nh.Harness,'invoke',invoke), patch.object(rs,'call',edit_call):
            post(server,'/api/batch_matrix/start',{'id':group['id']})
            deadline=time.monotonic()+180
            while get('/api/batch_matrix/job?id='+group['id'])['status'] in ('running','stopping'):
                self.assertLess(time.monotonic(),deadline)
                time.sleep(.4)
        self.assertEqual(len(persona_inputs), 8)
        self.assertTrue(all(x==persona_inputs[0] for x in persona_inputs))
        self.assertEqual(set(persona_inputs[0]),{'basic_profile','core_belief','coping_strategies'})
        for jid in group['batches']:
            job = profile_batch.read(server,jid)
            self.assertEqual(job['status'],'completed',[r.get('error') for r in job['rows']])
            for row in job['rows']:
                doc = batch_store.read_document(profile_batch.directory(server,jid)/row['dialogue_file'])
                state = doc['client_state']
                self.assertEqual(state['persona_voice'],VOICE_FALLBACK)
                clients = state['records']
                self.assertEqual(len(clients),30)
                self.assertEqual(clients[1]['pipeline']['note_gate_retries'],1)
                self.assertTrue(clients[0]['pipeline']['persona_voice_soft_fallback'])
                self.assertFalse(any(s['stage']=='persona_voice' for r in clients[1:] for s in r['pipeline']['stages']))
                self.assertTrue(any(s.get('sendoff_soft_fallback') for s in clients[-1]['pipeline']['stages']))
                if row['branch']=='withheld':
                    self.assertTrue(all(not r['private_notes'] and not r['pipeline']['private_notes_injected'] for r in clients))
                else:
                    self.assertEqual(len(clients[-1]['private_notes']),15)
                    self.assertTrue({'N1','N2','N3','N4'} <= {n['id'] for n in clients[-1]['private_notes']})
                counselors = doc['session']['counselor_checkpoint']['records']
                self.assertEqual(len(counselors),29)
                self.assertTrue(any('life_scene_deepening_v2' in r['pipeline']['loaded_skills'] for r in counselors))
                for record in counselors:
                    trace=record['pipeline']
                    self.assertNotIn('closing_window',trace['route_reasons'])
                    self.assertNotIn('delayed_disclosure_and_closing',trace['loaded_skills'])
                for utterance in doc['session']['public_dialogue']:
                    check_early_goodbye(utterance['content'],include_sendoff=True)
                self.assertEqual([r['counselor_turn'] for r in counselors if r['pipeline']['compaction_triggered']],[15,21,27])
                fallback = counselors[-2 if job['request']['counselor_version']==NEON else -1]
                self.assertTrue(any(s.get('sendoff_soft_fallback') for s in fallback['pipeline']['stages']))
                if job['request']['counselor_version']==NEON:
                    self.assertEqual(counselors[-1]['pipeline']['reply_gate_retries'],1)
                    self.assertTrue(any(s.get('choppy_or_short_soft_fallback') for s in counselors[-1]['pipeline']['stages']))
