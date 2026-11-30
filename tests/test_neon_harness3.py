"""Exercise the harness3 gates and private/public separation on the batch entry point."""
import json
import time
import unittest
from unittest.mock import patch
from urllib.request import urlopen

from client.Q4_neon6_harness3.runtime import check_client_note_ops
from counselor.P4_neon7_harness3.runtime import check_choppy_or_short_reply
from counselor.clinical_skills.loader import load_skill, select_clinical_skill
from runtime import neon_harness as nh, profile_batch
from runtime.counselor_reply import check_hollow_reply
from storage import batch_store
from test_cm_rs_variants import VariantModel, sample
from test_lab import close, fixture, post


CLIENT = 'Q4_neon6_harness3'
COUNSELOR = 'P4_neon7_harness3'
SHORT = '그 괜찮은 답—오늘 왔어요?'
LONG = ('어제는 먼저 말을 꺼내기가 어려우셨겠어요. 퇴근하기 전에 두 분이 사무실에 '
        '함께 계셨을 때 어떤 이야기를 하고 싶으셨는지 떠오르는 만큼 들려주시겠어요?')
CHOPPY = LONG + '\n\n…그때요.'


class GateTests(unittest.TestCase):
    def test_content_and_resolution(self):
        for field in ('content', 'resolution_note'):
            for wording in ('의뢰인이 편해졌다', '루프 차단 메커니즘', '봉인의 외곽선'):
                op = dict(content='', resolution_note='')
                op[field] = wording
                with self.subTest(field=field, wording=wording), self.assertRaisesRegex(ValueError, '1인칭'):
                    check_client_note_ops(dict(note_ops=[op]))
        check_client_note_ops(dict(note_ops=[dict(content='아빠 얘기는 꺼내기 싫다.', resolution_note='')]))

    def test_before_and_during_closing(self):
        for speech, feedback in ((SHORT, '60자'), (CHOPPY, '빈 줄'), (LONG+'\n \n ...음', '빈 줄')):
            with self.assertRaisesRegex(ValueError, feedback):
                check_choppy_or_short_reply(speech, 28, 30)
            for turn in (29, 30):
                check_choppy_or_short_reply(speech, turn, 30)
        check_choppy_or_short_reply('가'*60, 28, 30)
        check_hollow_reply(SHORT, 28, 30)


class BatchTests(unittest.TestCase):
    def test_independent_thirty_turns(self):
        server, model, temp = fixture(model_handler=VariantModel)
        self.addCleanup(close, server, model, temp)

        def get(path):
            with urlopen(f'http://127.0.0.1:{server.server_port}'+path) as response:
                return json.load(response)

        options = get('/api/profile_batch/options')
        self.assertIn(CLIENT, {row['id'] for row in options['compare']['versions']})
        self.assertIn(COUNSELOR, {row['id'] for row in options['counselors']})

        def invoke(h, stage, payload, capture=None):
            data = json.loads(payload['messages'][1]['content'])
            tools = {t['function']['name']: t['function']['parameters'] for t in payload.get('tools', [])}
            if h.audience != 'provided' or stage == 'compaction':
                nh.public_only(data)
                self.assertNotIn('비밀표식', nh.encode(payload))
                self.assertNotIn('inspect_private_turn', tools)
            if stage.startswith('client_'):
                if h.audience == 'provided' and data['current_turn'] > 1:
                    self.assertIn('비밀표식', nh.encode(data))
                    self.assertIn('inspect_private_turn', tools)
                return 'stage_client_inner', sample(tools['stage_client_inner'])
            if stage.startswith('judge_'):
                turn = data['current_turn']
                skill = data['[Active Clinical Skill]']
                latest = next(r['content'] for r in reversed(data['[Recent Dialogue Window]']) if r['role']=='client')
                context = dict(current_turn=turn, planned_turns=30, route=data['route'],
                               route_reasons=data['route_reasons'], runtime_stall_signals=data.get('[RUNTIME_SIGNAL]', []))
                self.assertEqual(skill, dict(id=select_clinical_skill(context, latest), guidance=load_skill(skill['id'])))
                if turn == 6 and 'load_clinical_skill' in tools:
                    return 'load_clinical_skill', dict(skill_id=skill['id'])
                if 'update_working_board' in tools:
                    return 'update_working_board', sample(tools['update_working_board'])
                value = sample(tools['commit_counselor_turn'])
                value['utterance'] = LONG
                if turn == 2 and 'validation_feedback' not in data:
                    value['utterance'] = SHORT
                if turn == 3:
                    value['utterance'] = CHOPPY
                return 'commit_counselor_turn', value

            value = sample(payload['structured_outputs']['json'])
            if stage == 'speech':
                value['utterance'] = '혼자 보고 싶어요.'
            elif stage == 'review':
                value.update(decision='keep', issue='없음', replacement='')
            elif stage == 'state':
                turn = data['session_progress']['current_turn']
                content = '비밀표식'
                if turn == 2 and 'validation_feedback' not in data:
                    content += ' 의뢰인'
                if turn == 3:
                    content += ' 루프 차단 메커니즘'
                value['note_ops'] = [dict(op='add', kind='boundary' if turn <= 4 else 'event_memory', content=content)]
                value['episodic_index']['private_gist'] = '비밀표식'
            elif stage in ('intervention_designer','scope_negotiator'):
                value['utterance_direction'] = '어제 퇴근 전에 어떤 일이 있었나요?'
            elif stage.endswith('_critique'):
                value = {key: '직장에서 겪은 구체적 일을 더 살펴봅니다.' for key in value}
            return value

        body = dict(clients=[CLIENT], counselors=[COUNSELOR], turns=30, compare_design='independent',
                    concurrency=2, retries=0, filenames=['gold_ccd_profile_001.json'],
                    profile_directory=profile_batch.DEFAULT_DIRECTORY)
        group = json.loads(post(server, '/api/batch_matrix/create', body))
        with patch.object(nh.Harness, 'invoke', invoke):
            post(server, '/api/batch_matrix/start', {'id':group['id']})
            deadline = time.monotonic()+180
            while get('/api/batch_matrix/job?id='+group['id'])['status'] in ('running','stopping'):
                self.assertLess(time.monotonic(), deadline)
                time.sleep(.3)
        jid, = group['batches']
        job = profile_batch.read(server,jid)
        self.assertEqual(job['status'], 'completed', [r.get('error') for r in job['rows']])
        self.assertEqual({r['branch'] for r in job['rows']}, {'provided','withheld'})
        for row in job['rows']:
            doc = batch_store.read_document(profile_batch.directory(server,jid)/row['dialogue_file'])
            clients = doc['client_state']['records']
            self.assertEqual(len(clients), 30)
            if row['branch'] == 'provided':
                self.assertTrue({'N1','N2','N3','N4'} <= {n['id'] for n in clients[-1]['private_notes']})
            else:
                self.assertTrue(all(not r['private_notes'] and not r['pipeline']['private_notes_injected']
                                    and not r['retrieved_turns'] for r in clients))
            counselors = doc['session']['counselor_checkpoint']['records']
            self.assertEqual({r['pipeline']['route'] for r in counselors}, {'fast','full'})
            for record in counselors:
                trace = record['pipeline']
                sources = [e['skill_source'] for e in trace['skill_events']]
                expected = ['auto_hybrid','model_tool'] if record['counselor_turn']==6 else ['auto_hybrid']
                self.assertEqual(sources, expected)
                self.assertEqual(len(trace['loaded_skills']), 1)
            for records, clock, retry, fallback in [
                (clients, 'turn', 'note_gate_retries', 'note_jargon_soft_fallback'),
                (counselors, 'counselor_turn', 'reply_gate_retries', 'choppy_or_short_soft_fallback')]:
                self.assertEqual([r[clock] for r in records if r['pipeline']['compaction_triggered']], [15,21,27])
                for record in records:
                    trace = record['pipeline']
                    self.assertEqual(trace[retry], int(record[clock] in (2,3)))
                    self.assertEqual(any(s.get(fallback) for s in trace['stages']), record[clock] == 3)
