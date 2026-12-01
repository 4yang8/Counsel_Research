"""Bare-closing opt-in, debate validation, and paired voice cache regression tests."""
import json
import time
import unittest
from collections import Counter
from types import SimpleNamespace
from unittest.mock import patch
from urllib.request import urlopen

from client.Q4_neon6_harness5 import runtime as voice_runtime
from counselor.P4_neon7.runtime import SCOPE
from counselor.P4_neon7_harness5.runtime import check_direction_v5, check_ongoing_reply_v5, check_scope
from counselor.rs_variants import runtime as rs
from runtime import neon_harness as nh, profile_batch
from runtime.cancellation import Cancelled
from runtime.generation_recovery import attempt
from runtime.ongoing_reply import COUNSELOR_PIVOT_FALLBACK, repair_sendoff
from runtime.session_farewell import check_early_goodbye
from storage import batch_store
from test_cm_rs_variants import VariantModel, sample
from test_gated_harnesses import diag
from test_lab import close, fixture, post


CLIENT = 'Q4_neon6_harness5'
EDIT = 'P4_edit7_harness4'
NEON = 'P4_neon7_harness5'
VOICE = '미리 준비한 대로 말하려 하며 실수를 신경 쓰는 편이다.'
LONG = ('그 말을 먼저 꺼내기가 어려우셨겠어요. 퇴근하기 전에 두 분이 사무실에 '
        '함께 계셨을 때 어떤 이야기를 하고 싶으셨는지 떠오르는 만큼 들려주시겠어요?')
CLOSURE = ('지금까지 나눈 이야기를 다시 생각해 보면 꺼내기 어려웠던 일들을 차근차근 말씀해 주셨고, '
           '요 며칠 힘들었던 일들이 어떤 것이었는지도 함께 알게 된 것 같아요. 네, 여기까지 하겠습니다.')
SHORT_QUESTION = '그 이야기는 여기서 내려놓을게요. 퇴근길에는 어떤 생각이 들었나요?'


class PolicyTests(unittest.TestCase):
    def test_bare_closing_is_opt_in_and_respects_topic_boundaries(self):
        for speech in ('네, 여기까지 하겠습니다.', '네, 여기까지 할게요.', '여기서 멈추겠습니다.',
                       '여기서 끝내겠습니다.', '네. 끝났습니다.', '없으면 오늘 여기까지도 괜찮습니다.',
                       '여기까지로 두겠습니다.', '네, 여기까지요.'):
            with self.subTest(speech=speech):
                check_early_goodbye(speech)
                check_early_goodbye(speech, include_sendoff=True, include_bare_closing=False)
                with self.assertRaisesRegex(ValueError, '회기를 종료하지'):
                    check_early_goodbye(speech, include_bare_closing=True)
        for speech in ('그 이야기는 여기서 내려놓을게요.', '그 주제는 안 꺼내겠습니다.',
                       '그 질문은 여기까지 할게요. 다른 일은 어떠세요?',
                       '팀장이 “여기까지 하겠습니다.”라고 했군요.', '그 일이 어떻게 끝났습니다라고 말하게 됐나요?'):
            check_early_goodbye(speech, include_sendoff=True, include_bare_closing=True)

    def test_reply_check_and_repair(self):
        with self.assertRaisesRegex(ValueError, '회기를 종료하지'):
            check_ongoing_reply_v5(CLOSURE)
        with self.assertRaisesRegex(ValueError, '60자'):
            check_ongoing_reply_v5(SHORT_QUESTION)
        check_ongoing_reply_v5(LONG)
        with attempt(final=False), self.assertRaises(ValueError):
            repair_sendoff(CLOSURE, COUNSELOR_PIVOT_FALLBACK, include_bare_closing=True)
        with attempt(final=True) as state:
            self.assertEqual(repair_sendoff(CLOSURE, COUNSELOR_PIVOT_FALLBACK), CLOSURE)
            self.assertEqual(repair_sendoff(CLOSURE, COUNSELOR_PIVOT_FALLBACK, include_bare_closing=True),
                             COUNSELOR_PIVOT_FALLBACK)
            self.assertTrue(state.meta['sendoff_soft_fallback'])

    def test_scope_options_on_proposal_boundary(self):
        value = sample(SCOPE)
        value['utterance_direction'] = '퇴근길에 마음이 쓰였던 일을 알아본다.'
        for options in ([], ['혼자 기록', '기록은 다음으로 미룸']):
            self.assertEqual(check_scope(dict(value, options=options), clash=True, saturated=False)['options'], options)
        for options in (['혼자 기록'], ['혼자 기록', ' 혼자 기록 ']):
            with self.assertRaisesRegex(ValueError, '서로 다른 두 범위'):
                check_scope(dict(value, options=options), clash=True, saturated=False)
        with self.assertRaises(ValueError):
            check_scope(dict(value, options=['혼자 기록', ' ']), clash=True, saturated=False)
        check_scope(dict(value, options=['혼자 기록']), clash=True, saturated=True)
        check_scope(dict(value, options=['혼자 기록']), clash=False, saturated=False)

    def test_direction_escape_patterns(self):
        for text in ('발화하지 않는다', '한 음절 수락 후 침묵', '종결 수용만', '질문 없음',
                     "'네' 한 글자만", '아무것도 덧붙이지 않음'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                check_direction_v5(text)
        check_direction_v5('퇴근 전에 어떤 동료와 마주쳤는지 물어본다.')

    def test_voice_descriptor_filters(self):
        self.assertEqual(voice_runtime.check_persona_voice(dict(persona_voice=VOICE)), VOICE)
        for value in ('혹시 이상하게 들리면 그냥 넘겨 주세요.', '“조금 쉬고 싶어요.”라고 말하는 편이다.',
                      '그건 아니잖아요.', '방어기제를 사용하는 편이다.', '짧게 말한다.'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                voice_runtime.check_persona_voice(dict(persona_voice=value))

    def test_voice_cache_recovers_cancelled_owner_and_uses_digest(self):
        def cancelled(*args):
            raise Cancelled('중단')
        first = SimpleNamespace(structured=cancelled, trace={})
        voice_data = dict(basic_profile={'label':'테스트'}, core_belief={}, coping_strategies=[])
        with patch.dict(voice_runtime._VOICE_CACHE, clear=True):
            with self.assertRaises(Cancelled):
                voice_runtime.persona_voice(first, None, voice_data, None)
            with patch.object(first, 'structured', return_value=VOICE) as judge:
                self.assertEqual(voice_runtime.persona_voice(first, None, voice_data, None), VOICE)
                self.assertEqual(voice_runtime.persona_voice(first, None, voice_data, None), VOICE)
                judge.assert_called_once()

    def test_diagnostics_recognize_new_versions(self):
        for version in (CLIENT, EDIT, NEON):
            self.assertTrue(diag.is_harness(version))
        doc = dict(session=dict(client_version=CLIENT, counselor_version=NEON, public_dialogue=[
            dict(role='counselor', content=CLOSURE),
            dict(role='client', content='네, 여기까지 하겠습니다.'),
        ]))
        counts = Counter()
        diag.observe(counts, Counter(), Counter(), {}, doc)
        self.assertEqual(counts['early_goodbye'], 1)


class BatchTests(unittest.TestCase):
    def test_new_versions_share_voice_and_isolate_private_history(self):
        server, model, temp = fixture(model_handler=VariantModel)
        self.addCleanup(close, server, model, temp)

        def get(path):
            with urlopen(f'http://127.0.0.1:{server.server_port}'+path) as response:
                return json.load(response)

        options = get('/api/profile_batch/options')
        self.assertIn(CLIENT, {r['id'] for r in options['compare']['versions']})
        self.assertTrue({EDIT, NEON} <= {r['id'] for r in options['counselors']})
        voice_calls = []
        boundary_calls = []

        def observe_public(data):
            nh.public_only(data)
            self.assertNotIn('비밀표식', nh.encode(data))

        def board_result(schema):
            board = sample(schema)
            proposal = sample(schema['properties']['active_proposals']['items'])
            proposal.update(proposal='퇴근 전에 잠깐 기록하기', status='negotiating', work_kind='실행 과제')
            board['active_proposals'] = [proposal]
            return board

        def invoke(h, stage, payload, capture=None):
            data = json.loads(payload['messages'][1]['content'])
            tools = {t['function']['name']: t['function']['parameters'] for t in payload.get('tools', [])}
            if h.audience != 'provided' or stage == 'persona_voice':
                observe_public(data)
                self.assertNotIn('inspect_private_turn', tools)
            if stage.startswith('client_'):
                if h.audience == 'provided' and data['current_turn'] > 1:
                    self.assertIn('비밀표식', nh.encode(data))
                return 'stage_client_inner', sample(tools['stage_client_inner'])
            if stage.startswith('judge_'):
                if 'update_working_board' in tools:
                    return 'update_working_board', board_result(tools['update_working_board'])
                value = sample(tools['commit_counselor_turn'])
                value['utterance'] = CLOSURE if data['current_turn']==2 else LONG
                return 'commit_counselor_turn', value
            value = sample(payload['structured_outputs']['json'])
            if stage == 'persona_voice':
                voice_calls.append((h.config['_request_body']['profile_hash'], payload['temperature']))
                time.sleep(.05)
                value['persona_voice'] = VOICE
            elif stage == 'speech':
                self.assertEqual(data['persona_voice'], VOICE)
                value['utterance'] = '교대 때문에 그런 거라고만 하고요.'
            elif stage == 'review':
                value.update(decision='keep', issue='없음', replacement='')
            elif stage == 'state':
                value['episodic_index']['private_gist'] = '비밀표식'
                value['note_ops'] = [dict(op='add', kind='boundary', content='비밀표식')]
            elif stage in ('intervention_designer', 'scope_negotiator'):
                value['utterance_direction'] = '퇴근 전에 어떤 일이 있었나요?'
                if stage == 'scope_negotiator' and 'proposal_boundary' in data['route_reasons']:
                    boundary_calls.append(value['options'])
            elif stage.endswith('_critique'):
                value = {key:'직장에서 겪은 구체적인 일을 더 살펴봅니다.' for key in value}
            return value

        def edit_call(config, backend, builder, event, cancel, system, user, schema, stage, **kwargs):
            data = kwargs['feedback_data']
            observe_public(data)
            if stage == 'working_board':
                return board_result(schema), {}
            value = sample(schema)
            if stage == 'draft':
                value.update(move='explore', marker=dict(found=False, kind='none', quote=''),
                             reaction_check=dict(kind='none', target_turn=0),
                             utterance=CLOSURE if data['current_turn']==2 else SHORT_QUESTION)
            return value, {}

        body = dict(clients=[CLIENT], counselors=[EDIT,NEON], turns=5, compare_design='independent', concurrency=4,
                    retries=0, filenames=['gold_ccd_profile_001.json'], profile_directory=profile_batch.DEFAULT_DIRECTORY)
        group = json.loads(post(server, '/api/batch_matrix/create', body))
        with patch.dict(voice_runtime._VOICE_CACHE, clear=True), patch.object(nh.Harness,'invoke',invoke), patch.object(rs,'call',edit_call):
            post(server, '/api/batch_matrix/start', {'id':group['id']})
            deadline = time.monotonic()+80
            while get('/api/batch_matrix/job?id='+group['id'])['status'] in ('running','stopping'):
                self.assertLess(time.monotonic(),deadline)
                time.sleep(.35)
        for jid in group['batches']:
            job = profile_batch.read(server,jid)
            self.assertEqual(job['status'], 'completed', [r.get('error') for r in job['rows']])
            self.assertEqual({r['branch'] for r in job['rows']}, {'provided','withheld'})
            self.assertEqual(voice_calls, [(job['rows'][0]['profile_hash'], 0)])
            for row in job['rows']:
                doc = batch_store.read_document(profile_batch.directory(server,jid)/row['dialogue_file'])
                state = doc['client_state']
                self.assertEqual(state['persona_voice'], VOICE)
                if row['branch']=='withheld':
                    self.assertTrue(all(not r['private_notes'] and not r['memory_input']
                                        and not r['pipeline']['private_notes_injected'] for r in state['records']))
                session = doc['session']
                self.assertEqual(session['public_dialogue'][2]['content'], COUNSELOR_PIVOT_FALLBACK)
                self.assertTrue(any(stage.get('sendoff_soft_fallback')
                                    for stage in session['counselor_checkpoint']['records'][0]['pipeline']['stages']))
                if session['counselor_version'] == EDIT:
                    self.assertEqual(session['public_dialogue'][4]['content'], SHORT_QUESTION)
        self.assertTrue(boundary_calls)
        self.assertTrue(all(options==[] for options in boundary_calls))
