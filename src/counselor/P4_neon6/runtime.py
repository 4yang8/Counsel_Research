"""Everyday-language judge using the Neon5 debate, board and decision signals."""
from counselor import neon3
from counselor.P4_neon5.runtime import BOARD, DecisionCounselor as Neon5
from runtime import neon_harness as nh
from runtime.session_farewell import check_early_goodbye


class DecisionCounselor(Neon5):
    labels = {'P4_neon6': '생활 사건 중심 제안과 범위 조율 · 일상 상담체'}

    def __init__(self):
        neon3.Counselor.__init__(self, 'P4_neon6')
        self.pace = self.arc = True
        self.board = BOARD
        self.update_tool = nh.tool('update_working_board', '살아 있는 작업과 최근 장면만 간결하게 갱신하세요.', BOARD)

    @staticmethod
    def validate_commit(value, signals, public, *, early=False):
        if early:
            check_early_goodbye(value['utterance'])
        neon3.check_commit(value, signals, public, early=early)
