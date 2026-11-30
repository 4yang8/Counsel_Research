"""Validate public selection independently from scoring; reconstruct the historical event layout."""
from collections import Counter
import re

from jsonschema import Draft202012Validator as Validator, ValidationError

from area5_schema import ANCHORS, GRADES, GROUPS, PREFIX, QUALITY, SCHEMAS


def finish(clean, dropped, retained):
    quality = 'complete' if not dropped else 'partial' if retained else 'unusable'
    return clean, dict(quality=quality, dropped_items=dropped)


def ids(items):
    return Counter(row['id'] for row in items if isinstance(row, dict) and isinstance(row.get('id'), str))


def check_anchor(group, item, turns):
    if not re.fullmatch(PREFIX[group] + r'[1-9]\d*', item['id']):
        raise ValueError('잘못된 앵커 ID')
    if group == 'scenes':
        start, end = item['start_turn'], item['end_turn']
        identity = item['kind'], start, end
        required = set()
    elif group == 'signals':
        start = item['turn']
        following = start+1 if 'counselor' in turns.get(start+1, {}) else None
        if item['response_turn'] != following:
            raise ValueError('다음 상담사 턴 오류')
        end, identity, required = following or start, start, {(start,'client')}
    else:
        start, end = item['antecedent_turn'], item['turn']
        if start >= end:
            raise ValueError('선행 발화 이후의 사건이어야 합니다.')
        identity, required = (item['category'],end), {(start,'client'),(end,'counselor')}
    if start not in turns or end not in turns or start > end:
        raise ValueError('관찰 구간 오류')
    refs = set()
    for e in item['evidence']:
        t, ch = e['turn'], e['channel']
        if ch not in turns.get(t,{}) or not start <= t <= end:
            raise ValueError('관찰 구간·채널 밖의 근거')
        refs.add((t,ch))
    if not required <= refs:
        raise ValueError('필수 발화의 근거 누락')
    return identity


def review(result, packet, kind):
    schema = SCHEMAS[kind]
    if not isinstance(result,dict) or set(result) != set(schema['properties']) or result['packet_id'] != packet['packet_id']:
        raise ValueError('잘못된 평가 응답 또는 packet_id')
    dropped = []
    turns = {t['turn']:t for t in packet['turns']}
    clean = dict(packet_id=result['packet_id'])
    extracting = kind == 'area5_public_anchors'
    retained = 0
    for group, anchor_key in GROUPS.items():
        key = anchor_key if extracting else group
        rows = result[key]
        if not isinstance(rows,list):
            raise ValueError(f'{key} 배열 필요')
        clean[key] = []
        counts = ids(rows)
        seen = set()
        fixed = {} if extracting else {a['id']:a for a in packet['fixed_anchors'][anchor_key]}
        for i, row in enumerate(rows):
            try:
                Validator((ANCHORS if extracting else GRADES)[group]).validate(row)
                if counts[row['id']] != 1:
                    raise ValueError('중복 ID')
                if extracting:
                    identity = check_anchor(group,row,turns)
                    if identity in seen:
                        raise ValueError('같은 관찰 대상 중복')
                    seen.add(identity)
                    clean[key].append(row)
                else:
                    if row['id'] not in fixed:
                        raise ValueError('고정 목록에 없는 ID')
                    merged = {**fixed[row['id']], **row}
                    rejected = merged.get('judgment') == 'not_a_problem'
                    event = {k:v for k,v in merged.items() if k not in ('id','topic','quote')}
                    _check_scored_event(group,event,turns)
                    if not rejected:
                        clean[key].append(dict(event,id=row['id']))
                retained += 1
            except (ValidationError,ValueError) as exc:
                dropped.append(dict(path=f'{key}[{i}]',reason=getattr(exc,'message',str(exc))))
        for missing in sorted(fixed.keys()-counts.keys()):
            dropped.append(dict(path=f'{key}[{missing}]',reason='고정 앵커 채점 누락'))
    if not extracting:
        Validator(schema['properties']['limitations']).validate(result['limitations'])
        clean.update(quality={},limitations=result['limitations'])
        if not isinstance(result['quality'], dict):
            raise ValueError('quality 객체 필요')
        for extra in result['quality'].keys()-set(QUALITY):
            dropped.append(dict(path='quality.'+extra,reason='알 수 없는 종합 평가 차원'))
        for key in QUALITY:
            try:
                rating = result['quality'].get(key)
                Validator(schema['properties']['quality']['properties'][key]).validate(rating)
                if any(e['channel'] not in turns.get(e['turn'],{}) for e in rating['evidence']):
                    raise ValueError('종합 점수 근거 턴·채널 오류')
                clean['quality'][key] = rating
                retained += 1
            except (ValidationError,ValueError) as exc:
                dropped.append(dict(path='quality.'+key,reason=getattr(exc,'message',str(exc))))
    return finish(clean,dropped,retained)


def _check_scored_event(group,event,turns):
    refs = {(e['turn'],e['channel']) for e in event['evidence']}
    if any(ch not in turns.get(t,{}) for t,ch in refs):
        raise ValueError('채점 근거 턴·채널 오류')
    if group == 'scenes':
        if any(not event['start_turn'] <= t <= event['end_turn'] for t,_ in refs):
            raise ValueError('장면 밖 근거')
        if event['strict_late']=='confirmed' and (event['stage_reached']!='late' or len({ch for _,ch in refs})!=2):
            raise ValueError('후반 확정 근거 부족')
    elif group == 'signals':
        t, following = event['turn'], event['response_turn']
        required = {(t,'client')} | ({(following,'counselor')} if following else set())
        if not required <= refs or any(not t<=n<=(following or t) for n,_ in refs) or (event['response']=='not_observable') != (following is None):
            raise ValueError('신호와 직후 반응의 근거 필요')
    else:
        if not {(event['antecedent_turn'],'client'),(event['turn'],'counselor')} <= refs or any(n>event['turn'] for n,_ in refs):
            raise ValueError('선행 발화와 상담사 행동의 근거 필요')
