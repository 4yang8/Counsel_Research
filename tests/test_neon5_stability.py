"""Local transport, clinical decision and bounded board regression tests."""
import json
import unittest
from contextlib import nullcontext
from types import SimpleNamespace

from counselor import neon3
from counselor.P3rs.runtime import call
from counselor.P4_neon5 import runtime as counselor
from counselor.P4_neon5.runtime import BoardHarness, BOARD, LIMITS, check_scope
from counselor.rs_variants import edit4
from runtime import generation_recovery as recovery, neon_harness as nh
from runtime.experiment_schema import obj, validate
from test_cm_rs_variants import sample


def build(config, body, tools, preview):
    return dict(messages=[{'role':'system','content':body['system_prompt']}, *body['messages']],
                tools=tools, max_tokens=4096)


def stream(delta, finish):
    return [json.dumps({'choices':[{'delta':delta,'finish_reason':finish}]}), '[DONE]']


def backend(*responses):
    requests = []
    def upstream(config, path, payload):
        requests.append((payload['max_tokens'],payload['messages'][1]['content']))
        return nullcontext(responses[len(requests)-1])
    return SimpleNamespace(upstream=upstream,stream_events=iter,inspect_prompt=None,requests=requests)


def harness(api):
    return BoardHarness('counselor', {'inspect_prompt':False}, build, api.upstream, iter,
                          None, lambda *a,**kw:None, lambda:False)


class Neon5StabilityTests(unittest.TestCase):
    def test_length_recovery_at_both_transports(self):
        schema = obj(note={'type':'string'})
        for raw, valid in [('{"note":"완료"}'+'\n'*12000, True), ('{"note":', False),
                           ('{}',False), ('{} {}',False), ('[]',False)]:
            api = backend(stream({'content':raw},'length'))
            events = []
            def receive(kind, **fields):
                if kind == 'model_result':
                    events.append(fields)
            with self.subTest(raw=raw[:20]), nullcontext() if valid else self.assertRaises(ValueError):
                value,_ = call({'generation':{},'inspect_prompt':False}, api, build, receive,
                               lambda:False, '지침','입력',schema,'test')
                self.assertEqual(value,{'note':'완료'})
            self.assertEqual([r.get('recovered_length_whitespace') for r in events], [True] if valid else [])
            h = harness(backend(*([stream({'content':raw},'length')]*3)))
            with self.subTest(mode='neon',raw=raw[:20]), nullcontext() if valid else self.assertRaises(ValueError):
                self.assertEqual(h.structured('test','지침',{},schema),{'note':'완료'})
            self.assertEqual(h.trace['stages'][-1].get('recovered_length_whitespace',False),valid)

    def test_cut_tool_budget_and_feedback_are_local(self):
        tool = nh.tool('submit','제출',obj(note={'type':'string'}))
        def result(arguments,finish):
            return stream({'tool_calls':[{'index':0,'id':'one','function':{'name':'submit','arguments':arguments}}]},finish)
        api = backend(result('{"note":','length'), result('{"note":"완료"}','tool_calls'),
                      stream({'content':'{"note":"다음"}'}, 'stop'))
        h = harness(api)
        executed = []
        def dispatch(name,args):
            executed.append(args)
            return {'ok':True}
        h.loop('judge','지침',{},lambda left:[tool],dispatch,'submit')
        h.structured('next','지침',{},tool['function']['parameters'])
        self.assertEqual([n for n,_ in api.requests],[4096,8192,4096])
        self.assertIn('간결하게',json.loads(api.requests[1][1])['validation_feedback'])
        self.assertEqual(executed,[{'note':'완료'}])
        self.assertNotIn('validation_feedback',api.requests[-1][1])

    def test_stall_is_soft_only_on_final_attempt(self):
        short='여기, 그대로 두는 거예요.'
        fields=dict(strategy='합의 확인', debate_synthesis='범위를 확인한다.')
        api=backend()
        for check in (lambda s,signals: neon3.check_commit(dict(fields,utterance=s),signals,[],early=True),
                      lambda s,signals: edit4.check_utterance(s,signals,[])):
            for kind in ('revisit_opportunity','scene_saturation','decision_point_needed'):
                check(short,[{'kind':kind}])
            h=harness(api)
            h.recover('draft',lambda fb:check(short,[{'kind':'short_replies'}]))
            self.assertEqual(len(h.trace['stages']),3)
            self.assertTrue(h.trace['stages'][-1]['stagnation_soft_fallback'])
            self.assertIn('stagnation_reason',h.trace['stages'][-1])
            for speech in ('…','(침묵)','발화하지 않음. 세션 종료.', '<tag>확인</tag>', 'Only English'):
                with recovery.attempt(True), self.assertRaises(ValueError):
                    check(speech,[{'kind':'short_replies'}])
        with recovery.attempt(True), self.assertRaisesRegex(ValueError,'막바지'):
            neon3.check_commit(dict(fields,utterance='조심히 가세요.'),[{'kind':'meta_loop'}],[],early=True)

    def test_slim_board_retains_open_then_recent(self):
        board=sample(BOARD)
        long='길게 남은 한 장면입니다. '*60
        for key in LIMITS:
            item=BOARD['properties'][key]['items']
            rows=[]
            for i in range(18):
                if item['type']=='string':
                    rows.append(str(i)+' '+long)
                else:
                    row=sample(item)
                    if key=='active_proposals':
                        row.update(proposal=str(i)+' '+long,scope=long,status='agreed' if i<3 else 'deferred')
                    else:
                        row.update(origin_turn=i+1,summary=long,status='proposed' if i<3 else 'revisited')
                    rows.append(row)
            board[key]=rows
        slim=harness(backend()).normalize_arguments('update_working_board',board)
        validate(slim,BOARD)
        self.assertEqual({k:len(slim[k]) for k in LIMITS},LIMITS)
        self.assertTrue(slim['outside_situations'][0].startswith('10 '))
        self.assertEqual([r['origin_turn'] for r in slim['parked_items']],[1,2,3,16,17,18])
        self.assertEqual([r['proposal'].split()[0] for r in slim['active_proposals']],['0','1','2','15','16','17'])
        self.assertEqual(len(board['active_proposals']),18)

    def test_proposals_history_and_revisits(self):
        runtime=counselor
        board={'active_scene':dict(topic='회사',turns_spent=1),'parked_items':[],
               'active_proposals':[dict(work_kind='생활 장면 선택',proposal='루틴을 묻기',scope='하루',status='agreed')]}
        self.assertFalse(runtime.extra_signals([],board,[],5))
        self.assertTrue(runtime.extra_signals([],board,[],6)[0]['no_substantive_work'])
        board['active_proposals'][0]['work_kind']='범위 협의'
        records=[dict(counselor_turn=t,working_board={**board,'active_scene':dict(topic='가족',turns_spent=1)})
                 for t in range(1,9)]
        signals=runtime.extra_signals([],board,records,9)
        self.assertTrue(signals[0]['unchanged_six_turns'])
        new=dict(board['active_proposals'][0],scope='한 줄만')
        records[-1]['working_board']={**board,'active_proposals':[new]}
        self.assertFalse(runtime.extra_signals([],records[-1]['working_board'],records,9))
        records[0]['working_board']['parked_items']=[dict(origin_turn=1,summary='옛 문구',status='revisited')]
        board['parked_items']=[dict(origin_turn=t,summary='새 문구',status='deferred') for t in (3,1,2)]
        signals=runtime.extra_signals([],board,records,10)
        self.assertEqual([s['origin_turn'] for s in signals if s['kind']=='revisit_opportunity'],[2])

    def test_passive_negotiator_and_designer(self):
        value=dict(strategy='범위 조율',public_basis='공유 부담',utterance_direction='혼자 기록할 범위를 정한다.',
                   options=['한 줄 기록','한 장면 떠올리기'])
        check_scope(value)
        for passive in ('질문 없이 끝낸다','거울처럼 되비추기','그냥 두기','아무것도 안 하기'):
            for changed in (dict(value,utterance_direction=passive),dict(value,options=[passive,'한 줄 기록'])):
                with self.assertRaises(ValueError):
                    check_scope(changed)
        class Candidates:
            def structured(self,role,prompt,data,schema,check):
                if role=='scope_negotiator':
                    return check(value)
                design=dict(strategy='작업 설계',public_basis='일상',utterance_direction='최근의 하루를 설명해 보실래요?',
                            forward_action='생활 장면 구체화')
                return check(design)
        with self.assertRaisesRegex(ValueError,'실질 작업'):
            counselor.debate(Candidates(),dict.fromkeys(counselor.roles,'지침'),
                     {'current_turn':7,'[RUNTIME_SIGNAL]':[dict(kind='decision_point_needed')]})
