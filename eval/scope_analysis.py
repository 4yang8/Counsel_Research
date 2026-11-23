"""One blinded, public transcript per independent scene census."""
import uuid
import jsonschema
from real_schema import obj, arr, enum, TEXT, TURN

RUBRIC_VERSION = 'public_counseling_scopes_v1'
TYPES = {'task_scope':'과제·실행 범위', 'readiness':'양가감정·준비도',
         'interpretation':'해석 보완·정정', 'priority':'목표 우선순위', 'boundary':'공개 경계'}
STAGES = {'early':'초반', 'middle':'중반', 'late':'후반'}
INITIATORS = {'counselor':'상담사', 'client':'내담자', 'unclear':'판단 불가'}
ENDINGS = {'applied':'다음 행동·이해에 반영', 'deferred':'명시적 보류·거절', 'shifted':'다른 사안으로 이동',
           'ongoing':'관찰 종료 시 진행 중', 'unclear':'판단 불가'}
REF = obj(turn=TURN, channel=enum('counselor','client'), quote=TEXT)
OPTIONAL_REF = {'anyOf':[REF, {'type':'null'}]}
TRACK = obj(kind=enum(*TYPES), opening=REF, initiator=enum(*INITIATORS),
            early=OPTIONAL_REF, middle=OPTIONAL_REF, late=OPTIONAL_REF,
            returns=arr(obj(exit=REF, resume=REF)), ending=enum(*ENDINGS), last_evidence=REF, reason=TEXT)
SCHEMA = obj(packet_id=TEXT, scenes=arr(obj(issue=TEXT, tracks=arr(TRACK))), limitations=arr(TEXT))


STRICT_VERSION = 'public_counseling_scopes_strict_v1'
STRICT_OUTCOMES = {'confirmed':'연결 확인','unconfirmed':'근거 미확인',
                   'not_observable':'후속 관찰 불가','uncertain':'판단 불확실'}
strict_track = obj(**TRACK['properties'], strict_late={'anyOf':[
    obj(status=enum(*STRICT_OUTCOMES), first=OPTIONAL_REF, second=OPTIONAL_REF, reason=TEXT),
    {'type':'null'}]})
STRICT_SCHEMA = obj(packet_id=TEXT, scenes=arr(obj(issue=TEXT, tracks=arr(strict_track))), limitations=arr(TEXT))


def make_tasks(docs, repeats, kind='scope'):
    return [dict(id=uuid.uuid4().hex[:20], document=d['id'], kind=kind, repeat=r)
            for d in docs for r in range(repeats)]


def input_packet(doc, task):
    public = [{k:t[k] for k in ('turn','counselor','client') if k in t} for t in doc['turns']]
    if doc.get('trailing_counselor'):
        t = doc['trailing_counselor']
        public.append({'turn':t['turn'], 'counselor':t['counselor']})
    return dict(packet_id=task['id'], turns=public)


def position(ref):
    return ref['turn'], int(ref['channel']=='client')


def validate(result, packet, kind='scope'):
    strict = kind == 'scope_strict'
    jsonschema.validate(result, STRICT_SCHEMA if strict else SCHEMA)
    sources = {(row['turn'], ch) for row in packet['turns'] for ch in ('client','counselor') if ch in row}

    def check(ref):
        if (ref['turn'], ref['channel']) not in sources:
            raise ValueError(f"공개 발화에 없는 근거: {ref['turn']}턴 {ref['channel']}")
        return position(ref)

    for scene in result['scenes']:
        kinds = [t['kind'] for t in scene['tracks']]
        if not kinds or len(set(kinds)) != len(kinds):
            raise ValueError('각 장면에 실제로 등장한 유형을 한 번씩 기록하세요.')
        for t in scene['tracks']:
            refs = [t['opening'], *(t[k] for k in STAGES if t[k]), t['last_evidence']]
            seq = [check(r) for r in refs]
            if seq != sorted(seq):
                raise ValueError('발생·초반·중반·후반·마지막 근거의 순서를 확인하세요.')
            if strict:
                detail = t['strict_late']
                if bool(detail) != bool(t['late']):
                    raise ValueError('기존 후반이 있을 때만 strict_late를 판정하세요.')
                if detail:
                    first, second = detail['first'], detail['second']
                    for ref in (first, second):
                        if ref and not seq[0] <= check(ref) <= seq[-1]:
                            raise ValueError('엄격 판정 근거는 해당 장면의 관찰 범위 안이어야 합니다.')
                    if detail['status'] == 'confirmed' and (
                        not first or not second or first['channel'] == second['channel']
                        or position(first) >= position(second) or position(second) < position(t['late'])
                        or (t['kind'] in ('task_scope','interpretation') and second['channel'] != 'client')
                    ):
                        raise ValueError('후반 연결에는 순서에 맞는 서로 다른 두 화자의 공개 근거가 필요합니다.')
            start = seq[0]
            for ret in t['returns']:
                left, back = check(ret['exit']), check(ret['resume'])
                if not start <= left < back <= seq[-1]:
                    raise ValueError('복귀는 같은 장면의 관찰 구간 안에서 이탈 뒤에 기록하세요.')
                start = back
    return result
