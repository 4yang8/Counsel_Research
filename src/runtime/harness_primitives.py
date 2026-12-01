"""Public transcript projection and bounded per-turn note patches for harness experiments."""
import re

from runtime import neon_harness as nh
from runtime.experiment_schema import array, enum, obj, validate

SUMMARY = obj(session_compaction={'type': 'string', 'minLength': 1, 'maxLength': 450})
COMPACT_PROMPT = '공개 발화에 나온 생활 사건, 합의하거나 보류한 범위, 대화 흐름을 450자 안에서 요약하세요. 말하지 않은 마음을 추측하지 마세요.'
PRIVATE_KINDS = ('boundary', 'tension', 'trust', 'event_memory')
PUBLIC_KINDS = ('client_boundary', 'life_pattern', 'agreed_work', 'open_thread')


def public_thread(public, turn, previous, summarize=None, *, gapless_window=False):
    """A missing callback projects the last committed cache for request preview."""
    nh.public_only(public)
    for row in public:
        if (set(row) != {'turn', 'role', 'content'} or row['role'] not in ('counselor', 'client')
                or type(row['turn']) is not int or not isinstance(row['content'], str)):
            raise ValueError('압축에는 번호가 붙은 공개 발화만 사용할 수 있습니다.')
    through = previous.get('compacted_through_turn', 0)
    summary = previous.get('session_compaction', '')
    validate(summary, {'type': 'string', 'maxLength': 450})
    cutoff = turn - 10
    due = turn >= 15 and (not summary or cutoff >= through + 6)
    triggered = due and summarize is not None
    if triggered:
        inputs = {'public_dialogue': [r for r in public if r['turn'] <= cutoff]}
        nh.public_only(inputs)
        result = summarize(inputs)
        nh.public_only(result)
        validate(result, SUMMARY)
        summary, through = result['session_compaction'], cutoff
    cache = dict(session_compaction=summary, compacted_through_turn=through)
    window_start = through if gapless_window else cutoff
    window = public if turn <= 14 else [r for r in public if r['turn'] > window_start]
    return dict(session_compaction=summary, **{'[Recent Dialogue Window]': window}), cache, dict(
        compaction_triggered=triggered, compacted_through_turn=through)


def with_public_thread(data, thread):
    # Serialize the public summary and transcript before changing per-turn state.
    return {**thread, **{key: value for key, value in data.items() if key not in thread}}


def note_schema(kinds):
    text = {'type': 'string'}
    return array(obj(op=enum('add', 'update', 'resolve'), id=text, kind=enum('', *kinds),
                     content=text, resolution_note=text), 3)


def normalize_note_field(value, field, kinds, warnings):
    """Isolate malformed patch items before strict validation of the rest of the response."""
    if not isinstance(value, dict):
        return value
    ops = value.get(field, [])
    clean = []
    if not isinstance(ops, list):
        warnings.append('노트 연산 목록 오류')
    else:
        schema = note_schema(kinds)['items']
        for item in ops[:3]:
            try:
                if not isinstance(item, dict):
                    raise ValueError('노트 연산 객체 오류')
                item = {'id':'', 'kind':'', 'resolution_note':'', 'content':'', **item}
                validate(item, schema)
                clean.append(item)
            except ValueError as exc:
                warnings.append(str(exc))
        if len(ops) > 3:
            warnings.append('한 턴의 네 번째 이후 연산 생략')
    return {**value, field:clean}


def apply_note_ops(previous, ops, turn, *, private=False, protect_early_core=False,
                   cap_override=None, resolved_cap_override=None):
    """Stage valid edits independently and retain diagnostics for ignored edits."""
    prefix, kinds, cap = ('N', PRIVATE_KINDS, 8) if private else ('C', PUBLIC_KINDS, 6)
    cap = cap if cap_override is None else cap_override
    resolved_cap = (3 if private else cap) if resolved_cap_override is None else resolved_cap_override
    notes = {n['id']: dict(n) for n in previous}
    applied, warnings = [], []
    next_id = max((int(k[1:]) for k in notes), default=0) + 1
    if not isinstance(ops, list):
        return list(notes.values()), [], ['노트 연산 목록 오류']
    if len(ops) > 3:
        warnings.append('한 턴의 네 번째 이후 연산 생략')
    additions = 0
    for operation in ops[:3]:
        try:
            op, key = operation['op'], operation.get('id', '')
            if op == 'add' and not key:
                key = f'{prefix}{next_id}'
            if not isinstance(key, str) or not re.fullmatch(prefix + r'[1-9][0-9]{0,8}', key):
                raise ValueError('노트 ID 오류')
            if op in ('add', 'update'):
                content = operation.get('content')
                if not isinstance(content, str) or not 1 <= len(content.strip()) <= 140:
                    raise ValueError('노트 본문 길이 오류')
            if op == 'add':
                kind = operation.get('kind')
                if key in notes or kind not in kinds:
                    raise ValueError('중복 ID 또는 노트 종류 오류')
                if protect_early_core and additions >= (2 if turn <= 3 else 1):
                    warnings.append('이번 턴 새 노트 개수 상한으로 add 생략')
                    continue
                additions += 1
                notes[key] = dict(id=key, kind=kind, content=content.strip(), origin_turn=turn,
                                  updated_turn=turn, status='active', resolution_note='')
                next_id = max(next_id, int(key[1:]) + 1)
            elif key not in notes or notes[key]['status'] != 'active':
                raise ValueError('활성 노트 ID가 아님')
            elif op == 'update':
                notes[key].update(content=content.strip(), updated_turn=turn)
            elif op == 'resolve':
                reason = operation.get('resolution_note')
                if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 80:
                    raise ValueError('해소 근거 누락 또는 길이 오류')
                notes[key].update(status='resolved', resolution_note=reason.strip(), updated_turn=turn)
            else:
                raise ValueError('알 수 없는 노트 연산')
            applied.append(dict(op=op, id=key))
        except (KeyError, TypeError, ValueError) as exc:
            warnings.append(str(exc))
    resolved = sorted((n for n in notes.values() if n['status'] == 'resolved'), key=lambda n: n['updated_turn'])
    resolved_count = len(resolved)
    for n in resolved:
        if len(notes) <= cap and resolved_count <= resolved_cap:
            break
        del notes[n['id']]
        resolved_count -= 1
    while len(notes) > cap:
        if protect_early_core:
            # Protect the earliest four active boundaries/tensions, not every early event.
            core = sorted((n for n in notes.values() if n['kind'] in ('boundary','tension')
                           and n['origin_turn'] <= 10), key=lambda n: n['origin_turn'])[:4]
            protected = {n['id'] for n in core}
            key = min(notes, key=lambda k: (k in protected,
                      notes[k]['kind'] not in ('event_memory','trust'), notes[k]['updated_turn']))
        else:
            key = min(notes, key=lambda k: notes[k]['origin_turn'])
        del notes[key]
        warnings.append(f'상한 도달로 오래된 활성 노트 {key} 정리')
    return list(notes.values()), applied, warnings

