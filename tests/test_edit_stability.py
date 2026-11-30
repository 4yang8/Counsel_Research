"""Regressions for the Edit baselines on a long candidate list and local draft repair."""
import unittest
from collections import Counter
from unittest.mock import patch

from client.memory_access import cm_selection as memory
from client.memory_access.memory import chunk
from counselor.rs_variants import edit4, runtime as variants
from test_cm_rs_variants import sample


class EditStabilityTests(unittest.TestCase):
    def test_all_thirty_candidates_survive_compaction(self):
        long_text = '초반 사안의 우려를 아직 말하지 않았습니다. ' * 100
        pos = dict.fromkeys(('withheld_content','withholding_reason','intended_message'), long_text)
        records = [dict(turn=t, utterance=long_text, inner={'private_position':pos,
                   'appraisal':{'immediate_feeling':long_text}, 'raw_only':str(t)}) for t in range(1,31)]
        sizes = []
        def select(stage, data, schema, instruction):
            rows = data['private_turns']
            self.assertEqual([r['turn'] for r in rows], list(range(1,31)))
            self.assertEqual(set(rows[0]), {'turn','public_gist','immediate_feeling',*pos})
            self.assertEqual(schema['properties']['turns']['maxItems'], 3)
            sizes.append(len(rows[0]['withheld_content']))
            if len(sizes) < 3:
                raise memory.SelectionOverflow('server_context_limit')
            return {'turns':[1,15,30]}
        raw, audit = memory.select_compact(records, {}, select, '선별')
        self.assertEqual(sizes, [64,32,16])
        self.assertEqual(audit['excluded'], [])
        self.assertEqual(audit['candidate_turns'], list(range(1,31)))
        self.assertEqual(raw, [chunk(records[i]) for i in (0,14,29)])
        def overflow(*args, **kwargs):
            raise memory.SelectionOverflow('server_context_limit')
        with self.assertRaises(memory.SelectionOverflow):
            memory.select_compact(records, {}, overflow, '선별')

    def test_seed_and_two_kinds_of_withheld_content(self):
        seed = dict(turn=1, inner='과거의 자유 형식 기록', utterance='기다려요.')
        self.assertEqual(memory.candidate_view(seed, 64)['inner_gist'], seed['inner'])
        text = '개인사: ' + '어려웠던 직장 상황 ' * 30 + '\n상담사 반응: 거절하면 실망할까 두렵다'
        seed['inner'] = {'private_position':{'withheld_content':text}}
        view = memory.candidate_view(seed, 64)
        self.assertIn('거절하면',view['withheld_content'])
        self.assertLessEqual(len(view['withheld_content']),64)

    def test_check_targets(self):
        for move, legacy, kind, target, expected in (
                ('check_in',0,'none',0,0), ('check_in',0,'check_in',0,0),
                ('check_in',2,'none',0,2), ('check_in',1,'check_in',2,2),
                ('rupture_explore',2,'none',0,2)):
            key = 'check_turn' if move == 'check_in' else 'rupture_turn'
            row = {'move':move, key:legacy, 'reaction_check':dict(kind=kind, target_turn=target)}
            edit4.align_check(row)
            self.assertEqual(row[key], expected)
            self.assertEqual(row['reaction_check'], dict(kind=move if expected else 'none', target_turn=expected))

    def test_signal_detection_and_spoken_text(self):
        earlier = '조금 천천히 생각해도 괜찮을까요?'
        public = [{'role':r,'content':s} for r,s in [('client', earlier),('counselor', earlier),
                  ('client','네.'), ('counselor','아무것도 안 보탤게요.'), ('client','…')]]
        board = dict(conversation_mode='in_session_meta', consecutive_mode_turns=2, stall_signal={'present':False})
        signals = edit4.runtime_stall_signals(public, board)
        self.assertEqual({s['kind']:s['count'] for s in signals},dict(short_replies=2,repeated_reflection=2,meta_loop=2))
        for text in ('','…','발화하지 않음. 세션 종료.','[세션 종료]','English only'):
            with self.assertRaises(ValueError):
                edit4.check_utterance(text, [], public)
        for text in ('네.', '그 사안은 애써 결정하려고 하지 말고 지금은 그냥 두세요.',
                     '지금 해주신 이야기에는 아무것도 안 보탤게요.'):
            with self.assertRaises(ValueError):
                edit4.check_utterance(text, signals, public)
        line = '그 제안을 집에서 혼자 시도했을 때에는 어느 점이 특히 부담스러웠어요?'
        with self.assertRaises(ValueError):
            edit4.check_utterance(line.replace('특히','가장'), signals, [{'role':'counselor','content':line}])
        edit4.check_utterance('함께 보는 건 내려놓고 혼자 생각해 볼 만한 장면부터 정해 볼까요?', signals, public)

    def test_local_retry_and_unverified_marker(self):
        runtime = variants.RUNTIMES['P4_edit4']
        calls = Counter()
        public = [{'role':r,'content':s} for _ in range(2) for r,s in [('counselor','그렇군요.'), ('client','네.')]]
        def answer(config, backend, build, event, cancel, system, user, schema, stage, **kwargs):
            calls[stage] += 1
            data = kwargs['feedback_data']
            v = sample(schema)
            if stage in ('plan','draft','revision','review'):
                self.assertIn('short_replies',[s['kind'] for s in data['runtime_stall_signals']])
            if stage in ('draft','revision'):
                v.update(move='check_in', check_turn=0, rupture_turn=0, reaction_check={'kind':'none','target_turn':0},
                         marker={'found':True,'kind':'short','quote':'다른 표현'},
                         utterance='한꺼번에 정하기가 부담스럽다면 혼자 해볼 수 있는 작은 범위는 어떨까요?')
                v['selection_reason']['choice'] = 'other_independent'
                if calls[stage] == 1:
                    v['utterance'] = '…' if stage == 'draft' else '당장은 함께 그 마음을 그냥 두세요.'
                else:
                    self.assertIn('validation_feedback',data)
            if stage == 'review':
                v['decision'] = 'revise'
            return v, {}
        settings = dict(counselor_version=runtime.version, counselor_system_prompt=runtime.specification()['system_prompt'])
        with patch.object(variants, 'call', answer):
            _, state, _ = runtime.run({}, dict(settings=settings,public_dialogue=public), None, None,
                                      lambda *a,**kw:None, lambda:False, None)
        self.assertEqual(calls,dict(working_board=1,attunement=1,progress=1,plan=1,draft=2,review=1,revision=2))
        row = state['records'][0]
        self.assertFalse(row['marker']['valid'])
        self.assertEqual(row['marker']['quote'], '다른 표현')
        self.assertEqual(state['pending'], [])
        self.assertFalse(row['check']['is_check'])
