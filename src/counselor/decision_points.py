"""Decision-point cues derived from public dialogue and the public working board."""
import re

from counselor.P4_neon2.runtime import echoes
from counselor.neon3 import passive_line
from runtime.experiment_schema import enum, obj

MIRROR = re.compile(r'(?:표현|단어|말씀|말이|느낌|감각|긴장|몸에서).{0,50}(?:들리|느껴|느끼|남아|어떠|어떤 느낌)')


def classify_proposals(schema):
    proposals = schema['properties']['active_proposals']
    fields = proposals['items']['properties']
    item = obj(**fields, work_kind=enum('생활 장면 선택', '잠정 해석', '실행 과제', '범위 협의', '기타'))
    return obj(**{**schema['properties'], 'active_proposals': {**proposals, 'items': item}})


def decision_signals(public, board, turn):
    streak = 0
    client_line = counselor_line = ''
    for row in public:
        line = row['content']
        if row['role'] == 'client':
            client_line = line
            continue
        mirrored = (passive_line(line) or echoes(line, client_line) or echoes(line, counselor_line)
                    or bool(MIRROR.search(line)))
        streak = streak + 1 if mirrored else 0
        counselor_line = line
    has_work = any(p['proposal'].strip() and p.get('work_kind') != '기타' for p in board.get('active_proposals', []))
    no_proposal = turn >= 7 and not has_work
    if no_proposal or streak >= 4:
        return [dict(kind='decision_point_needed', no_proposal=no_proposal, mirrored_turns=streak,
                     hint='공개된 일상 장면에 맞춰 지금 고르거나 수정할 수 있는 구체적인 작업과 범위를 제안하세요.')]
    return []
