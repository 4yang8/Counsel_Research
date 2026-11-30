import unittest

from client.Q4_neon4.runtime import REVIEW as original_review
from client.Q4_neon5.runtime import REVIEW, check_review
from counselor.P4_neon6 import runtime as counselor
from runtime.experiment_schema import validate
from runtime.session_farewell import check_early_goodbye
from test_cm_rs_variants import sample


class EverydayVersionsTests(unittest.TestCase):
    def test_client_review_scope_and_pace(self):
        keep = dict(decision='keep', issue='없음', replacement='')
        revision = dict(decision='revise', issue='부자연스러운 문어·은유', replacement='오늘은 혼자서만 볼래요.')
        validate(revision, REVIEW)
        with self.assertRaises(ValueError):
            validate(revision, original_review)
        check_review(revision, '질문', '표현의 결이 바뀌었어요.', early=True)
        for bye in ('갈게요', '다음에 뵐게요.', '이제 갈게요.', '오늘 여기까지 할게요.'):
            with self.subTest(bye=bye), self.assertRaisesRegex(ValueError, '막바지'):
                check_review(keep, '질문', bye, early=True)
            with self.assertRaisesRegex(ValueError, '막바지'):
                check_review(dict(revision, replacement=bye), '질문', '다른 초안', early=True)
        check_review(keep, '질문', '다음에 뵐게요.', early=False)
        for text in ('퇴근하고 병원에 갈게요.', '오늘은 아빠 얘기만 여기까지 하고 싶어요.',
                     '친구에게 “다음에 봬요”라고 했어요.'):
            check_early_goodbye(text)

    def test_neon_judge_mid_session_and_closing(self):
        for speech in ('다음에 뵐게요.', '다음에 봬요.', '편하게 가세요.', '잘 가세요.', '이만 마치겠습니다.'):
            value = dict(utterance=speech, strategy='다음 단계 확인', debate_synthesis='범위를 확인한다.')
            with self.subTest(speech=speech), self.assertRaisesRegex(ValueError, '막바지'):
                counselor.validate_commit(value, [], [], early=True)
            counselor.validate_commit(value, [], [], early=False)

    def test_neon6_board_decision_and_negotiation(self):
        board = sample(counselor.board)
        for field in ('outside_situations','active_proposals','open_followups','parked_items'):
            board[field] = [sample(counselor.board['properties'][field]['items']) for _ in range(15)]
        slimmer = counselor.harness.__new__(counselor.harness)
        slim = slimmer.normalize_arguments('update_working_board',board)
        self.assertEqual([len(slim[k]) for k in ('outside_situations','active_proposals','open_followups','parked_items')], [8,6,6,6])
        self.assertTrue(counselor.extra_signals([], {}, [], 6)[0]['no_substantive_work'])

        class MirrorOnly:
            def structured(self, role, prompt, data, schema, check):
                value = sample(schema)
                if role == 'scope_negotiator':
                    value.update(utterance_direction='그냥 두기', options=['한 줄 메모', '혼자 보기'])
                else:
                    value['utterance_direction'] = '회의 때 들은 말 중 어느 말이 걸렸나요?'
                return check(value)

        with self.assertRaisesRegex(ValueError,'단순 반영'):
            counselor.debate(MirrorOnly(), dict.fromkeys(counselor.roles,'지침'), {'current_turn':3})
