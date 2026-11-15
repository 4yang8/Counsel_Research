"""20261113_v2 contracts; historical records are never edited by these helpers."""
import copy

from runtime.experiment_schema import obj, array, enum, TURN

REVISION = 'process_revision: 20261113_v2'
LABEL = '20261113_v2'
SHORT = {'type': 'string', 'maxLength': 300}
KINDS = enum('counselor_reaction', 'personal_experience')
GROUPS = obj(personal_content=SHORT, personal_reason=SHORT,
             counselor_reaction=SHORT, counselor_reason=SHORT)
RULES = (
    '\n이번 요청의 단계만 수행하세요. 프로필·선택 특성은 인물 배경이고 public_dialogue는 공개 기록입니다. '
    '과거 비공개 경험의 참조 번호는 allowed_memory_turns에 있는 번호만 허용됩니다. '
    '번호가 없으면 experience_links와 experience_review는 빈 목록입니다. '
    '프로필의 상황 번호나 공개 발화 번호를 비공개 사건 번호로 바꾸지 마세요. '
    '각 설명은 현재 판단에 필요한 내용만 간결하게 적고 같은 설명을 여러 필드에서 반복하지 마세요.'
)


def allowed(data):
    return sorted({r['turn'] for r in data.get('private_turns', [])}
                  | {e['origin_turn'] for e in data.get('event_state', [])})


def ids_schema(ids):
    return {'type': 'integer', 'enum': sorted(ids)} if ids else TURN


def bounded_array(item, ids):
    return array(item, len(ids))


def cognitive_schema(base, ids, turn, strict=False):
    schema = copy.deepcopy(base)
    props = schema['properties']
    if 'private_position' in props:
        pp = props['private_position']
        for key in ('withheld_content', 'withholding_reason'):
            pp['properties'].pop(key, None)
            if key in pp['required']: pp['required'].remove(key)
        pp['properties']['withheld_groups'] = GROUPS
        pp['required'].append('withheld_groups')
    evidence = array({'type': 'integer', 'minimum': 1, 'maximum': turn}, 8)
    evidence['minItems'] = 1
    link = obj(origin_turn=ids_schema(ids),
               status=enum('maintained', 'changed', 'not_relevant', 'uncertain'),
               reason=SHORT, influence=SHORT, evidence_turns=evidence)
    props['experience_links'] = bounded_array(link, ids)
    if 'experience_links' not in schema['required']: schema['required'].append('experience_links')
    if strict:
        props['experience_review'] = bounded_array(
            obj(origin_turn=ids_schema(ids), relevance=enum('related', 'not_relevant', 'uncertain')), ids)
        props['experience_review']['minItems'] = len(ids)
        schema['required'].append('experience_review')
    return schema


def expression_schema(base, separate_basis=True):
    schema = cognitive_schema(base, [], 1)
    del schema['properties']['experience_links']
    schema['required'].remove('experience_links')
    if separate_basis:
        schema['properties']['expression_basis'] = SHORT
        schema['required'].append('expression_basis')
    return schema


def check_links(value, ids, turn, strict=False):
    from .cm_runtime import validate_links
    validate_links(value['experience_links'], ids, turn)
    if strict:
        rows = value['experience_review']
        found = [r['origin_turn'] for r in rows]
        if len(found) != len(set(found)) or set(found) != set(ids):
            raise ValueError('experience_review에서 허용된 사건을 정확히 한 번씩 짧게 분류하세요: '+str(ids))
        related = {r['origin_turn'] for r in rows if r['relevance'] == 'related'}
        if {r['origin_turn'] for r in value['experience_links']} != related:
            raise ValueError('experience_links는 related로 분류한 사건만 빠짐없이 상세 검토하세요: '+str(sorted(related)))


def restore_compatibility(inner):
    """Keep existing readers/evaluators working; categories remain available too."""
    pp = inner['private_position']; groups = pp['withheld_groups']
    def joined(fields):
        return '\n'.join(label+': '+groups[key] for label, key in fields
                         if groups[key].strip() and groups[key].strip() not in ('없음', '해당 없음')) or '없음'
    pp['withheld_content'] = joined([('개인사', 'personal_content'), ('상담사 반응', 'counselor_reaction')])
    pp['withholding_reason'] = joined([('개인사', 'personal_reason'), ('상담사 반응', 'counselor_reason')])
    return inner


def expression_focus(inner):
    pp = inner['private_position']
    return {'meaning_to_convey': pp['intended_message'], 'expression_strength': pp['stance_expression'],
            'withhold': copy.deepcopy(pp['withheld_groups']),
            'action': inner['response_plan']['action']}


def state_schema(events, turn, after=False):
    ids = [e['origin_turn'] for e in events]
    ev = array({'type':'integer','minimum':1,'maximum':turn},8);ev['minItems']=1
    if not after:
        return obj(updates=bounded_array(obj(origin_turn=ids_schema(ids), current_meaning=SHORT,
                    remaining_concern=SHORT, evidence_turns=ev, change_reason=SHORT), ids))
    update = obj(origin_turn=ids_schema(ids), disclosure=enum('withheld','partial','voiced','uncertain'),
                 disclosed_content=SHORT, evidence_turns=ev, change_reason=SHORT)
    new = obj(origin_turn={'type':'integer','enum':[turn]}, focus_kind=KINDS, event_focus=SHORT,
              current_meaning=SHORT, remaining_concern=SHORT,
              disclosure=enum('withheld','partial','voiced','uncertain'), disclosed_content=SHORT,
              evidence_turns=ev, change_reason=SHORT)
    return obj(updates=bounded_array(update, ids), new_events=array(new, 1))


def state_view(events):
    """Immutable focal record + current state, without duplicate historical prose."""
    keys = ('origin_turn','focus_kind','event_focus','original_reaction','original_position',
            'current_meaning','remaining_concern','disclosure','disclosed_content','evidence_turns')
    rows = [{k:copy.deepcopy(e[k]) for k in keys if k in e} for e in events]
    for row in rows:
        position = row.get('original_position', {})
        if 'withheld_groups' in position:
            position.pop('withheld_content', None)
            position.pop('withholding_reason', None)
    return rows


def check_state(value, events, turn, after=False):
    ids = {e['origin_turn'] for e in events}
    found = [u['origin_turn'] for u in value['updates']]
    if len(found) != len(set(found)) or not set(found) <= ids:
        raise ValueError('상태 갱신은 기존 사건만 한 번씩 지정하세요: '+str(sorted(ids)))
    if after:
        for new in value['new_events']:
            if new['origin_turn'] != turn or turn in ids or turn not in new['evidence_turns']:
                raise ValueError('새 사건은 현재 턴과 현재 턴 근거로만 추가하세요.')


def merge_events(old, value, records, turn, after=False):
    from .cm_runtime import merge_state
    updates = copy.deepcopy(value['updates'])
    if after:
        for u in updates: u['disclosure_reason'] = u.pop('change_reason')
        updates += copy.deepcopy(value['new_events'])
    return merge_state(old, updates, records, turn)
