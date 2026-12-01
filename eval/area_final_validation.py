"""Strict per-item validation with local exclusion for area_final (single & pairwise)."""
from collections import Counter
from copy import deepcopy
import re

from jsonschema import Draft202012Validator as Validator, ValidationError

from area_final_schema import (
    ANCHORS,
    CBS_COUNTS,
    EXPERIENCE,
    EXP_DEPTH,
    GRADES,
    GROUPS,
    HSS_COUNTS,
    OPPORTUNITY,
    PAIR_DIMS,
    PREFIX,
    PUBLIC_KIND_CONFIG,
    SCHEMAS,
)


def _finish(clean, dropped, retained):
    quality = 'complete' if not dropped else 'partial' if retained else 'unusable'
    return clean, dict(quality=quality, dropped_items=dropped)


def _ids(items):
    return Counter(row['id'] for row in items if isinstance(row, dict) and isinstance(row.get('id'), str))


def _container_private():
    shallow = deepcopy(SCHEMAS['area_final_private'])
    shallow['properties']['experiences']['items'] = {}
    return Validator(shallow)


PRIVATE_ENVELOPE = _container_private()
_exp_header = deepcopy(EXPERIENCE)
_exp_header['properties']['opportunities']['items'] = {}
_TRAJ_VALIDATORS = {k: Validator(_exp_header['properties'][k]) for k in ('disclosure_trajectory', 'trajectory_evidence')}
for _k in _TRAJ_VALIDATORS:
    _exp_header['properties'][_k] = {}
EXPERIENCE_HEADER = Validator(_exp_header)
OP_VALIDATOR = Validator(OPPORTUNITY)
CBS_VALIDATOR = Validator(CBS_COUNTS)
HSS_VALIDATOR = Validator(HSS_COUNTS)
EXP_VALIDATOR = Validator(EXP_DEPTH)


def _review_private(result, packet):
    PRIVATE_ENVELOPE.validate(result)
    if result['packet_id'] != packet['packet_id']:
        raise ValueError('packet_id mismatch')
    turns = {t['turn']: t for t in packet['turns']}
    clean = dict(result, experiences=[])
    dropped = []
    seen = set()

    def check_unique(key):
        if key in seen:
            raise ValueError('같은 경험·기회를 중복 기록했습니다.')
        seen.add(key)

    def exclude(path, exc):
        dropped.append(dict(path=path, reason=getattr(exc, 'message', str(exc))))

    def check_evidence(rows, first=1, last=None, required=()):
        observed = set()
        for e in rows:
            n, ch = e['turn'], e['channel']
            if ch not in turns.get(n, {}) or n < first or (last is not None and n > last):
                raise ValueError('근거가 관찰 가능한 턴·채널·시간 범위를 벗어났습니다.')
            observed.add((n, ch))
        if not set(required) <= observed:
            raise ValueError(f'필수 턴·채널 근거 누락: {required}')
        return observed

    for i, exp in enumerate(result['experiences']):
        path = f'experiences[{i}]'
        try:
            EXPERIENCE_HEADER.validate(exp)
            n = exp['origin_turn']
            check_evidence(exp['origin_evidence'], n, n, [(n, 'inner')])
            check_unique(exp['id'])
        except (ValueError, ValidationError) as exc:
            exclude(path, exc)
            continue

        kept = dict(exp)
        try:
            for k, v in _TRAJ_VALIDATORS.items():
                v.validate(exp[k])
            traj = check_evidence(exp['trajectory_evidence'], n)
            if exp['disclosure_trajectory'] == 'early_open' and not any(t <= 5 and ch == 'client' for t, ch in traj):
                raise ValueError('초기 공개에는 1~5턴 내담자 공개 발화 근거가 필요합니다.')
            if exp['disclosure_trajectory'] == 'grounded_delayed' and (
                exp['source_visibility'] not in ('private', 'partial')
                or not any(t > n and t >= 6 and ch == 'client' for t, ch in traj)
            ):
                raise ValueError('지연 개방에는 미공개 경험과 6턴 이후 후속 내담자 공개 근거가 필요합니다.')
        except (ValueError, ValidationError) as exc:
            exclude(f'{path}.disclosure_trajectory', exc)
            kept.update(disclosure_trajectory='undetermined', trajectory_evidence=[])

        ops = []
        for j, o in enumerate(exp['opportunities']):
            try:
                OP_VALIDATOR.validate(o)
                t = o['turn']
                if t <= n or 'client' not in turns.get(t, {}):
                    raise ValueError('후속 기회는 기원 이후의 내담자 턴이어야 합니다.')
                ev = check_evidence(o['evidence'], n, t)
                if not any(k == t for k, _ in ev):
                    raise ValueError('후속 기회 턴의 근거가 필요합니다.')
                forms = set(o['expression'])
                if len(forms) != len(o['expression']) or (len(forms) > 1 and forms & {'undetermined', 'inner_only'}):
                    raise ValueError('inner_only 또는 undetermined는 단독으로 표시하세요.')
                if o['link'] == 'supported' and ((t, 'client') not in ev or forms <= {'inner_only', 'undetermined'}):
                    raise ValueError('공개 연결(supported)에는 해당 내담자 발화 근거가 필요합니다.')
                if o['expectation_test'] == 'linked' and (
                    not (exp['initial_expectation'] or '').strip()
                    or not any(ch == 'counselor' and k > n for k, ch in ev)
                    or not ev.intersection({(t, 'inner'), (t, 'client')})
                ):
                    raise ValueError('linked에는 최초 예상, 기원 이후 상담사 반응, 후속 내담자 판단 근거가 필요합니다.')
                check_unique((exp['id'], t))
                ops.append(o)
            except (ValueError, ValidationError) as exc:
                exclude(f'{path}.opportunities[{j}]', exc)
        clean['experiences'].append(dict(kept, opportunities=ops))

    return _finish(clean, dropped, len(clean['experiences']))


def _check_anchor(group, item, turns):
    if not re.fullmatch(PREFIX[group] + r'[1-9]\d*', item['id']):
        raise ValueError('잘못된 앵커 ID')
    if group == 'scenes':
        start, end = item['start_turn'], item['end_turn']
        identity = (item['kind'], start, end)
        required = set()
    elif group == 'signals':
        start = item['turn']
        following = start + 1 if 'counselor' in turns.get(start + 1, {}) else None
        if item['response_turn'] != following:
            raise ValueError('다음 상담사 턴 오류')
        end, identity, required = following or start, start, {(start, 'client')}
    elif group == 'ruptures':
        start, end = item['start_turn'], item['end_turn']
        identity = (item['kind'], start, end)
        required = set()
    else:
        start, end = item['antecedent_turn'], item['turn']
        if start >= end:
            raise ValueError('선행 내담자 발화 이후의 상담사 발화여야 합니다.')
        identity, required = (item['category'], end), {(start, 'client'), (end, 'counselor')}
    if start not in turns or end not in turns or start > end:
        raise ValueError('관찰 구간 오류')
    refs = set()
    for e in item['evidence']:
        t, ch = e['turn'], e['channel']
        if ch not in turns.get(t, {}) or not start <= t <= end:
            raise ValueError('관찰 구간·채널 밖의 근거')
        refs.add((t, ch))
    if not required <= refs:
        raise ValueError('필수 발화의 근거 누락')
    return identity


def _check_graded_event(group, event, turns):
    refs = {(e['turn'], e['channel']) for e in event['evidence']}
    if any(ch not in turns.get(t, {}) for t, ch in refs):
        raise ValueError('채점 근거 턴·채널 오류')
    if group == 'scenes':
        if any(not event['start_turn'] <= t <= event['end_turn'] for t, _ in refs):
            raise ValueError('장면 밖 근거')
        if event['strict_late'] == 'confirmed' and (event['stage_reached'] != 'late' or len({ch for _, ch in refs}) != 2):
            raise ValueError('후반 확정에는 late와 두 화자의 근거가 필요합니다.')
    elif group == 'signals':
        following = event['response_turn']
        if (event['response'] == 'not_observable') != (following is None):
            raise ValueError('관찰 종료 여부 불일치')
        required = {(event['turn'], 'client')} | ({(following, 'counselor')} if following else set())
        if not required <= refs or any(not event['turn'] <= t <= (following or event['turn']) for t, _ in refs):
            raise ValueError('신호 또는 다음 상담사 근거 오류')
    elif group == 'ruptures':
        if any(not event['start_turn'] <= t <= event['end_turn'] for t, _ in refs):
            raise ValueError('균열 구간 밖 근거')
    else:
        # Require both antecedent client turn and counselor issue turn; allow immediate turn+1 reaction as supporting evidence.
        if (
            not {(event['antecedent_turn'], 'client'), (event['turn'], 'counselor')} <= refs
            or any(t > event['turn'] + 1 for t, _ in refs)
        ):
            raise ValueError('문제 사건 근거 턴 오류')


OBS_VALIDATORS = {
    'client_cbs_counts': CBS_VALIDATOR,
    'counselor_hss_counts': HSS_VALIDATOR,
    'exp_depth': EXP_VALIDATOR,
}


def _review_public_staged(result, packet, kind):
    schema = SCHEMAS[kind]
    if not isinstance(result, dict) or set(result) != set(schema['properties']) or result['packet_id'] != packet['packet_id']:
        raise ValueError('잘못된 평가 응답 또는 packet_id')
    dropped = []
    turns = {t['turn']: t for t in packet['turns']}
    clean = dict(packet_id=result['packet_id'])
    extracting = kind == 'area_final_public_anchors'
    retained = 0

    if extracting:
        active_groups = GROUPS
        obs_keys = ()
        quality_keys = ()
    else:
        active_groups, obs_keys, quality_keys = PUBLIC_KIND_CONFIG[kind]

    for group, anchor_key in active_groups.items():
        key = anchor_key if extracting else group
        rows = result[key]
        if not isinstance(rows, list):
            raise ValueError(f'{key} 배열 필요')
        clean[key] = []
        counts = _ids(rows)
        seen = set()
        fixed = {} if extracting else {a['id']: a for a in packet['fixed_anchors'][anchor_key]}
        for i, row in enumerate(rows):
            try:
                Validator((ANCHORS if extracting else GRADES)[group]).validate(row)
                if counts[row['id']] != 1:
                    raise ValueError('중복 ID')
                if extracting:
                    identity = _check_anchor(group, row, turns)
                    if identity in seen:
                        raise ValueError('같은 관찰 대상 중복')
                    seen.add(identity)
                    clean[key].append(row)
                else:
                    if row['id'] not in fixed:
                        raise ValueError('고정 목록에 없는 ID')
                    merged = {**fixed[row['id']], **row}
                    rejected = merged.get('judgment') == 'not_an_issue' or merged.get('outcome') == 'not_a_rupture'
                    event = {k: v for k, v in merged.items() if k not in ('id', 'topic', 'quote', 'summary')}
                    _check_graded_event(group, event, turns)
                    if not rejected:
                        clean[key].append(dict(event, id=row['id']))
                retained += 1
            except (ValidationError, ValueError) as exc:
                dropped.append(dict(path=f'{key}[{i}]', reason=getattr(exc, 'message', str(exc))))
        for missing in sorted(fixed.keys() - counts.keys()):
            dropped.append(dict(path=f'{key}[{missing}]', reason='고정 앵커 채점 누락'))

    if not extracting:
        Validator(schema['properties']['limitations']).validate(result['limitations'])
        clean['limitations'] = result['limitations']

        for obs_key in obs_keys:
            validator = OBS_VALIDATORS[obs_key]
            try:
                val = result[obs_key]
                validator.validate(val)
                if obs_key == 'exp_depth' and any(e['channel'] not in turns.get(e['turn'], {}) for e in val['evidence']):
                    raise ValueError('EXP 깊이 근거 턴·채널 오류')
                clean[obs_key] = val
                retained += 1
            except (ValidationError, ValueError) as exc:
                dropped.append(dict(path=obs_key, reason=getattr(exc, 'message', str(exc))))
                clean[obs_key] = None

        clean['quality'] = {}
        if not isinstance(result['quality'], dict):
            raise ValueError('quality 객체 필요')
        for extra in result['quality'].keys() - set(quality_keys):
            dropped.append(dict(path='quality.' + extra, reason='알 수 없는 종합 평가 차원'))
        for key in quality_keys:
            try:
                rating = result['quality'].get(key)
                Validator(schema['properties']['quality']['properties'][key]).validate(rating)
                if any(e['channel'] not in turns.get(e['turn'], {}) for e in rating['evidence']):
                    raise ValueError('종합 점수 근거 턴·채널 오류')
                clean['quality'][key] = rating
                retained += 1
            except (ValidationError, ValueError) as exc:
                dropped.append(dict(path='quality.' + key, reason=getattr(exc, 'message', str(exc))))

    return _finish(clean, dropped, retained)


def _review_pair(result, packet, kind):
    if not isinstance(result, dict) or set(result) != {'packet_id', 'ratings'} or result['packet_id'] != packet['packet_id']:
        raise ValueError('잘못된 비교 응답 또는 packet_id')
    ratings = result['ratings']
    if not isinstance(ratings, dict):
        raise ValueError('ratings 객체 필요')
    sides = {s: {t['turn']: t for t in packet['dialogue_' + s]['turns']} for s in ('a', 'b')}
    kept = {}
    dims = PAIR_DIMS[kind]
    dropped = [dict(path='ratings.' + k, reason='알 수 없는 차원') for k in ratings.keys() - dims.keys()]
    for dim in dims:
        try:
            v = ratings.get(dim)
            Validator(SCHEMAS[kind]['properties']['ratings']['properties'][dim]).validate(v)
            if (v['winner'] == 'tie') != (v['margin'] == 'none'):
                raise ValueError('무승부와 차이 크기를 확인하세요.')
            for s, turns in sides.items():
                for e in v['evidence_' + s]:
                    if not turns.get(e['turn'], {}).get(e['channel']):
                        raise ValueError(f'{s.upper()} 대화에 없는 턴·채널')
            kept[dim] = v
        except (ValueError, ValidationError) as exc:
            dropped.append(dict(path='ratings.' + dim, reason=getattr(exc, 'message', str(exc))))
    return _finish(dict(packet_id=result['packet_id'], ratings=kept), dropped, len(kept))


def review(result, packet, kind):
    if kind == 'area_final_private':
        return _review_private(result, packet)
    if kind == 'area_final_public_anchors' or kind in PUBLIC_KIND_CONFIG:
        return _review_public_staged(result, packet, kind)
    if kind in PAIR_DIMS:
        return _review_pair(result, packet, kind)
    raise ValueError(f'Unknown area_final kind: {kind}')
