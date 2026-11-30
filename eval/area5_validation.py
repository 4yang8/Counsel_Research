"""Review the wire response without modifying it. Exclude invalid observations locally."""
from copy import deepcopy

import jsonschema
from area5_schema import LEGACY_SCHEMAS as SCHEMAS, EXPERIENCE, OPPORTUNITY, RATING, QUALITY


def container(schema):
    """Require the exact envelope, then validate observation contents separately."""
    shallow = deepcopy(schema)
    for key, prop in shallow['properties'].items():
        if key == 'quality':
            prop['properties'] = dict.fromkeys(QUALITY, {})
        elif key in ('experiences', 'opportunities', 'scenes', 'signals', 'problems'):
            prop['items'] = {}
    return shallow


Validator = jsonschema.Draft202012Validator
ENVELOPES = {kind: Validator(container(schema)) for kind, schema in SCHEMAS.items()}
HEADER_SCHEMA = container(EXPERIENCE)
TRAJECTORY_FIELDS = {key: Validator(HEADER_SCHEMA['properties'][key])
                     for key in ('disclosure_trajectory', 'trajectory_evidence')}
for key in TRAJECTORY_FIELDS:
    HEADER_SCHEMA['properties'][key] = {}
EXPERIENCE_HEADER = Validator(HEADER_SCHEMA)
OP = Validator(OPPORTUNITY)
PUBLIC = {key: Validator(prop['items']) for key, prop in SCHEMAS['area5_public']['properties'].items()
          if key in ('scenes', 'signals', 'problems')}
RATING_CHECK = Validator(RATING)


def legacy_review(result, packet, kind):
    ENVELOPES[kind].validate(result)
    if result['packet_id'] != packet['packet_id']:
        raise ValueError('packet_id mismatch')
    turns = {t['turn']: t for t in packet['turns']}
    clean = dict(result)
    dropped = []
    seen = set()

    def check_unique(key):
        if key in seen:
            raise ValueError('같은 경험·장면·사건을 중복 기록했습니다.')
        seen.add(key)

    def exclude(path, exc):
        reason = exc.message if isinstance(exc, jsonschema.ValidationError) else str(exc)
        dropped.append(dict(path=path, reason=reason))

    def evidence(rows, first=1, last=None, required=()):
        observed = set()
        for e in rows:
            n, channel = e['turn'], e['channel']
            if channel not in turns.get(n, {}) or n < first or (last is not None and n > last):
                raise ValueError('근거가 관찰 가능한 턴·채널·시간 범위를 벗어났습니다.')
            observed.add((n, channel))
        if not set(required) <= observed:
            raise ValueError(f'필수 턴·채널 근거를 포함하세요: {required}')
        return observed

    def experience(exp):
        EXPERIENCE_HEADER.validate(exp)
        n = exp['origin_turn']
        evidence(exp['origin_evidence'], n, n, [(n, 'inner')])
        check_unique(exp['id'])

    def disclosure(exp):
        n = exp['origin_turn']
        for key, validator in TRAJECTORY_FIELDS.items():
            validator.validate(exp[key])
        trajectory = evidence(exp['trajectory_evidence'], n)
        if exp['disclosure_trajectory'] == 'early_open' and not any(
                t <= 5 and ch == 'client' for t, ch in trajectory):
            raise ValueError('초기 공개에는 첫 5턴의 내담자 공개 발화가 필요합니다.')
        if exp['disclosure_trajectory'] == 'grounded_delayed' and (
                exp['source_visibility'] not in ('private', 'partial') or
                not any(t > n and t >= 6 and ch == 'client' for t, ch in trajectory)):
            raise ValueError('지연 개방에는 미공개 내용과 6턴 이후 후속 내담자 공개 근거가 필요합니다.')

    def opportunity(exp, o):
        OP.validate(o)
        t, n = o['turn'], exp['origin_turn']
        if t <= n or 'client' not in turns.get(t, {}):
            raise ValueError('후속 기회는 경험 기원 이후의 내담자 턴이어야 합니다.')
        ev = evidence(o['evidence'], n, t)
        if not any(k == t for k, _ in ev):
            raise ValueError('후속 기회 턴의 근거가 필요합니다.')
        forms = set(o['expression'])
        if len(forms) != len(o['expression']) or (len(forms) > 1 and forms & {'undetermined','inner_only'}):
            raise ValueError('내면만 또는 판단 불가는 단독으로 표시하세요.')
        if o['link'] == 'supported' and ((t,'client') not in ev or forms <= {'inner_only','undetermined'}):
            raise ValueError('공개 연결에는 해당 내담자 발화 근거가 필요합니다.')
        if o['expectation_test'] == 'linked' and (
                not (exp['initial_expectation'] or '').strip()
                or not any(ch == 'counselor' and k > n for k, ch in ev)
                or not ev.intersection({(t,'inner'), (t,'client')})):
            raise ValueError('linked에는 최초 예상, 기원 이후 상담사 반응과 후속 턴 내담자 판단이 필요합니다.')
        check_unique((exp['id'], t))

    def public_item(key, item):
        PUBLIC[key].validate(item)
        if key == 'scenes':
            start, end = item['start_turn'], item['end_turn']
            if start not in turns or end not in turns or start > end:
                raise ValueError('협의 장면의 관찰 구간을 확인하세요.')
            ev = evidence(item['evidence'], start, end)
            if item['strict_late'] == 'confirmed' and (item['stage_reached'] != 'late' or
                    {ch for _, ch in ev} != {'client','counselor'}):
                raise ValueError('후반 확정에는 late와 두 화자의 근거가 필요합니다.')
            check_unique((key, item['kind'], start, end))
        elif key == 'signals':
            t = item['turn']
            following = t + 1 if 'counselor' in turns.get(t+1, {}) else None
            if item['response_turn'] != following or (item['response'] == 'not_observable') != (following is None):
                raise ValueError('바로 다음 상담사 발화 또는 관찰 종료를 지정하세요.')
            refs = [(t,'client')] + ([(following,'counselor')] if following else [])
            evidence(item['evidence'], t, following or t, refs)
            check_unique((key, t))
        else:
            start, end = item['antecedent_turn'], item['turn']
            if start >= end:
                raise ValueError('선행 내담자 발화는 문제 상담사 발화보다 앞서야 합니다.')
            evidence(item['evidence'], last=end, required=[(start,'client'),(end,'counselor')])
            check_unique((key, item['category'], end))

    errors = (ValueError, jsonschema.ValidationError)
    if kind == 'area5_private':
        clean['experiences'] = []
        for i, exp in enumerate(result['experiences']):
            path = f'experiences[{i}]'
            try:
                experience(exp)
            except errors as exc:
                exclude(path, exc)
                continue
            kept = dict(exp)
            try:
                disclosure(exp)
            except errors as exc:
                exclude(f'{path}.disclosure_trajectory', exc)
                kept.update(disclosure_trajectory='undetermined', trajectory_evidence=[])
            ops = []
            for j, item in enumerate(exp['opportunities']):
                try:
                    opportunity(exp, item)
                    ops.append(item)
                except errors as exc:
                    exclude(f'{path}.opportunities[{j}]', exc)
            clean['experiences'].append(dict(kept, opportunities=ops))
        retained = len(clean['experiences'])
    else:
        for key in PUBLIC:
            clean[key] = []
            for i, item in enumerate(result[key]):
                try:
                    public_item(key, item)
                    clean[key].append(item)
                except errors as exc:
                    exclude(f'{key}[{i}]', exc)
        clean['quality'] = {}
        for key, rating in result['quality'].items():
            try:
                RATING_CHECK.validate(rating)
                evidence(rating['evidence'])
                clean['quality'][key] = rating
            except errors as exc:
                exclude(f'quality.{key}', exc)
        retained = len(clean['quality']) + sum(len(clean[k]) for k in PUBLIC)
    quality = 'complete' if not dropped else ('partial' if retained else 'unusable')
    return clean, dict(quality=quality, dropped_items=dropped)


def review(result, packet, kind):
    if kind == 'area5_public_anchors' or kind == 'area5_public' and 'fixed_anchors' in packet:
        from area5_stages import review as staged_review
        return staged_review(result, packet, kind)
    return legacy_review(result, packet, kind)


def validate(result, packet, kind):
    """Return usable observations and reject an entirely unusable response."""
    clean, audit = review(result, packet, kind)
    if audit['quality'] == 'unusable':
        raise ValueError('유효한 평가 항목 없음')
    return result if audit['quality'] == 'complete' else clean
