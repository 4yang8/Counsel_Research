import json
import time
import unittest
from unittest.mock import patch
from urllib.request import urlopen

from client.Q4_neon6_harness.runtime import note_sources
from counselor.clinical_skills.loader import load_skill, select_clinical_skill, skill_catalog
from counselor.rs_variants import runtime as rs
from runtime import harness_primitives as hp, neon_harness as nh, profile_batch
from storage import batch_store
from test_cm_rs_variants import sample, VariantModel
from test_gated_harnesses import diag
from test_lab import fixture, close, post


class Primitives(unittest.TestCase):
    def test_notes(self):
        add = dict(op='add', kind='boundary', content='여기까지만 할래요.')
        notes, _, _ = hp.apply_note_ops([], [add]*3, 1, private=True)
        original = notes
        notes, applied, errors = hp.apply_note_ops(notes, [
            dict(op='update', id='N1', content='가족 얘기만 보류'),
            dict(op='resolve', id='N2', resolution_note='함께 정했어요.'),
            dict(op='resolve', id='N3')], 2, private=True)
        self.assertEqual(len(applied), 2)
        self.assertEqual(len(errors), 1)
        self.assertEqual(original[0]['content'], add['content'])
        self.assertEqual(notes[1]['status'], 'resolved')
        for turn in (3, 4):
            notes, _, _ = hp.apply_note_ops(notes, [add]*3, turn, private=True)
        self.assertEqual(len(notes), 8)
        self.assertNotIn('N2', [n['id'] for n in notes])
        ops = [dict(op='resolve', id=n['id'], resolution_note='말로 확인했어요.') for n in notes]
        for batch in (ops[:3], ops[3:6]):
            notes, _, _ = hp.apply_note_ops(notes, batch, 5, private=True)
        self.assertEqual(sum(n['status']=='resolved' for n in notes), 3)
        notes, applied, warnings = hp.apply_note_ops([], [dict(op='update', id='N9'), None], 1)
        self.assertFalse(applied)
        self.assertEqual(len(warnings), 2)
        notes = []
        for turn in (1, 2, 3):
            notes, _, warnings = hp.apply_note_ops(notes, [{**add, 'kind':'open_thread'}]*3, turn)
        self.assertEqual(len(notes), 6)
        self.assertTrue(warnings)

    def test_public_compaction_and_isolation(self):
        calls, cache = [], {}
        rows = []
        for turn in range(1, 31):
            rows.append(dict(role='client', content=str(turn), turn=turn))
            def summarize(data):
                self.assertEqual(set(data), {'public_dialogue'})
                self.assertEqual([r['turn'] for r in data['public_dialogue']], list(range(1, turn-9)))
                calls.append(turn)
                return dict(session_compaction=str(turn))
            thread, cache, event = hp.public_thread(rows, turn, cache, summarize)
            self.assertEqual(event['compaction_triggered'], turn in (15,21,27))
            self.assertEqual(len(thread['[Recent Dialogue Window]']), turn if turn<15 else 10)
            if calls:
                self.assertEqual(thread['session_compaction'], str(calls[-1]))
        self.assertEqual(calls, [15,21,27])
        with self.assertRaises(PermissionError):
            hp.public_thread([{**rows[0], 'private_notes':[]}], 15, {}, summarize)
        with self.assertRaises(PermissionError):
            hp.public_thread(rows, 15, {}, lambda _: dict(private_notes=[],session_compaction='요약'))

    def test_withheld_fork_with_preexisting_private_state(self):
        notes = [dict(id='N1', kind='boundary', content='비공개 원문')]
        record = dict(turn=1, private_notes=notes, episodic_index=dict(private_gist='숨은 단서'))
        ctx = dict(records=[record], saved={'relational_state':{'active_boundaries':'가족 이야기'}})
        public = [dict(turn=1, role='client', content='괜찮아요.')]
        with patch('client.Q4_neon.runtime.inputs', return_value=({},[],[])):
            state, retained, records, _, _ = note_sources(ctx, 'withheld', public)
            nh.public_only(state)
            self.assertEqual(state['episodic_index'], [dict(turn=1,public_gist='괜찮아요.')])
            self.assertFalse(retained or records)
            self.assertNotIn('private_notes', state)
            provided, retained, _, _, _ = note_sources(ctx, 'provided', public)
            self.assertEqual(retained, notes)
            self.assertEqual(provided['episodic_index'][0]['private_gist'], '숨은 단서')

    def test_partial_patch_and_missing_audit(self):
        warnings = []
        value = hp.normalize_note_field({'ops':[None, {'op':'add','kind':'open_thread','content':'직장'}]},
                                        'ops', hp.PUBLIC_KINDS, warnings)
        self.assertEqual(len(value['ops']), 1)
        self.assertEqual(len(warnings), 1)
        from collections import Counter
        counts = Counter()
        session = dict(public_dialogue=[dict(role='client', content='힘들어요.')]*2, compare={'branch':'withheld'})
        record = dict(turn=1, pipeline={'private_notes_injected':0, 'compaction_triggered':False})
        doc = dict(session=session, client_state=dict(records=[record]))
        diag.observe(counts,Counter(),Counter(),{},doc)
        key = ('Q4_neon6_harness','P4_edit7_harness','withheld')
        self.assertEqual(diag.summary(key,counts,Counter(),Counter())['withheld_notes_check'],'incomplete_trace')
        counts['withheld_notes'] += 1
        self.assertEqual(diag.summary(key,counts,Counter(),Counter())['withheld_notes_check'],'violation')

    def test_skill_priorities(self):
        keys = [s['id'] for s in skill_catalog()]
        self.assertEqual(len(keys), 5)
        for key in keys:
            self.assertIn(len(load_skill(key).splitlines()), range(8,13))
        with self.assertRaises(ValueError):
            load_skill('../system')
        for turn, signals, route, latest, key in [
                (27, [], 'fast', '부담', keys[4]),
                (12, ['proposal_tuning_saturated'], 'full', '부담', keys[3]),
                (7, [], 'fast', '부담', keys[1]), (5, [], 'full', '', keys[2]),
                (1, [], 'fast', '', keys[0]), (12, [], 'fast', '', keys[3])]:
            data = dict(current_turn=turn, planned_turns=30, runtime_stall_signals=[dict(kind=s) for s in signals],
                        route_reasons=[], route=route)
            self.assertEqual(select_clinical_skill(data, latest), key)


class HarnessBatch(unittest.TestCase):
    def test_two_pairs_through_compaction(self):
        server, model, temp = fixture(model_handler=VariantModel)
        self.addCleanup(close, server, model, temp)
        def get(path):
            with urlopen(f'http://127.0.0.1:{server.server_port}'+path) as response:
                return json.load(response)
        counselors = ['P4_edit7_harness', 'P4_neon7_harness']
        client = 'Q4_neon6_harness'
        opts = get('/api/profile_batch/options')
        self.assertIn(client, {r['id'] for r in opts['compare']['versions']})
        self.assertTrue(set(counselors) <= {r['id'] for r in opts['counselors']})

        def invoke(h, stage, payload, capture=None):
            data = json.loads(payload['messages'][1]['content'])
            tools = {t['function']['name']:t['function']['parameters'] for t in payload.get('tools', [])}
            if h.audience != 'provided':
                self.assertNotIn('inspect_private_turn', tools)
                self.assertNotIn('private_notes', nh.encode(data))
                self.assertNotIn('비밀노트표식', nh.encode(data))
            if stage == 'compaction':
                self.assertEqual(set(data), {'public_dialogue'})
                return dict(session_compaction='직장 이야기를 나눴어요.')
            if stage.startswith('client_'):
                n = data['current_turn']
                if n >= 15:
                    self.assertTrue(data['session_compaction'])
                if h.audience == 'provided' and n >= 2:
                    self.assertIn('비밀노트표식', nh.encode(data))
                    if n==2 and stage.endswith('_1'):
                        return 'inspect_private_turn', dict(turns=[1])
                inner = sample(tools['stage_client_inner'])
                inner['private_position']['intended_message'] = '혼자 볼래요'
                return 'stage_client_inner', inner
            if stage.startswith('judge_'):
                skill = 'opening_rapport'
                self.assertEqual(len(data['skill_catalog']), 5)
                self.assertNotIn(load_skill(skill), nh.encode(data))
                n = data['current_turn']
                if n == 6 and int(stage.split('_')[-1]) <= 5 and 'inspect_public_turn' in tools:
                    return 'inspect_public_turn', dict(turns=[1])
                if n % 2 == 0 and 'load_clinical_skill' in tools:
                    return 'load_clinical_skill', dict(skill_id=skill)
                if n % 2 == 0 and 'update_clinical_notes' in tools:
                    ops = [] if data['current_turn']>2 else [dict(op='add',kind='open_thread',content='공개한 걱정')]
                    return 'update_clinical_notes', dict(ops=ops)
                if 'update_working_board' in tools:
                    return 'update_working_board', sample(tools['update_working_board'])
                value = sample(tools['commit_counselor_turn'])
                value['utterance'] = '어제 직장에서 어떤 일이 있었는지 이야기해 주시겠어요?'
                return 'commit_counselor_turn', value
            value = sample(payload['structured_outputs']['json'])
            if stage == 'speech':
                self.assertNotIn('비밀노트표식', nh.encode(data))
                self.assertNotIn('episodic_index', data)
                value['utterance'] = '혼자 보고 싶어요.' if 'validation_feedback' in data else '네'
            elif stage == 'review':
                value.update(decision='keep', issue='없음', replacement='')
            elif stage == 'state':
                n = data['session_progress']['current_turn']
                ops = [dict(op='add',kind='boundary', content='비밀노트표식')] if n==1 else []
                if n==2 and h.audience=='provided':
                    ops = [dict(op='resolve',id='N1',resolution_note='이제 말했어요.')]
                value['note_ops'] = ops
            elif stage in ('intervention_designer','scope_negotiator'):
                value['utterance_direction'] = '어제 퇴근 전에 어떤 일이 있었나요?'
            elif stage.endswith('_critique'):
                value = {k:'직장에서 겪은 구체적 일을 더 살펴봅니다.' for k in value}
            return value

        def edit_call(config,backend,build,event,cancel,system,user,schema,stage,**kwargs):
            data = kwargs['feedback_data']
            nh.public_only(data)
            self.assertNotIn('비밀노트표식', nh.encode(data))
            value = sample(schema)
            if stage=='compaction':
                self.assertEqual(set(data), {'public_dialogue'})
                return dict(session_compaction='직장 이야기를 나눴어요.'), {}
            if stage=='working_board':
                if data['current_turn']==2:
                    value['note_ops'] = [dict(op='add',kind='open_thread',content='공개한 걱정')]
                else:
                    self.assertEqual(len(data['public_clinical_notes']), 1)
                    value.pop('note_ops')
            else:
                self.assertIn('guidance', data['[Active Clinical Skill]'])
            if stage=='draft':
                value.update(move='explore',marker=dict(found=False,kind='none',quote=''),
                             reaction_check=dict(kind='none',target_turn=0),
                             utterance='지난번 직장에서 어떤 말을 들었는지 좀 더 이야기해 주시겠어요?')
            return value, {}

        body = dict(clients=[client], counselors=counselors, turns=16, compare_design='independent',
                    concurrency=4, retries=0, filenames=['gold_ccd_profile_001.json'],
                    profile_directory=profile_batch.DEFAULT_DIRECTORY)
        group = json.loads(post(server,'/api/batch_matrix/create',body))
        with patch.object(nh.Harness,'invoke',invoke), patch.object(rs,'call',edit_call):
            post(server,'/api/batch_matrix/start',{'id':group['id']})
            deadline = time.monotonic()+180
            while get('/api/batch_matrix/job?id='+group['id'])['status'] in ('running','stopping'):
                self.assertLess(time.monotonic(),deadline)
                time.sleep(.3)
        for jid in group['batches']:
            job = profile_batch.read(server,jid)
            self.assertEqual(job['status'],'completed',[r.get('error') for r in job['rows']])
            directory = profile_batch.directory(server,jid)
            for row in job['rows']:
                doc = batch_store.read_document(directory/row['dialogue_file'])
                q = doc['client_state']['records']
                self.assertEqual(q[-1]['compacted_through_turn'], 5)
                self.assertTrue(all(r['pipeline']['code_gate_retries']==1 for r in q))
                if row['branch']=='provided':
                    self.assertEqual(q[-1]['private_notes'][0]['status'], 'resolved')
                else:
                    self.assertTrue(all(r['pipeline']['private_notes_injected']==0 for r in q))
                cp = doc['session']['counselor_checkpoint']
                self.assertEqual(cp['public_clinical_notes'][0]['id'], 'C1')
                traces = [r['pipeline'] for r in cp['records']]
                self.assertEqual({t['route'] for t in traces}, {'fast','full'})
                self.assertEqual([i for i,t in enumerate(traces,2) if t['compaction_triggered']], [15])
                if cp['version']=='P4_neon7_harness':
                    self.assertIn([], [t['loaded_skills'] for t in traces])
                    self.assertIn(['opening_rapport'], [t['loaded_skills'] for t in traces])
                    sixth = next(r['pipeline'] for r in cp['records'] if r['counselor_turn']==6)
                    self.assertEqual([t['name'] for t in sixth['tool_calls']],
                                     ['inspect_public_turn']*5 + ['update_working_board','commit_counselor_turn'])
                else:
                    self.assertTrue(all(len(t['loaded_skills'])==1 for t in traces))
            for group_result in diag.diagnose(directory)['groups']:
                self.assertEqual(group_result['client_compactions'], 1)
                self.assertEqual(group_result['counselor_final_notes']['active'], 1)
                if group_result['branch']=='withheld':
                    self.assertEqual(group_result['withheld_notes_check'], 'verified_zero')

