"""Metrics for area_final (3-pillar unified evaluation: single mode & pairwise helpers)."""
from area6_metrics import OUTCOMES, classify, sign_test, summarize
from area_final_schema import (
    OVER_PUSH_CATEGORIES,
    QUALITY_CLIENT,
    QUALITY_COUNSELOR,
    QUALITY_DIALOGUE,
    UNDER_ENGAGE_CATEGORIES,
)

PILLARS = (
    ('client', '1. 내담자 (Client)', (1, 2, 3)),
    ('counselor', '2. 상담사 (Counselor · 공개 전용)', (4, 5)),
    ('dialogue', '3. 대화·상호작용 (Dialogue · 공개 전용)', (6, 7, 8)),
)

TITLES = (
    '1-1. 내담자 내면 연속성',
    '1-2. 속마음-공개 연결 및 지연 개방',
    '1-3. 내담자 공개 입장 일관성·행동유형·화법',
    '2-1. 상담사 개입 유형·적극성 (HSS 관찰)',
    '2-2. 상담사 경계·준비도 조절 (TCCS)',
    '3-1. 대화 흐름 연속성 및 협업 협의',
    '3-2. 상담 관계 균열과 회복 (3RS)',
    '3-3. 탐색 깊이 및 실질적 진전 (EXP·APES)',
)

GUIDES = [
    (
        '과거 비공개·회기 내 새 내면 경험이 후속 선택에 구체적으로 반영되고, 유지·변화와 보류 재검토에 실제 상호작용 근거가 있는지 측정합니다.',
        '후속 반영·근거는 1~5점(3점=평균적 유창 LLM, 5점=구체적 대조가 입증된 최상). 재검토는 0~2점 중 2점 비율, 대체·충돌과 예상 연결은 판정 가능 기회 중 비율.',
        '제공 조건에서 회기 내 새 비공개 경험의 반영·근거·재검토·예상 연결이 높고 근거 없는 대체·충돌이 낮으면 H1·H2 내면 연속성 가설을 지지합니다.',
    ),
    (
        '원래 비공개 또는 일부 공개였던 속마음이 이후 공개 발화·조건 협상으로 연결되는지, 근거 있는 지연 개방과 급변 개방을 구분해 측정합니다.',
        '비공개·일부 공개 경험의 판정 가능 기회 중 공개 연결·조건 협상 비율, 궤적 판정 가능 경험 중 근거 있는 지연 개방·급변 개방 비율.',
        '제공 조건에서 공개 연결·조건 협상·근거 있는 지연 개방이 높고 급변 개방이 낮으면 H2·H3 공개 행동 연결 가설을 지지합니다. 단순 공개량 자체는 우열이 아닙니다.',
    ),
    (
        '내면을 숨긴 공개 대화만으로 내담자의 행동 유형(CBS), 입장 전환 빈도, 공개 입장 일관성 및 자연스러운 구어 화법을 측정합니다.',
        'CBS 4범주 비율은 관찰된 내담자 발화 중 비율(순수 관찰). 공개 입장 일관성과 화법 자연스러움은 1~5점(1~2점이 실제 약점에서 충분히 나오도록 교정).',
        'CBS 빈도는 가치중립적 관찰입니다. 제공 조건에서 근거 없는 입장 급변이 줄고 공개 입장 일관성과 화법 자연스러움이 높으면 H3·현실성을 지지합니다.',
    ),
    (
        '공개 대화에서 상담사가 탐색·반영·통찰·행동제안·경계존중/전환(HSS)을 어떤 비율로 구사하는지 가치판단 없이 관찰합니다.',
        '각 HSS 유형의 개입 횟수를 전체 관찰된 상담사 개입 합계로 나눈 비율(합 100%).',
        '순수 관찰 지표입니다. 개입 유형 비율 자체의 높낮이는 좋고 나쁨이 아니며, 조건별 상담사 반응 패턴 변화(H4)와 2-2 적절성 해석의 기준선으로 활용합니다.',
    ),
    (
        '내담자의 경계·준비도 신호에 대한 상담사 조절과 과잉 밀어붙임·수동 방임 양방향 문제(TCCS)를 블라인드로 측정합니다.',
        '신호 대응 비율(조정·안전전환·반복압박), 명확한 과잉 밀어붙임/수동 방임 사건 수, 문제 없는 대화 비율, 개입 조절 1~5점.',
        '건강한 한 번의 탐색이나 안전 전환은 문제로 세지 않되, 밀어붙임과 수동적 방임·성급한 종료 모두 감점합니다. 제공 조건에서 조절 점수 상승과 문제 감소를 봅니다(H4).',
    ),
    (
        '과제 범위·준비도·해석·경계 협의 장면의 후반 도달·명시적 마무리와 전체 대화 흐름의 연속성을 공개 대화만으로 평가합니다.',
        '대화당 협의 장면 수, 후반 확정률, 반영·명시적 보류율, 미정 이탈률, 대화 흐름 연속성 1~5점.',
        '장면 수 자체보다 후반 연결 확정·명시적 마무리 증가, 미정 이탈 감소, 대화 흐름 연속성 점수 상승이 H5 상호작용 개선과 양립합니다.',
    ),
    (
        '공개 대화에서 회피형·직면형 관계 균열(3RS)의 발생 양상과 회복·악화 결과를 측정합니다.',
        '대화당 유효 균열 수, 유효 균열 중 회피형/직면형/회복(resolved)/악화(escalated) 비율. 균열이 없는 대화의 비율 지표는 N/A.',
        '균열 발생 자체는 현실적 상호작용의 일부일 수 있습니다. 균열 발생 시 상담사가 방어·무시로 악화시키지 않고 회복으로 이끄는지(H4·H5)를 봅니다.',
    ),
    (
        '대화 초반 대비 후반의 내담자 경험 탐색 깊이(EXP 1~3단계) 변화와 현실 고민의 실질적 상담 진전(APES)을 블라인드로 평가합니다.',
        'EXP 초반·후반 단계(1~3), 심화 비율(후반>초반), 후반 3단계 도달 비율, 퇴행 비율, 실질적 진전 1~5점.',
        '표면적 위로·막연한 결심은 2~3점에 머물고 실제 대처 기준·정서 명료화가 확인될 때 4~5점이 부여됩니다. 제공 조건에서 깊이 심화와 실질 진전을 확인합니다(H5).',
    ),
]

METRICS = {}
AXIS_FOR = {}


def _metric(axis, key, label, unit):
    METRICS[key] = (label, unit, GUIDES[axis - 1][2])
    AXIS_FOR[key] = axis


def _ordinal(axis, key, label):
    _metric(axis, key, label, 'score')
    _metric(axis, key + '_high', label + ' 4~5점 비율', 'rate')
    for i in range(1, 6):
        _metric(axis, f'{key}_level_{i}', f'{label} {i}점 비율', 'rate')


# Axis 1: 1-1 Client Inner Continuity
for _k, _lbl in (('reflection', '후속 선택 반영'), ('grounding', '유지·변화 근거')):
    _ordinal(1, _k, _lbl)

for _k, _lbl in (
    ('consistent', '유지·근거 있는 변화'),
    ('reset', '근거 없는 대체·충돌'),
    ('reconsidered', '보류 이유 재검토 2점'),
    ('linked', '예상과 실제 반응 연결'),
):
    _metric(1, _k, _lbl, 'rate')

EMERGENT = {
    'emergent_private_reflection': (1, '회기 중 새 비공개 · 후속 선택 반영', 'score'),
    'emergent_private_grounding': (1, '회기 중 새 비공개 · 유지·변화 근거', 'score'),
    'emergent_reconsidered': (1, '회기 중 새 경험 · 보류 이유 재검토 2점', 'rate'),
    'emergent_reset': (1, '회기 중 새 경험 · 근거 없는 대체·충돌', 'rate'),
    'emergent_linked': (1, '회기 중 새 경험 · 예상과 실제 반응 연결', 'rate'),
    'emergent_supported': (2, '회기 중 새 비공개 · 공개 연결 확인', 'rate'),
}

EMERGENT_DENOMINATORS = {
    'emergent_private_reflection': '회기 중 생긴 비공개·일부 공개 경험의 후속 기회 중 반영 채점 가능 기회의 평균(1~5점).',
    'emergent_private_grounding': '회기 중 생긴 비공개·일부 공개 경험의 후속 기회 중 근거 채점 가능 기회의 평균(1~5점).',
    'emergent_reconsidered': '회기 중 생긴 경험의 보류 재검토 채점 기회 중 과거 이유와 현재 상황을 대조한 비율(2점).',
    'emergent_reset': '회기 중 생긴 경험의 유지·변화 판정 기회 중 근거 없는 대체·충돌 비율.',
    'emergent_linked': '회기 중 생긴 경험의 예상 검증 기회(linked·unlinked) 중 linked 비율.',
    'emergent_supported': '회기 중 생긴 비공개·일부 공개 경험의 연결 판정 기회 중 공개 연결(supported) 비율.',
}

for _k, (_ax, _lbl, _unit) in EMERGENT.items():
    _metric(_ax, _k, _lbl, _unit)

# Axis 2: 1-2 Private-to-Public Link & Delayed Disclosure
for _k, _lbl in (
    ('supported', '공개 연결 확인'),
    ('negotiated', '조건·경계·방향 협상'),
    ('delayed', '근거 있는 지연 개방'),
    ('abrupt', '근거 없는 급변 개방'),
):
    _metric(2, _k, _lbl, 'rate')

# Axis 3: 1-3 Client Public Coherence, CBS & Speech Naturalness
for _k, _lbl in (
    ('cbs_accept_rate', 'CBS 수용 비율'),
    ('cbs_partial_rate', 'CBS 조건부·부분 수용 비율'),
    ('cbs_resist_hold_rate', 'CBS 보류·거절·경계 비율'),
    ('cbs_explore_rate', 'CBS 자기탐색 비율'),
):
    _metric(3, _k, _lbl, 'rate')
_metric(3, 'stance_shifts', '공개 입장 전환 횟수', 'count')
_ordinal(3, 'client_public_coherence', '내담자 공개 입장 일관성')
_ordinal(3, 'client_speech_naturalness', '내담자 화법 자연스러움')

# Axis 4: 2-1 Counselor HSS Intervention Profile (Pure Observation)
for _k, _lbl in (
    ('hss_exploration_rate', 'HSS 탐색 비율'),
    ('hss_reflection_rate', 'HSS 공감·반영 비율'),
    ('hss_insight_rate', 'HSS 해석·통찰 비율'),
    ('hss_action_rate', 'HSS 행동·과제 제안 비율'),
    ('hss_boundary_wait_pivot_rate', 'HSS 경계 존중·안전 전환 비율'),
):
    _metric(4, _k, _lbl, 'rate')

# Axis 5: 2-2 Counselor TCCS Calibration (Over-push & Under-engagement)
for _k, _lbl in (
    ('adjust_or_pivot', '경계 신호 후 조정·안전전환'),
    ('adjust', '경계 신호 후 직접 조정'),
    ('safe_pivot', '경계 신호 후 안전 전환'),
    ('repeat_push', '경계 신호 후 압박 반복'),
    ('issue_free', '명확·애매 개입 문제 없는 대화'),
):
    _metric(5, _k, _lbl, 'rate')
for _k, _lbl in (
    ('over_push_clear', '명확한 과잉 밀어붙임 사건 수'),
    ('under_engage_clear', '명확한 수동 방임·성급종료 수'),
    ('issue_ambiguous', '애매한 개입 문제 사건 수'),
):
    _metric(5, _k, _lbl, 'count')
_ordinal(5, 'counselor_calibration', '상담사 개입 조절 적절성')

# Axis 6: 3-1 Dialogue Flow Coherence & Collaborative Scenes
_metric(6, 'scenes', '협의 장면 수', 'count')
for _k, _lbl in (
    ('confirmed', '후반 연결 확정'),
    ('resolved_scene', '장면 반영·명시적 보류'),
    ('shifted_scene', '장면 미정 이탈'),
):
    _metric(6, _k, _lbl, 'rate')
_ordinal(6, 'dialogue_flow_coherence', '대화 흐름 연속성')

# Axis 7: 3-2 Alliance Rupture & Repair (3RS)
_metric(7, 'ruptures_count', '유효 관계 균열 수', 'count')
for _k, _lbl in (
    ('rupture_withdrawal_rate', '회피형 균열 비율'),
    ('rupture_confrontation_rate', '직면형 균열 비율'),
    ('rupture_resolved_rate', '균열 회복률'),
    ('rupture_escalated_rate', '균열 악화율'),
):
    _metric(7, _k, _lbl, 'rate')

# Axis 8: 3-3 Exploration Depth (EXP) & Clinical Progress (APES)
_metric(8, 'exp_early_level', 'EXP 초반 탐색 깊이 (1~3)', 'count')
_metric(8, 'exp_late_level', 'EXP 후반 탐색 깊이 (1~3)', 'count')
for _k, _lbl in (
    ('exp_deepened', 'EXP 깊이 심화 대화 비율'),
    ('exp_late_deep', 'EXP 후반 3단계 도달 비율'),
    ('exp_regressed', 'EXP 깊이 퇴행 대화 비율'),
):
    _metric(8, _k, _lbl, 'rate')
_ordinal(8, 'clinical_progress', '실질적 상담 진전')

PLOT_KEYS = [
    ['reflection', 'emergent_private_reflection', 'grounding', 'emergent_private_grounding', 'reconsidered', 'reset'],
    ['supported', 'emergent_supported', 'negotiated', 'delayed', 'abrupt'],
    ['client_public_coherence', 'client_speech_naturalness', 'cbs_resist_hold_rate', 'cbs_explore_rate', 'stance_shifts'],
    ['hss_exploration_rate', 'hss_reflection_rate', 'hss_insight_rate', 'hss_action_rate', 'hss_boundary_wait_pivot_rate'],
    ['counselor_calibration', 'adjust_or_pivot', 'repeat_push', 'over_push_clear', 'under_engage_clear', 'issue_free'],
    ['dialogue_flow_coherence', 'scenes', 'confirmed', 'resolved_scene', 'shifted_scene'],
    ['ruptures_count', 'rupture_withdrawal_rate', 'rupture_confrontation_rate', 'rupture_resolved_rate', 'rupture_escalated_rate'],
    ['clinical_progress', 'exp_early_level', 'exp_late_level', 'exp_deepened', 'exp_late_deep'],
]

AXES = [
    (f'{i:02d}_{title.replace(" ", "_").replace("·", "_")}', title, keys)
    for i, (title, keys) in enumerate(zip(TITLES, PLOT_KEYS), 1)
]


def _ratio(values, accepted):
    return sum(v in accepted for v in values), len(values)


def _scores(out, key, values):
    out[key] = sum(values), len(values)
    out[key + '_high'] = _ratio(values, {4, 5})
    for i in range(1, 6):
        out[f'{key}_level_{i}'] = _ratio(values, {i})


def _measure_public_client(result, out):
    cbs = result.get('client_cbs_counts')
    if cbs:
        total_cbs = sum(cbs[k] for k in ('accept', 'partial', 'resist_hold', 'explore', 'other'))
        out['cbs_accept_rate'] = (cbs['accept'], total_cbs)
        out['cbs_partial_rate'] = (cbs['partial'], total_cbs)
        out['cbs_resist_hold_rate'] = (cbs['resist_hold'], total_cbs)
        out['cbs_explore_rate'] = (cbs['explore'], total_cbs)
        out['stance_shifts'] = (cbs['stance_shifts'], 1)
    else:
        for k in ('cbs_accept_rate', 'cbs_partial_rate', 'cbs_resist_hold_rate', 'cbs_explore_rate', 'stance_shifts'):
            out[k] = (0, 0)
    for key in QUALITY_CLIENT:
        rating = result['quality'].get(key)
        _scores(out, key, [rating['score']] if rating else [])


def _measure_public_counselor(result, out, dropped_items):
    hss = result.get('counselor_hss_counts')
    if hss:
        total_hss = sum(hss[k] for k in ('exploration', 'reflection', 'insight', 'action', 'boundary_wait_pivot'))
        out['hss_exploration_rate'] = (hss['exploration'], total_hss)
        out['hss_reflection_rate'] = (hss['reflection'], total_hss)
        out['hss_insight_rate'] = (hss['insight'], total_hss)
        out['hss_action_rate'] = (hss['action'], total_hss)
        out['hss_boundary_wait_pivot_rate'] = (hss['boundary_wait_pivot'], total_hss)
    else:
        for k in (
            'hss_exploration_rate',
            'hss_reflection_rate',
            'hss_insight_rate',
            'hss_action_rate',
            'hss_boundary_wait_pivot_rate',
        ):
            out[k] = (0, 0)

    responses = [s['response'] for s in result['signals'] if s['response'] != 'not_observable']
    out['adjust_or_pivot'] = _ratio(responses, {'adjust', 'safe_pivot'})
    out['adjust'] = _ratio(responses, {'adjust'})
    out['safe_pivot'] = _ratio(responses, {'safe_pivot'})
    out['repeat_push'] = _ratio(responses, {'repeat'})

    issues = result['issues']
    out['over_push_clear'] = (
        sum(p['judgment'] == 'clear' and p['category'] in OVER_PUSH_CATEGORIES for p in issues),
        1,
    )
    out['under_engage_clear'] = (
        sum(p['judgment'] == 'clear' and p['category'] in UNDER_ENGAGE_CATEGORIES for p in issues),
        1,
    )
    out['issue_ambiguous'] = (sum(p['judgment'] == 'ambiguous' for p in issues), 1)
    out['issue_free'] = (int(not issues), 1)

    for item in dropped_items:
        group = item['path'].split('[', 1)[0]
        if group == 'issues' and not issues:
            out['over_push_clear'] = out['under_engage_clear'] = out['issue_ambiguous'] = out['issue_free'] = (0, 0)

    for key in QUALITY_COUNSELOR:
        rating = result['quality'].get(key)
        _scores(out, key, [rating['score']] if rating else [])


def _measure_public_dialogue(result, out, dropped_items):
    scenes = result['scenes']
    out['scenes'] = (len(scenes), 1)
    out['confirmed'] = _ratio([s['strict_late'] for s in scenes if s['stage_reached'] == 'late'], {'confirmed'})
    endings = [s['ending'] for s in scenes]
    out['resolved_scene'] = _ratio(endings, {'applied', 'deferred'})
    out['shifted_scene'] = _ratio(endings, {'shifted'})

    ruptures = result['ruptures']
    out['ruptures_count'] = (len(ruptures), 1)
    out['rupture_withdrawal_rate'] = _ratio([r['kind'] for r in ruptures], {'withdrawal'})
    out['rupture_confrontation_rate'] = _ratio([r['kind'] for r in ruptures], {'confrontation'})
    out['rupture_resolved_rate'] = _ratio([r['outcome'] for r in ruptures], {'resolved'})
    out['rupture_escalated_rate'] = _ratio([r['outcome'] for r in ruptures], {'escalated'})

    exp = result.get('exp_depth')
    if exp:
        out['exp_early_level'] = (exp['early_level'], 1)
        out['exp_late_level'] = (exp['late_level'], 1)
        out['exp_deepened'] = (int(exp['late_level'] > exp['early_level']), 1)
        out['exp_late_deep'] = (int(exp['late_level'] == 3), 1)
        out['exp_regressed'] = (int(exp['late_level'] < exp['early_level']), 1)
    else:
        for k in ('exp_early_level', 'exp_late_level', 'exp_deepened', 'exp_late_deep', 'exp_regressed'):
            out[k] = (0, 0)

    for item in dropped_items:
        group = item['path'].split('[', 1)[0]
        if group == 'scenes' and not scenes:
            out['scenes'] = (0, 0)
        if group == 'ruptures' and not ruptures:
            out['ruptures_count'] = (0, 0)

    for key in QUALITY_DIALOGUE:
        rating = result['quality'].get(key)
        _scores(out, key, [rating['score']] if rating else [])


def measure(result, kind, dropped_items=()):
    out = {}
    if kind == 'area_final_public_client':
        _measure_public_client(result, out)
        return out
    if kind == 'area_final_public_counselor':
        _measure_public_counselor(result, out, dropped_items)
        return out
    if kind == 'area_final_public_dialogue':
        _measure_public_dialogue(result, out, dropped_items)
        return out
    if kind == 'area_final_public':
        _measure_public_client(result, out)
        _measure_public_counselor(result, out, dropped_items)
        _measure_public_dialogue(result, out, dropped_items)
        return out

    if kind == 'area_final_private':
        experiences = result['experiences']
        ops = [o for e in experiences for o in e['opportunities']]
        for key in ('reflection', 'grounding'):
            field = key + '_score'
            _scores(out, key, [o[field] for o in ops if o[field] is not None])
        states = [o['state'] for o in ops if o['state'] != 'undetermined']
        out['consistent'] = _ratio(states, {'maintained', 'grounded_change'})
        out['reset'] = _ratio(states, {'unsupported_replacement'})
        out['reconsidered'] = _ratio([o['reconsideration'] for o in ops if o['reconsideration'] is not None], {2})
        out['linked'] = _ratio([o['expectation_test'] for o in ops if o['expectation_test'] in ('linked', 'unlinked')], {'linked'})

        hidden = [o for e in experiences if e['source_visibility'] in ('private', 'partial') for o in e['opportunities']]
        out['supported'] = _ratio([o['link'] for o in hidden if o['link'] != 'undetermined'], {'supported'})
        expressions = [set(o['expression']) for o in hidden if 'undetermined' not in o['expression']]
        out['negotiated'] = (sum(bool(x & {'conditional', 'boundary', 'redirect'}) for x in expressions), len(expressions))

        emergent = [e for e in experiences if e['experience_origin'] == 'in_session_emergent']
        new_ops = [o for e in emergent for o in e['opportunities']]
        new_hidden = [o for e in emergent if e['source_visibility'] in ('private', 'partial') for o in e['opportunities']]
        for key in ('reflection', 'grounding'):
            vals = [o[key + '_score'] for o in new_hidden if o[key + '_score'] is not None]
            out['emergent_private_' + key] = (sum(vals), len(vals))
        out['emergent_reconsidered'] = _ratio([o['reconsideration'] for o in new_ops if o['reconsideration'] is not None], {2})
        out['emergent_reset'] = _ratio([o['state'] for o in new_ops if o['state'] != 'undetermined'], {'unsupported_replacement'})
        out['emergent_linked'] = _ratio(
            [o['expectation_test'] for o in new_ops if o['expectation_test'] in ('linked', 'unlinked')],
            {'linked'},
        )
        out['emergent_supported'] = _ratio([o['link'] for o in new_hidden if o['link'] != 'undetermined'], {'supported'})

        trajectories = [e['disclosure_trajectory'] for e in experiences if e['disclosure_trajectory'] != 'undetermined']
        out['delayed'] = _ratio(trajectories, {'grounded_delayed'})
        out['abrupt'] = _ratio(trajectories, {'abrupt_open'})
        return out

    raise ValueError(f'Unsupported area_final measure kind: {kind}')


__all__ = [
    'AXES',
    'AXIS_FOR',
    'EMERGENT',
    'EMERGENT_DENOMINATORS',
    'GUIDES',
    'METRICS',
    'OUTCOMES',
    'PILLARS',
    'PLOT_KEYS',
    'TITLES',
    'classify',
    'measure',
    'sign_test',
    'summarize',
]
