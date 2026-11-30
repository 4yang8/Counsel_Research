"""Decision-point pipelines tested at public API, model and checkpoint boundaries."""
import json
import time
import unittest
from itertools import product
from urllib.request import urlopen
from unittest.mock import patch

from client.Q4_neon4 import runtime as q
from counselor.P4_neon4 import runtime as counselor
from counselor.decision_points import decision_signals
from counselor.neon3 import check_commit
from counselor.rs_variants import runtime as variants
from runtime import neon_harness as nh, profile_batch
from storage import batch_store
from test_cm_rs_variants import sample, VariantModel
from test_lab import close, fixture, post


class DecisionPointTests(unittest.TestCase):
    def test_signal_thresholds_and_revisit(self):
        board = {'active_proposals': [{'proposal':'혼자 한 줄 메모하기'}]}
        self.assertFalse(decision_signals([], {}, 6))
        self.assertTrue(decision_signals([], {}, 7)[0]['no_proposal'])
        self.assertFalse(decision_signals([], board, 8))
        self.assertTrue(decision_signals([], {'active_proposals':[dict(proposal='잠시 기다린다', work_kind='기타')]}, 8))
        mirror = [{'role':'counselor', 'content':'그 말이 아직도 낯설게 느껴지나요?'}]
        self.assertFalse(decision_signals(mirror * 3, board, 5))
        self.assertEqual(decision_signals(mirror * 4, board, 6)[0]['mirrored_turns'], 4)
        parked = dict(origin_turn=1, summary='메모 공유', status='agreed')
        board.update(active_scene=dict(topic='가족', turns_spent=1), parked_items=[parked])
        records = [dict(counselor_turn=1, working_board={'active_scene':{'topic':'직장'}})]
        self.assertEqual(counselor.extra_signals([], board, records, 9)[0]['kind'], 'revisit_opportunity')
        records.append(dict(counselor_turn=8, working_board={**board, 'parked_items':[{**parked,'status':'revisited'}]}))
        self.assertFalse(counselor.extra_signals([], board, records, 10))

    def test_utterance_checks(self):
        keep = dict(decision='keep', issue='없음', replacement='')
        for invalid in ('turn 6에서 그랬어요.', '그랬습니다.', '…'):
            with self.assertRaises(ValueError):
                q.check_review(keep, '질문', invalid)
            with self.assertRaises(ValueError):
                q.check_review(dict(decision='revise', issue='턴 표기', replacement=invalid), '질문', '초안')
        q.check_review(dict(decision='revise', issue='턴 표기', replacement='혼자만 보고 싶어요.'), '질문', 'turn 6')
        value = dict(strategy='합의한 범위를 돌아본다.', debate_synthesis='다음 회기를 언급한다.', utterance='오늘 여기까지 할까요?')
        with self.assertRaisesRegex(ValueError, '막바지'):
            check_commit(value, [], [], early=True)

    def test_edit_marker_and_local_pace_repair(self):
        self.check_edit_repair('P4_edit5', '오늘 여기까지 할까요?', '오늘 여기까지 할까요?')

    def test_edit6_farewell_in_draft_and_revision(self):
        self.check_edit_repair('P4_edit6', '그럼 다음에 뵐게요.', '편하게 가세요.')

    def check_edit_repair(self, version, draft, revision):
        runtime = variants.RUNTIMES[version]
        public = [dict(role=role, content=line) for _ in range(6)
                  for role,line in [('counselor','어제 가장 어려웠던 일은 무엇이었나요?'),('client','직장에서 불편했어요.')]]
        calls = []
        def answer(config, backend, build, event, cancel, system, user, schema, stage, **kwargs):
            data = kwargs['feedback_data']
            calls.append(stage)
            v = sample(schema)
            if stage == 'scope_negotiator':
                self.assertIn('intervention_designer', data)
            if stage in ('plan','draft','revision'):
                self.assertIn('decision_point_needed',[s['kind'] for s in data['runtime_stall_signals']])
            if stage in ('draft','revision'):
                v.update(move='explore', check_turn=0, rupture_turn=0, reaction_check=dict(kind='none',target_turn=0),
                         marker=dict(found=True,kind='none',quote='그렇다'),
                         utterance=(draft if stage == 'draft' else revision) if calls.count(stage)==1 else '기록을 혼자 보는 것과 한 줄만 나누는 것 중 어디까지가 편하세요?')
                v['selection_reason']['choice']='intervention_designer_direct'
            if stage=='review':
                v['decision']='revise'
            return v, {}
        settings = dict(counselor_version=runtime.version, counselor_system_prompt=runtime.specification()['system_prompt'])
        with patch.object(variants,'call',answer):
            _, state, _ = runtime.run({}, dict(settings=settings,public_dialogue=public,planned_turns=30),None,None,
                                      lambda *a,**kw:None,lambda:False,None)
        self.assertEqual(calls,['working_board','intervention_designer','scope_negotiator','plan','draft','draft','review','revision','revision'])
        row = state['records'][-1]
        self.assertFalse(row['marker']['found'])
        self.assertEqual(row['selection_reason']['selected'], 'intervention_designer')

    def test_registered_cross_pairs(self):
        self.check_pairs(('Q4_edit3_pace','Q4_neon4'), ('P4_edit5','P4_neon4','P4_neon5'))

    def test_everyday_versions_registered_cross_pairs(self):
        self.check_pairs(('Q4_neon4', 'Q4_neon5'), ('P4_edit6', 'P4_neon6'))

    def check_pairs(self, clients, counselors):
        server, model, temp = fixture(model_handler=VariantModel)
        self.addCleanup(close, server, model, temp)
        def get(path):
            with urlopen(f'http://127.0.0.1:{server.server_port}'+path) as response:
                return json.load(response)
        opts = get('/api/profile_batch/options')
        self.assertTrue(set(clients) <= {r['id'] for r in opts['compare']['versions']})
        self.assertTrue(set(counselors) <= {r['id'] for r in opts['counselors']})
        profiles = {}
        def generate(h, stage, payload, capture=None):
            data = json.loads(payload['messages'][1]['content'])
            tools = {t['function']['name']:t['function']['parameters'] for t in payload.get('tools', [])}
            if h.audience == 'counselor':
                self.assertNotIn('PRIVATE_DETAIL', json.dumps(data))
            if tools:
                if stage.startswith('client'):
                    self.assertEqual(data['session_progress']['planned_turns'], 3)
                    self.assertEqual('inspect_private_turn' in tools,h.audience=='provided' and len(tools)>1)
                    if h.audience=='withheld':
                        self.assertNotIn('PRIVATE_DETAIL', json.dumps(data))
                    if data['current_turn']>1 and h.audience=='provided' and stage.endswith('_1'):
                        return 'inspect_private_turn', {'turns':[1]}
                    name = 'stage_client_inner'
                    v = sample(tools[name])
                    self.assertFalse({'relational_state','utterance'}.intersection(v))
                    v['private_position']['withheld_content'] = 'PRIVATE_DETAIL_'+str(data['current_turn'])
                    return name,v
                if 'update_working_board' in tools:
                    v = sample(tools['update_working_board'])
                    v['outside_situations'] = ['직장 장면 '+str(i) for i in range(52)]
                    return 'update_working_board', v
                v=sample(tools['commit_counselor_turn'])
                v['utterance']=('혼자서 기록해 보고 싶은 범위는 어느 정도인가요?' if data['current_turn'] == 3
                                else '이번에 직장에서 어느 장면을 먼저 살펴보고 싶으세요?')
                return 'commit_counselor_turn',v
            v = sample(payload['structured_outputs']['json'])
            if stage=='trait_router':
                profiles[h] = data['[Compact State / L1 Index]']['basic_profile']
            if stage=='speech':
                if h.config['_request_body']['experiment_version'] == 'Q4_neon5':
                    self.assertEqual(data['basic_profile'], profiles[h])
                    self.assertNotIn('PRIVATE_DETAIL', json.dumps(data['basic_profile']))
                    self.assertNotIn('episodic_index', data)
                else:
                    self.assertNotIn('basic_profile', data)
                self.assertNotIn('relational_state',data)
                self.assertIn('keep_unspoken',data)
                v['utterance']='turn 2에서 그랬어요.'
            elif stage=='review':
                issue = '턴 표기'
                if '부자연스러운 문어·은유' in payload['structured_outputs']['json']['properties']['issue']['enum']:
                    issue = '부자연스러운 문어·은유'
                v.update(decision='revise', issue=issue, replacement='혼자만 살펴보고 싶어요.')
            elif stage=='state':
                self.assertEqual(data['confirmed_utterance'],'혼자만 살펴보고 싶어요.')
                if h.audience=='withheld':
                    self.assertNotIn('relational_state', data)
                v['relational_state']['active_boundaries']='경계 '+str(data['session_progress']['current_turn'])
            elif stage=='scope_negotiator':
                v['utterance_direction']='혼자 기록하거나 공유할 범위를 선택합니다.'
                v['options']=['혼자 한 줄 기록','기록 없이 떠올리기']
            elif stage=='intervention_designer':
                v['utterance_direction']='어제 퇴근하기 전의 한 장면을 같이 살펴볼까요?'
            elif stage.endswith('_critique'):
                self.assertEqual(set(data['positions']), {'intervention_designer','scope_negotiator'})
                return {k:'내담자가 먼저 말한 공유 부담을 반영해 혼자 확인하는 범위를 남깁니다.' for k in v}
            return v

        body=dict(clients=clients,counselors=counselors,turns=3,compare_design='independent',
                  concurrency=4,retries=0,filenames=['gold_ccd_profile_001.json'],profile_directory=profile_batch.DEFAULT_DIRECTORY)
        group=json.loads(post(server,'/api/batch_matrix/create',body))
        with patch.object(nh.Harness,'invoke',generate):
            post(server,'/api/batch_matrix/start',{'id':group['id']})
            deadline=time.monotonic()+90
            while get('/api/batch_matrix/job?id='+group['id'])['status'] in ('running','stopping'):
                self.assertLess(time.monotonic(),deadline)
                time.sleep(.1)
        seen=set()
        for jid in group['batches']:
            job=profile_batch.read(server,jid)
            self.assertEqual(job['status'],'completed',[(r['branch'],r['error']) for r in job['rows']])
            for row in job['rows']:
                doc=batch_store.read_document(profile_batch.directory(server,jid)/row['dialogue_file'])
                session=doc['session']
                cv,pv,mode=session['client_version'],session['counselor_version'],row['branch']
                seen.add((cv,pv,mode))
                records=doc['client_state']['records']
                last=records[-1]
                if cv in ('Q4_neon4','Q4_neon5'):
                    self.assertEqual([r['relational_state']['active_boundaries'] for r in records],['경계 1','경계 2','경계 3'])
                    stages=[r['stage'] for r in last['pipeline']['stages']]
                    self.assertEqual(stages[-3:],['speech','review','state'])
                    self.assertEqual(last['retrieved_turns'], [1] if mode=='provided' else [])
                else:
                    stages={r['stage']:r for r in last['pipeline']['stages']}
                    self.assertEqual(stages['draft']['input']['session_progress']['planned_turns'],3)
                    if mode=='provided':
                        self.assertEqual(last['selection']['excluded'],[])
                    else:
                        self.assertNotIn('selection', stages)
                if pv in ('P4_neon4','P4_neon5','P4_neon6'):
                    board=session['counselor_checkpoint']['working_board']
                    self.assertEqual(board['outside_situations'],['직장 장면 '+str(i) for i in range(44 if pv in ('P4_neon5','P4_neon6') else 12,52)])
        self.assertEqual(seen,set(product(clients,counselors,('provided','withheld'))))
