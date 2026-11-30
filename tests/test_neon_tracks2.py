"""Independent memory conditions through actual batch routes, with mock model transport."""
import json
import time
import unittest
from collections import Counter
from unittest.mock import patch
from urllib.request import urlopen

from counselor.P4_neon7_harness2.runtime import recommended_skill
from counselor.rs_variants import runtime as rs
from runtime import neon_harness as nh, profile_batch
from runtime.counselor_reply import check_hollow_reply
from runtime.harness_primitives import apply_note_ops
from storage import batch_store
from test_cm_rs_variants import sample, VariantModel
from test_gated_harnesses import diag
from test_lab import fixture, close, post


class PolicyTests(unittest.TestCase):
    def test_add_quota_and_default(self):
        op = dict(op='add', kind='boundary', content='공유는 보류해요.')
        for turn, n in [(3,2),(4,1)]:
            _, applied, warnings = apply_note_ops([], [op]*3, turn, private=True, protect_early_core=True)
            self.assertEqual(len(applied), n)
            self.assertEqual(len(warnings), 3-n)
            self.assertEqual(len(apply_note_ops([], [op]*3, turn, private=True)[1]), 3)

    def test_oldest_four_core_and_lru(self):
        notes = []
        def perform(turn, ops):
            nonlocal notes
            notes, _, _ = apply_note_ops(notes, ops, turn, private=True, protect_early_core=True)
        for turn, kind in enumerate(['boundary','tension']*2+['event_memory','trust','event_memory','trust'], 1):
            perform(turn, [dict(op='add', kind=kind, content=str(turn))])
        perform(9, [dict(op='update', id='N5', content='다시 떠올랐어요.'),
                    dict(op='add', kind='trust', content='여기까지 괜찮아요.')])
        self.assertNotIn('N6', {n['id'] for n in notes})
        for turn in range(10,31):
            perform(turn, [dict(op='add', kind='event_memory', content=str(turn))])
        self.assertTrue({'N1','N2','N3','N4'} <= {n['id'] for n in notes})
        baseline = []
        for n in range(1,31):
            op = dict(op='add', kind='boundary' if n<=4 else 'event_memory', content=str(n))
            baseline, _, _ = apply_note_ops(baseline, [op], n, private=True)
        self.assertFalse({'N1','N2','N3','N4'} & {n['id'] for n in baseline})
        perform(31, [dict(op='resolve',id='N2',resolution_note='함께 확인했어요.'),
                     dict(op='add',kind='boundary',content='다른 경계')])
        self.assertEqual(len(notes), 8)
        self.assertNotIn('N2', {n['id'] for n in notes})

    def test_reply_gate(self):
        for speech in ('알고 있어요. 여기 있어요.', '네, 그거면 됐어요.'):
            with self.assertRaises(ValueError):
                check_hollow_reply(speech, 28, 30)
            check_hollow_reply(speech, 29, 30)
        for speech in ('그래요?', '퇴근길에 그 말을 다시 들으셨군요.', '다음번엔 혼자 적어 보세요.'):
            check_hollow_reply(speech, 20, 30)

    def test_skill_trigger(self):
        data = dict(current_turn=18,session_progress=dict(planned_turns=30), route='full',route_reasons=[],
                    **{'[Recent Dialogue Window]':[]})
        recent = [dict(counselor_turn=t, pipeline=dict(loaded_skills=[])) for t in range(14,18)]
        self.assertIsNone(recommended_skill(recent[:3], data))
        self.assertIsNone(recommended_skill(recent[:3]+[dict(counselor_turn=17,pipeline=dict(loaded_skills=['opening_rapport']))], data))
        self.assertEqual(recommended_skill(recent, data), 'scope_negotiation')
        self.assertEqual(recommended_skill([], {**data, 'route_reasons':['proposal_boundary']}), 'boundary_attunement')
        self.assertEqual(recommended_skill([], {**data, '[RUNTIME_SIGNAL]':[dict(kind='proposal_tuning_saturated')]}),
                         'life_scene_deepening')
        self.assertEqual(recommended_skill([], {**data, 'current_turn':27}), 'delayed_disclosure_and_closing')

    def test_diagnostic_windows(self):
        counts = Counter()
        doc = dict(session=dict(public_dialogue=[dict(role='counselor', content='말'*64)]*16 +
                                [dict(role='counselor', content='말'*65)]*15,
                                counselor_checkpoint=dict(records=[dict(pipeline=dict(skill_events=[
                                    dict(id='a',skill_source='model_tool'),dict(id='b',skill_source='auto_hybrid')]))])),
                   client_state=dict(records=[dict(turn=30,private_notes=[
                       dict(origin_turn=10,status='resolved'),dict(origin_turn=11,status='active')])]))
        diag.observe(counts,Counter(),Counter(),{},doc)
        result = diag.summary(('Q4_neon6_harness2','P4_neon7_harness2','provided'),counts,Counter(),Counter())
        self.assertEqual(result['early_core_notes_retained'], 1)
        self.assertEqual(result['late_hollow_pct'], 6.67)
        self.assertEqual(result['skill_source_counts'], dict(model_tool=1,auto_hybrid=1))
        self.assertEqual(result['skill_source_pct']['auto_hybrid'], 50)


class TrackBatchTests(unittest.TestCase):
    def test_two_tracks(self):
        server, model, temp = fixture(model_handler=VariantModel)
        self.addCleanup(close, server, model, temp)
        def get(path):
            with urlopen(f'http://127.0.0.1:{server.server_port}'+path) as resp:
                return json.load(resp)
        options = get('/api/profile_batch/options')
        for harness, client, counselors in [
            (False, 'Q4_neon7',['P4_edit8','P4_neon8']),
            (True, 'Q4_neon6_harness2',['P4_edit7_harness2','P4_neon7_harness2'])]:
            with self.subTest(client=client):
                self.assertIn(client, {r['id'] for r in options['compare']['versions']})
                self.assertTrue(set(counselors) <= {r['id'] for r in options['counselors']})
                self.run_track(server,get,harness,client,counselors)

    def run_track(self, server, get, harness, client, counselors):
        def invoke(h, stage, payload, capture=None):
            data = json.loads(payload['messages'][1]['content'])
            tools = {t['function']['name']:t['function']['parameters'] for t in payload.get('tools', [])}
            if h.audience != 'provided':
                self.assertNotIn('비밀표식', nh.encode(payload))
                self.assertNotIn('inspect_private_turn', tools)
                nh.public_only(data)
            if stage.startswith('client_'):
                turn = data['current_turn']
                self.assertEqual('retrieval_guidance' in data, not harness and turn>=12 and h.audience=='provided')
                if not harness:
                    self.assertNotIn('session_compaction', data)
                if h.audience=='provided' and turn > 1:
                    self.assertIn('비밀표식', nh.encode(data))
                return 'stage_client_inner', sample(tools['stage_client_inner'])
            if stage.startswith('judge_'):
                turn = data['current_turn']
                if harness and turn == 6 and 'load_clinical_skill' in tools:
                    self.assertIn('[Active Clinical Skill]', data)
                    return 'load_clinical_skill',dict(skill_id=data['[Active Clinical Skill]']['id'])
                if not harness:
                    self.assertFalse({'skill_catalog','session_compaction'} & data.keys())
                if 'update_working_board' in tools:
                    return 'update_working_board',sample(tools['update_working_board'])
                v = sample(tools['commit_counselor_turn'])
                v['utterance'] = ('알고 있어요. 여기 있어요.' if turn==2 else
                    '어제 직장에서 무슨 이야기가 오갔는지 좀 더 들려주시겠어요?')
                return 'commit_counselor_turn', v
            v = sample(payload['structured_outputs']['json'])
            if stage=='speech':
                v['utterance'] = '혼자 보고 싶어요.'
            elif stage=='review':
                v.update(decision='keep',issue='없음',replacement='')
            elif stage=='state':
                v['episodic_index']['private_gist'] = '비밀표식'
                if harness:
                    v['note_ops'] = [dict(op='add', kind='boundary', content='비밀표식')]*3
            elif stage in ('intervention_designer','scope_negotiator'):
                v['utterance_direction']='어제 퇴근 전에 어떤 일이 있었나요?'
            elif stage.endswith('_critique'):
                v={key:'직장에서 겪은 구체적 일을 더 살펴봅니다.' for key in v}
            return v

        def edit_call(config,backend,builder,event,cancel,system,user,schema,stage,**kwargs):
            data=kwargs['feedback_data']
            nh.public_only(data)
            self.assertNotIn('비밀표식', user)
            if stage=='working_board':
                self.assertIn('outside_life',system)
                self.assertIn('in_session_meta',system)
            if stage=='draft':
                self.assertIn('그거면 됐어요', system)
                self.assertEqual('[Active Clinical Skill]' in data,harness)
            v=sample(schema)
            if stage=='draft':
                v.update(move='explore',marker=dict(found=False,kind='none',quote=''),
                         reaction_check=dict(kind='none',target_turn=0),
                         utterance='지난번 직장에서 어떤 말을 들었는지 좀 더 이야기해 주시겠어요?')
            return v, {}

        body=dict(clients=[client],counselors=counselors,turns=13,compare_design='independent',
                  concurrency=4,retries=0,filenames=['gold_ccd_profile_001.json'],
                  profile_directory=profile_batch.DEFAULT_DIRECTORY)
        group=json.loads(post(server,'/api/batch_matrix/create',body))
        with patch.object(nh.Harness,'invoke',invoke),patch.object(rs,'call',edit_call):
            post(server,'/api/batch_matrix/start',{'id':group['id']})
            deadline=time.monotonic()+180
            while get('/api/batch_matrix/job?id='+group['id'])['status'] in ('running','stopping'):
                self.assertLess(time.monotonic(), deadline)
                time.sleep(.3)
        for jid in group['batches']:
            job=profile_batch.read(server,jid)
            self.assertEqual(job['status'],'completed',[r.get('error') for r in job['rows']])
            for row in job['rows']:
                doc=batch_store.read_document(profile_batch.directory(server,jid)/row['dialogue_file'])
                records=doc['client_state']['records']
                if harness:
                    self.assertTrue(all(len(r['pipeline']['note_ops']) <= (2 if r['turn']<=3 else 1) for r in records))
                    if row['branch']=='withheld':
                        self.assertTrue(all(not r['private_notes'] and not r['pipeline']['private_notes_injected']
                                            for r in records))
                cp=doc['session']['counselor_checkpoint']
                traces=[r['pipeline'] for r in cp['records']]
                self.assertEqual({t['route'] for t in traces},{'fast','full'})
                if cp['version']==counselors[1]:
                    checks = traces[0]['stages']
                    self.assertEqual(sum('짧은 수긍' in s.get('error','') for s in checks),1)
                    self.assertTrue(any(s.get('hollow_reply_soft_fallback') for s in checks))
                if cp['version']=='P4_neon7_harness2':
                    sixth=next(r['pipeline'] for r in cp['records'] if r['counselor_turn']==6)
                    self.assertEqual(len(sixth['loaded_skills']),1)
                    self.assertEqual([e['skill_source'] for e in sixth['skill_events']],['auto_hybrid','model_tool'])
