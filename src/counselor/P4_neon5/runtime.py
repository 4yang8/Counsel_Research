"""What/How debate with a bounded public board and substantive work tracking."""
from copy import deepcopy
import re

from counselor import neon3
from counselor.P4_neon.runtime import parallel
from counselor.P4_neon2 import runtime as base
from counselor.P4_neon4.runtime import BOARD as PREVIOUS_BOARD, DecisionCounselor as Neon4, SCOPE
from counselor.decision_points import decision_signals
from runtime import neon_harness as nh

LIMITS = dict(outside_situations=8, active_proposals=6, open_followups=6, parked_items=6)
CHAR_LIMIT = 180
BOARD = deepcopy(PREVIOUS_BOARD)
for name, limit in LIMITS.items():
    listing = BOARD['properties'][name]
    listing['maxItems'] = limit
    item = listing['items']
    for field in item.get('properties', {'text':item}).values():
        if field['type'] == 'string' and 'enum' not in field:
            field['maxLength'] = CHAR_LIMIT

SUBSTANTIVE_WORK_KINDS = ('잠정 해석', '실행 과제', '범위 협의')
MIRROR_ONLY = re.compile(r'질문(?:을)?\s*(?:없이|생략|붙이지\s*않)|거울처럼|그냥\s*두(?:기|는|세요)|아무것도\s*안\s*하|단순\s*반영')


def shorten(text):
    if not isinstance(text, str) or len(text) <= CHAR_LIMIT:
        return text
    prefix = text[:CHAR_LIMIT]
    # Keep a whole sentence or word when possible.
    stops = list(re.finditer(r'[.!?。](?=\s|$)|\s+', prefix))
    if stops:
        return prefix[:stops[-1].end()].rstrip() or prefix
    return prefix


class BoardHarness(neon3.CounselorHarness):
    def normalize_arguments(self, name, args):
        if name != 'update_working_board' or not isinstance(args, dict):
            return args
        result = dict(args)
        for key, limit in LIMITS.items():
            rows = args.get(key)
            if not isinstance(rows, list):
                continue
            terminal = {'active_proposals':'deferred', 'parked_items':'revisited'}.get(key)
            if terminal and len(rows) > limit:
                ranked = sorted(enumerate(rows), key=lambda pair: (
                    isinstance(pair[1], dict) and pair[1].get('status') != terminal, pair[0]))
                rows = [r for _, r in sorted(ranked[-limit:])]
            fields = BOARD['properties'][key]['items'].get('properties', {})
            result[key] = [{k: shorten(v) if fields.get(k, {}).get('maxLength') == CHAR_LIMIT else v
                            for k,v in row.items()} if isinstance(row, dict) else shorten(row)
                           for row in rows[-limit:]]
        return result


def substantive_work(board):
    return {tuple(' '.join(str(p[k]).split()) for k in ('work_kind','proposal','scope','status'))
            for p in board.get('active_proposals', []) if p.get('work_kind') in SUBSTANTIVE_WORK_KINDS}


def check_direction(text):
    if neon3.passive_line(text) or MIRROR_ONLY.search(text):
        raise ValueError('단순 반영·대기 대신 내담자가 조정할 구체적 방식이나 범위를 제시하세요.')


def check_scope(value):
    base.korean_fields(value, SCOPE)
    for text in [value['utterance_direction'], *value['options']]:
        check_direction(text)
    if value['options'][0].strip() == value['options'][1].strip():
        raise ValueError('조정할 수 있는 두 가지 서로 다른 범위를 제시하세요.')
    return value


class DecisionCounselor(Neon4):
    labels = {'P4_neon5': '슬림 작업 메모 · 실질 작업 선택과 범위 조율'}
    harness = BoardHarness

    def __init__(self):
        neon3.Counselor.__init__(self, 'P4_neon5')
        self.pace = self.arc = True
        self.board = BOARD
        self.update_tool = nh.tool('update_working_board', '살아 있는 작업과 최근 장면만 간결하게 갱신하세요.', BOARD)

    def extra_signals(self, public, board, records, turn):
        visited = {item['origin_turn'] for b in [board, *(r['working_board'] for r in records)]
                   for item in b.get('parked_items',[]) if item['status'] == 'revisited'}
        pending = {**board, 'parked_items':[item for item in board.get('parked_items',[])
                                            if item['origin_turn'] not in visited]}
        arc = neon3.arc_signals(pending, records, turn)
        signals = [s for s in arc if s['kind'] != 'revisit_opportunity']
        revisits = [s for s in arc if s['kind'] == 'revisit_opportunity']
        if revisits:
            signals.append(min(revisits, key=lambda s: s['origin_turn']))
        no_work = turn >= 6 and not substantive_work(board)
        # A reorder or an item aging out is not a new proposal or a scope change.
        stale = False
        if len(records) >= 6:
            prior = substantive_work(records[-7]['working_board']) if len(records) > 6 else set()
            stale = True
            for row in records[-6:]:
                work = substantive_work(row['working_board'])
                if work - prior:
                    stale = False
                prior = work
        mirror = next((s['mirrored_turns'] for s in decision_signals(public, board, turn)), 0)
        if no_work or stale or mirror >= 4:
            signals.append(dict(kind='decision_point_needed', no_substantive_work=no_work, unchanged_six_turns=stale,
                                mirrored_turns=mirror, hint='정정 가능한 가설·작은 행동·공유 범위 중 하나를 협의하세요.'))
        return signals

    def debate(self, h, prompts, data):
        def designer(value):
            base.check_position(value, 'progress')
            check_direction(value['utterance_direction'])
            needed = any(s['kind'] == 'decision_point_needed' for s in data.get('[RUNTIME_SIGNAL]', []))
            if data['current_turn'] >= 6 and needed and value['forward_action'] == '생활 장면 구체화':
                raise ValueError('실질 작업을 선택할 시점입니다. 관점 연결·작은 시도·범위 협의 중 하나를 제시하세요.')
            return value

        def position(role):
            schema, check = (base.PROGRESS, designer) if role == 'intervention_designer' else (SCOPE, check_scope)
            return h.structured(role, prompts[role], data, schema, check)

        positions = parallel(self.roles[:2], position)
        def critique(role):
            target = 'intervention_designer' if role == 'scope_critique' else 'scope_negotiator'
            return h.structured(role, prompts[role], {**data, 'positions':positions, 'critique_target':target},
                                base.CRITIQUE, lambda v: base.korean_fields(v, base.CRITIQUE))
        return {'positions':positions, 'critique':parallel(self.roles[2:], critique)}
