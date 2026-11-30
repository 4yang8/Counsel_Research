"""Mock both independent branches through the public batch API and inspect saved traces."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.request import urlopen

from app import prompt_files
from client.Q4_neon6.runtime import check_client_draft
from counselor.proposal_routing import route, saturation
from counselor.rs_variants import runtime as rs
from runtime import neon_harness as nh, profile_batch
from storage import batch_store
from test_cm_rs_variants import sample, VariantModel
from test_lab import fixture, close, post

SPEC = importlib.util.spec_from_file_location('diagnose_batch_traces',
    Path(__file__).resolve().parents[1]/'scripts/diagnose_batch_traces.py')
diag = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(diag)


class GatedTests(unittest.TestCase):
    def test_gate(self):
        for text in ('','네...','123','그때 turn 4에서요', '제 2턴에는 달랐어요.',
                     '확인 루프가 돌아요.', '그럼 다음에 봬요.'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                check_client_draft(text, True)
        check_client_draft('모르겠어요…', True)
        check_client_draft('그럼 다음에 봬요.', False)

    def test_routing_and_saturation(self):
        def board(status, name='저녁에 혼자 한 줄 기록'):
            return dict(active_proposals=[dict(proposal=name,status=status)])
        public = [dict(role='client',content='사실 아직 많이 부담돼요.')]
        self.assertIn('proposal_boundary', route(public,board('proposed'),[],9,30)['route_reasons'])
        self.assertEqual(route(public,board('accepted'),[],9,30)['route'], 'fast')
        for turn in (3,4,27):
            self.assertEqual(route([],board('accepted'),[],turn,30)['route'],'full')
        self.assertEqual(route([],{},[],5,30)['route'],'full')
        for kind in ('stall_signal','decision_point_needed','revisit_opportunity','scene_saturation','meta_loop'):
            self.assertIn(kind,route([],{},[dict(kind=kind)],1,30)['route_reasons'])
        self.assertEqual(saturation(board('accepted'), [board('agreed','저녁에 혼자 한줄 기록')])[0]['turns'],2)
        self.assertFalse(saturation(board('negotiating'),[board('negotiating')]))
        self.assertTrue(saturation(board('negotiating'),[board('negotiating')]*2))
        self.assertFalse(saturation(board('accepted'),[board('accepted','직장 회의에서 이야기하기')]))

    def test_registered_pairs_and_real_handoffs(self):
        server, model, temp = fixture(model_handler=VariantModel)
        self.addCleanup(close,server,model,temp)
        def get(path):
            with urlopen(f'http://127.0.0.1:{server.server_port}'+path) as resp:
                return json.load(resp)
        opts = get('/api/profile_batch/options')
        self.assertIn('Q4_neon6',{r['id'] for r in opts['compare']['versions']})
        for counselor in ('P4_edit7','P4_neon7'):
            self.assertIn(counselor,{r['id'] for r in opts['counselors']})
            self.assertTrue(prompt_files.source(server,'counselor',counselor,'system')[0].is_file())
        self.assertTrue(prompt_files.source(server,'client','Q4_neon6','speech')[0].is_file())

        def generate(h, stage, payload, capture=None):
            data = json.loads(payload['messages'][1]['content'])
            tools = {t['function']['name']:t['function']['parameters'] for t in payload.get('tools', [])}
            if h.audience=='counselor':
                self.assertNotIn('HIDDEN_',json.dumps(payload,ensure_ascii=False))
                self.assertNotIn('inspect_private_turn',tools)
            if tools and stage.startswith('client'):
                n = data['current_turn']
                self.assertEqual(data['session_progress']['planned_turns'],7)
                if h.audience=='withheld':
                    self.assertNotIn('inspect_private_turn',tools)
                    self.assertNotIn('HIDDEN_',json.dumps(payload,ensure_ascii=False))
                    self.assertNotIn('relational_state',data['[Compact State / L1 Index]'])
                elif n>1 and stage.endswith('_1'):
                    return 'inspect_private_turn',dict(turns=[1])
                v = sample(tools['stage_client_inner'])
                v['private_position'].update(withheld_content=f'HIDDEN_{n}',intended_message='혼자 볼래요')
                v['response_plan'].update(action='머뭇거리며',reason='LONG_ANALYSIS')
                return 'stage_client_inner',v
            if 'update_working_board' in tools:
                return 'update_working_board',sample(tools['update_working_board'])
            if tools:
                v = sample(tools['commit_counselor_turn'])
                v['utterance']='어제 직장에서 무슨 일이 있었는지 조금 더 들려주시겠어요?'
                return 'commit_counselor_turn',v
            v = sample(payload['structured_outputs']['json'])
            if stage=='speech':
                retry = 'validation_feedback' in data
                self.assertEqual(set(data)-{'validation_feedback'}, {'core_intent','tone_cue','keep_unspoken','basic_profile','recent_dialogue','session_progress'})
                self.assertNotIn('LONG_ANALYSIS',json.dumps(data))
                v['utterance']='혼자 볼래요…' if retry else '네'
            elif stage=='review':
                n = int(data['keep_unspoken'].split('_')[1])
                if n==2:
                    v.update(decision='revise', issue='의도 반전',replacement='혼자만 보고 싶어요.')
                else:
                    v.update(decision='keep',issue='없음',replacement='')
            elif stage=='state':
                self.assertIn(data['confirmed_utterance'],('혼자만 보고 싶어요.','혼자 볼래요…'))
            elif stage in ('intervention_designer','scope_negotiator'):
                v['utterance_direction']='어제 퇴근 전에 어떤 일이 있었나요?'
            elif stage.endswith('_critique'):
                v={key:'직장에서 겪은 구체적 일을 더 살펴봅니다.' for key in v}
            return v

        def rs_call(config,backend,build,event,cancel,system,user,schema,stage,**kwargs):
            data=kwargs['feedback_data']
            self.assertNotIn('HIDDEN_',json.dumps(data))
            v=sample(schema)
            if stage=='draft':
                if data['route']=='fast':
                    self.assertFalse({'action_plan','candidates'}.intersection(data))
                    self.assertNotIn('selection_reason',v)
                v.update(move='explore',marker=dict(found=False,kind='none',quote=''),
                         reaction_check=dict(kind='none',target_turn=0),
                         utterance='지난번 직장에서 어떤 말을 들었는지 좀 더 이야기해 주시겠어요?')
            return v, {}
        body=dict(clients=['Q4_neon6'],counselors=['P4_edit7','P4_neon7'],turns=7,
                  compare_design='independent',concurrency=4,retries=0,
                  filenames=['gold_ccd_profile_001.json'],profile_directory=profile_batch.DEFAULT_DIRECTORY)
        group=json.loads(post(server,'/api/batch_matrix/create',body))
        with patch.object(nh.Harness,'invoke',generate),patch.object(rs,'call',rs_call):
            post(server,'/api/batch_matrix/start',{'id':group['id']})
            deadline=time.monotonic()+120
            while get('/api/batch_matrix/job?id='+group['id'])['status'] in ('running','stopping'):
                self.assertLess(time.monotonic(),deadline)
                time.sleep(.2)
        for jid in group['batches']:
            job=profile_batch.read(server,jid)
            self.assertEqual(job['status'],'completed',[r.get('error') for r in job['rows']])
            for row in job['rows']:
                doc=batch_store.read_document(profile_batch.directory(server,jid)/row['dialogue_file'])
                q=doc['client_state']['records']
                self.assertEqual(q[0]['utterance'],'혼자 볼래요…')
                self.assertEqual(q[1]['pipeline']['review_issue'],'의도 반전')
                self.assertEqual(q[1]['utterance'],'혼자만 보고 싶어요.')
                self.assertEqual(q[0]['pipeline']['review_decision'],'keep')
                self.assertTrue(all(r['pipeline']['code_gate_retries']==1 for r in q))
                self.assertEqual(q[-1]['retrieved_turns'],[1] if row['branch']=='provided' else [])
                cp=doc['session']['counselor_checkpoint']
                routes={r['pipeline']['route']:r['pipeline'] for r in cp['records']}
                self.assertEqual(set(routes),{'full','fast'})
                self.assertTrue(routes['full']['route_reasons'])
                fast={s['stage'] for s in routes['fast']['stages']}
                self.assertFalse({'intervention_designer','scope_negotiator','plan','scope_critique'} & fast)
                self.assertEqual(routes['fast']['llm_calls'],3 if cp['version']=='P4_edit7' else 2)
                successful = {s['stage'] for s in routes['full']['stages'] if 'error' not in s}
                self.assertTrue({'intervention_designer','scope_negotiator'} <= successful)
                self.assertEqual(len(successful),6)
                self.assertGreaterEqual(routes['full']['llm_calls'],6)

    def test_diagnostic_counts_and_privacy_exit(self):
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'session.json'
            trace=dict(route='fast',route_reasons=['ordinary_flow'],llm_calls=3,
                       runtime_signals=[dict(kind='proposal_tuning_saturated')])
            doc=dict(session=dict(client_version='Q4_neon6',counselor_version='P4_edit7',planned_turns=1,
                compare=dict(branch='withheld'),public_dialogue=[
                    dict(role='counselor',content='오늘은 어때요?'),dict(role='client',content='그냥 힘들어요.')],
                counselor_checkpoint=dict(records=[dict(move='explore',pipeline=trace)])),
                client_state=dict(records=[dict(pipeline=dict(review_decision='revise',code_gate_retries=1,
                                  llm_calls=6,tool_calls=[dict(name='inspect_private_turn')]))]))
            path.write_text(json.dumps(doc))
            (Path(td)/'metadata.json').write_text(json.dumps({'session': None}))
            out=Path(td)/'report.json'
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(diag.main([td,'--json-out',str(out)]),1)
            row=json.loads(out.read_text())['groups'][0]
            self.assertEqual((row['completion_pct'],row['fast_pct'],row['calls_per_turn']),(100,100,9))
            self.assertEqual((row['review_revise_pct'],row['private_reads'],row['saturated_turns']),(100,1,1))
