"""Parallel clinical work design and scope negotiation, followed by cross-critique."""
from counselor import neon3
from counselor.P4_neon.runtime import parallel
from counselor.P4_neon2 import runtime as base
from counselor.decision_points import classify_proposals, decision_signals
from runtime import neon_harness as nh
from runtime.experiment_schema import TURN, array, enum, obj

ROLES = ('intervention_designer', 'scope_negotiator', 'scope_critique', 'intervention_critique')
LISTS = ('outside_situations', 'active_proposals', 'open_followups', 'parked_items')
LIMIT = 40
BOARD = classify_proposals(obj(**{**neon3.ARC_BOARD['properties'],
               **{name: array(base.BOARD['properties'][name]['items'], LIMIT) for name in LISTS[:-1]},
               'parked_items': array(obj(origin_turn=TURN, summary=base.TEXT,
                                         status=enum('proposed', 'agreed', 'deferred', 'revisited')), LIMIT)}))
SCOPE = obj(**base.POSITION['properties'], options=array(base.TEXT, 2) | {'minItems': 2})


class BoardHarness(neon3.CounselorHarness):
    def normalize_arguments(self, name, args):
        if name != 'update_working_board' or not isinstance(args, dict):
            return args
        return {k: v[-LIMIT:] if k in LISTS and isinstance(v, list) else v for k, v in args.items()}


class DecisionCounselor(neon3.Counselor):
    roles = ROLES
    labels = {'P4_neon4': '작업 설계와 범위 조율 · 상호 비판'}
    harness = BoardHarness
    SUBAGENT_PROMPTS = {k: {'label': k, 'filename': k + '.md'} for k in ROLES}

    def __init__(self):
        super().__init__('P4_neon4')
        self.pace = self.arc = True
        self.board = BOARD
        self.update_tool = nh.tool('update_working_board', '시간순으로 작업 메모를 갱신하고 재방문한 사안을 표시하세요.', BOARD)

    def extra_signals(self, public, board, records, turn):
        seen = {(p['origin_turn'], p['summary']) for b in [board, *(r['working_board'] for r in records)]
                for p in b.get('parked_items', []) if p['status'] == 'revisited'}
        pending = {**board, 'parked_items': [p for p in board.get('parked_items', [])
                                            if (p['origin_turn'], p['summary']) not in seen]}
        return neon3.arc_signals(pending, records, turn) + decision_signals(public, board, turn)

    def debate(self, h, prompts, data):
        def check_scope(value):
            base.korean_fields(value, SCOPE)
            if value['options'][0].strip() == value['options'][1].strip():
                raise ValueError('내담자가 고를 수 있는 서로 다른 두 범위를 작성하세요.')
            return value

        def position(role):
            if role == 'intervention_designer':
                return h.structured(role, prompts[role], data, base.PROGRESS, lambda v: base.check_position(v, 'progress'))
            return h.structured(role, prompts[role], data, SCOPE, check_scope)

        positions = parallel(self.roles[:2], position)
        targets = {'scope_critique': 'intervention_designer', 'intervention_critique': 'scope_negotiator'}

        def critique(role):
            inputs = {**data, 'positions': positions, 'critique_target': targets[role]}
            return h.structured(role, prompts[role], inputs, base.CRITIQUE, lambda v: base.korean_fields(v, base.CRITIQUE))

        return {'positions': positions, 'critique': parallel(self.roles[2:], critique)}
