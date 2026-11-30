"""State-gated public What/How debate and a shared board-first Judge."""
from copy import deepcopy

from counselor.P4_neon import runtime as original
from counselor.P4_neon2 import runtime as base
from counselor.P4_neon5.runtime import BOARD, check_direction
from counselor.P4_neon6.runtime import DecisionCounselor as EverydayCounselor
from counselor import neon3
from counselor.proposal_routing import route, saturation
from runtime import neon_harness as nh
from runtime.experiment_schema import array, obj

SCOPE = obj(**base.POSITION['properties'], options=array(base.TEXT, 2))


class DecisionCounselor(EverydayCounselor):
    labels = {'P4_neon7': '공개 신호로 선택하는 경량 상담·작업 토론'}

    def __init__(self):
        neon3.Counselor.__init__(self, 'P4_neon7')
        self.pace = self.arc = True
        self.board = deepcopy(BOARD)
        states = self.board['properties']['active_proposals']['items']['properties']['status']['enum']
        states.extend(s for s in ('offered','negotiating','accepted') if s not in states)
        self.update_tool = nh.tool('update_working_board', '현재 공개된 사안과 합의 범위를 갱신하세요.', self.board)

    def extra_signals(self, public, board, records, turn):
        # The current input board is the most recently committed record.
        earlier = [r['working_board'] for r in records[:-1]]
        return super().extra_signals(public, board, records, turn) + saturation(board, earlier)

    def debate(self, h, prompts, data):
        state = data['[Compact State / L1 Index]']
        signals = data.get('[RUNTIME_SIGNAL]', [])
        decision = route(data['[Recent Dialogue Window]'], state['working_board'], signals,
                         data['current_turn'], state['planned_turns'])
        data.update(decision)
        h.trace.update(decision)
        if decision['route'] == 'fast':
            return {}
        clash = 'proposal_boundary' in decision['route_reasons']
        saturated = any(s['kind'] == 'proposal_tuning_saturated' for s in signals)

        def check_scope(value):
            base.korean_fields(value, SCOPE)
            check_direction(value['utterance_direction'])
            if clash and not saturated and len(set(s.strip() for s in value['options'])) != 2:
                raise ValueError('실제 범위 충돌에서만 내부 비교용으로 서로 다른 두 범위를 적으세요.')
            return value

        def designer(value):
            base.check_position(value, 'progress')
            check_direction(value['utterance_direction'])
            return value

        def position(role):
            schema, check = (base.PROGRESS, designer) if role == 'intervention_designer' else (SCOPE, check_scope)
            return h.structured(role, prompts[role], data, schema, check)

        positions = original.parallel(self.roles[:2], position)

        def critique(role):
            target = 'intervention_designer' if role == 'scope_critique' else 'scope_negotiator'
            context = {**data, 'positions':positions, 'critique_target':target}
            return h.structured(role, prompts[role], context, base.CRITIQUE,
                                lambda v: base.korean_fields(v, base.CRITIQUE))

        return dict(positions=positions, critique=original.parallel(self.roles[2:], critique))

