"""Single-axis contracts at the model input, tool and persisted batch boundaries."""
import json
import time
import unittest
from itertools import product
from unittest.mock import patch
from urllib.request import urlopen

from client.Q4_neon3_base import runtime as q
from counselor import neon3 as p
from counselor.P4_neon2 import runtime as prior
from runtime import neon_harness as nh, profile_batch
from runtime.experiment_schema import validate
from runtime.neon3 import CLIENTS, COUNSELORS, session_progress
from storage import batch_store
from test_cm_rs_variants import sample
from test_lab import fixture, close, post


class Neon3AblationTests(unittest.TestCase):
    def test_client_review_and_privacy(self):
        keep = dict(decision='keep', issue='없음', replacement='')
        revise = dict(decision='revise', issue='무발화·단답', replacement='조금 기다리고 싶어요.')
        for short in ('', '…', '네.', '아직요'):
            with self.assertRaises(ValueError):
                q.check_review(keep, '질문', short)
            with self.assertRaises(ValueError):
                q.check_review({**revise, 'replacement': '네.'}, '질문', short)
            self.assertEqual(q.check_review(revise, '질문', short), revise)
        for mode in ('withheld', 'provided'):
            names = [t['function']['name'] for t in q.choices(mode, 3)]
            self.assertEqual('inspect_private_turn' in names, mode == 'provided')
        with self.assertRaises(PermissionError):
            q.Neon3Runtime('Q4_neon3_covert').turn_input({}, {'relational_state': {}}, [], 5, 'withheld')

    def test_pace_is_one_axis(self):
        for version, mode in product(CLIENTS, ('withheld','provided')):
            runtime = q.Neon3Runtime(version)
            for turn, phase in [(4,'회기 초반'), (5,'회기 중반(충분한 시간 남음)'), (25,'회기 중반(충분한 시간 남음)'), (26,'회기 막바지')]:
                data = runtime.turn_input({}, {}, [], turn, mode)
                if version.endswith('_pace'):
                    self.assertEqual(data['session_progress'], dict(current_turn=turn, planned_turns=30, phase_hint=phase))
                else:
                    self.assertNotIn('session_progress', data)
        self.assertEqual(session_progress(10,14)['phase_hint'], '회기 막바지')

    def test_board_and_recovery_limits(self):
        board = sample(p.BOARD)
        for key, limit in p.BOARD_LIMITS.items():
            board[key] = [sample(p.BOARD['properties'][key]['items'])] * limit
            validate(board, p.BOARD)
            with self.assertRaises(ValueError):
                validate({**board, key: board[key] + board[key][:1]}, p.BOARD)
        with self.assertRaises(ValueError):
            validate(board, prior.BOARD)
        h = p.CounselorHarness('counselor', {}, None, None, None, None, None, None)
        def emit_call(feedback):
            if len(h.trace['stages']) < 2:
                raise ValueError('실험 응답 필드 오류')
            return feedback
        self.assertIn('validation_feedback', h.recover('judge_2', emit_call))
        self.assertEqual([r['attempt'] for r in h.trace['stages']], [1,2,3])
        self.assertEqual(nh.Harness.attempts, 2)

    def test_public_speech_and_early_ending(self):
        fields = dict(strategy='범위를 재협의한다.', debate_synthesis='공개한 걱정을 고려한다.')
        for speech in ('', '…', '...', '(침묵)', '발화하지 않음'):
            with self.assertRaisesRegex(ValueError, '무발화'):
                p.check_commit({**fields, 'utterance':speech}, [], [])
        for ending in ('아무것도 안 보탤게요', '그냥 두세요','여기까지입니다','그거면 될 것 같습니다'):
            text = '지금 말씀하신 걱정은 잘 들었고 이 제안은 ' + ending
            self.assertTrue(p.passive_line(text))
            with self.assertRaises(ValueError):
                p.check_commit({**fields,'utterance':text}, [{'kind':'meta_loop'}], [])
            p.check_commit({**fields,'utterance':text + '. 혼자 확인하는 범위는 어떨까요?'}, [{'kind':'meta_loop'}], [])
        for speech in ('조심히 가세요.', '오늘 여기까지 할까요?', '다음 주에 뵐게요.'):
            for turn in (25,26):
                def commit():
                    p.check_commit({**fields, 'utterance':speech}, [], [], early=turn < 30-4)
                if turn == 25:
                    with self.assertRaises(ValueError):
                        commit()
                else:
                    commit()
        with self.assertRaisesRegex(ValueError, 'XML'):
            p.check_commit({**fields, 'strategy':'전략</strategy>', 'utterance':'어디부터 할까요?'}, [], [])
        validate({**fields,'utterance':'함께 정해 볼까요?'}, p.COMMIT['function']['parameters'])
        for key, limit in [('strategy',260),('debate_synthesis',380)]:
            with self.assertRaises(ValueError):
                validate({**fields,key:'가'*(limit+1),'utterance':'발화'}, p.COMMIT['function']['parameters'])

    def test_scene_saturation_and_revisit(self):
        scene = dict(topic='직장', started_turn=400, turns_spent=40)
        records = []
        old = None
        item = dict(origin_turn=1, summary='기록을 혼자 확인', status='partial')
        for turn in range(1,7):
            old = p.update_scene(scene, old, turn)
            board = dict(active_scene=old, parked_items=[item])
            records.append(dict(counselor_turn=turn, working_board=board))
            signals = [s['kind'] for s in p.arc_signals(board, records, turn+1)]
            self.assertEqual(signals, ['scene_saturation'] if turn == 6 else [])
        new = p.update_scene({**scene, 'topic':'가족'}, old, 7)
        self.assertEqual((new['started_turn'], new['turns_spent']), (7,1))
        parked = {**board,'active_scene':new}
        self.assertEqual(p.arc_signals(parked, records, 6), [])
        signals = p.arc_signals(parked, records, 7)
        self.assertEqual([(s['kind'], s['origin_turn']) for s in signals], [('revisit_opportunity',1)])

    def test_matrix_all_nine_pairs(self):
        server, model, temp = fixture()
        self.addCleanup(close, server, model, temp)
        def get(path):
            with urlopen(f'http://127.0.0.1:{server.server_port}'+path) as response:
                return json.load(response)
        opts = get('/api/profile_batch/options')
        self.assertTrue(set(CLIENTS) <= {s['id'] for s in opts['compare']['versions']})
        self.assertTrue(set(COUNSELORS) <= {s['id'] for s in opts['counselors']})
        def generate(h, stage, payload, capture=None):
            data = json.loads(payload['messages'][1]['content'])
            if 'tools' not in payload or not payload['tools']:
                if stage == 'review':
                    return dict(decision='revise', issue='무발화·단답', replacement='아직은 조금 망설여져요.')
                schema = payload['structured_outputs']['json']
                value = sample(schema)
                if stage.endswith('critique'):
                    return {k:'공개된 제안의 범위와 부담을 구체적으로 확인합니다.' for k in value}
                if stage == 'progress':
                    value['utterance_direction'] = '어제의 업무에서 한 장면을 골라 이야기해 보실래요?'
                return value
            tools = {t['function']['name']:t['function']['parameters'] for t in payload['tools']}
            if stage.startswith('client'):
                self.assertEqual('session_progress' in data, 'session_progress' in payload['messages'][0]['content'])
                if 'session_progress' in data:
                    self.assertEqual(data['session_progress']['planned_turns'], 2)
                if h.audience == 'withheld':
                    self.assertNotIn('inspect_private_turn', tools)
                    self.assertNotIn('PRIVATE_DETAIL', payload['messages'][1]['content'])
                name = 'commit_client_turn'
                value = sample(tools[name])
                value['utterance'] = '…'
                value['private_position']['withheld_content'] = 'PRIVATE_DETAIL'
            elif 'update_working_board' in tools:
                name = 'update_working_board'
                value = sample(tools[name])
            else:
                name = 'commit_counselor_turn'
                value = sample(tools[name])
                value['utterance'] = '업무가 끝나고 돌아왔을 때 어떤 생각이 먼저 드셨나요?'
            return name, value

        body = dict(clients=CLIENTS, counselors=COUNSELORS, turns=2, concurrency=4, retries=0,
                    filenames=['gold_ccd_profile_001.json'], profile_directory=profile_batch.DEFAULT_DIRECTORY)
        group = json.loads(post(server,'/api/batch_matrix/create',body))
        self.assertEqual(len(group['batches']), 9)
        with patch.object(nh.Harness, 'invoke', generate):
            post(server, '/api/batch_matrix/start', {'id':group['id']})
            deadline = time.monotonic() + 90
            while get('/api/batch_matrix/job?id='+group['id'])['status'] in ('running','stopping'):
                self.assertLess(time.monotonic(), deadline)
                time.sleep(.1)
        seen = set()
        for jid in group['batches']:
            job = profile_batch.read(server, jid)
            self.assertEqual(job['status'], 'completed', job['rows'])
            for row in job['rows']:
                d = batch_store.read_document(profile_batch.directory(server,jid)/row['dialogue_file'])
                session = d['session']
                cv, pv = session['client_version'], session['counselor_version']
                seen.add((cv,pv,row['branch']))
                self.assertEqual(d['client_state']['records'][-1]['utterance'], '아직은 조금 망설여져요.')
                checkpoint = session['counselor_checkpoint']
                self.assertEqual(checkpoint['version'], pv)
                self.assertEqual('active_scene' in checkpoint['working_board'], pv.endswith('_arc'))
        self.assertEqual(seen, set(product(CLIENTS, COUNSELORS, ('provided','withheld'))))
