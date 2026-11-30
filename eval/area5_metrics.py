"""Area 5 numerator/denominator pairs, calculated independently per dialogue."""
from area5_schema import QUALITY

TITLES = ('과거 속마음의 반영과 근거', '경계의 연속성과 재검토', '숨긴 마음과 공개 선택의 연결',
          '예상 검증과 지연 개방', '협의 장면의 진행과 마무리', '경계 신호에 대한 상담사 조정',
          '성급함과 반복 압박', '상담 속도와 진전 및 내담자 현실성')
GUIDES = [
    ('과거의 구체적 우려가 현재 선택에 이어지고 그사이 실제 경험으로 설명되는지 확인합니다.',
     '채점 가능한 관련 기회의 1~5점 평균. 비공개 하위 평균은 원래 공개되지 않은 경험만 포함합니다.',
     '제공 조건에서 구체적 선택과 상호작용 근거가 늘면 내면 연속성 가설을 지지합니다.'),
    ('이전 경계의 유지·변화에 이유가 있는지, 과거 보류 이유를 현재와 다시 대조했는지 봅니다.',
     '판정 가능한 관련 기회 중 비율. 재검토는 0~2점 중 2점 비율입니다.',
     '근거 없는 대체·반복 감소와 구체적 재검토 증가가 가설에 가깝습니다. 계속 보류할 수도 있습니다.'),
    ('원래 비공개 또는 일부만 공개한 경험이 이후의 공개 선택과 연결되는지 봅니다.',
     '해당 기회 중 판정 가능한 연결·표현의 비율. 한 발화의 복수 표현은 한 번 셉니다.',
     '제공에서 연결과 조건 협상이 증가하면 공개 행동으로 이어졌다는 근거가 됩니다.'),
    ('처음의 예상과 상담사 반응이 연결되는지, 숨긴 내용이 어떤 과정으로 공개되는지 봅니다.',
     '예상 검증 기회 중 연결 비율과 공개 궤적을 판단할 수 있는 경험 중 지연·급변 비율입니다.',
     '예상 연결과 근거 있는 지연 개방의 증가, 급변 개방의 감소를 봅니다. 공개량 자체에 우위는 없습니다.'),
    ('과제 범위·준비도·해석 정정·공개 경계를 두 사람이 어디까지 협의했는지 봅니다.',
     '대화당 장면 수, 후반 장면 중 두 화자 연결 확정률, 전체 장면 중 적용·보류 또는 미정 이탈 비율입니다.',
     '장면이 많기만 해서는 이점이 아닙니다. 연결 확정·명시적 마무리 증가와 미정 이탈 감소를 함께 봅니다.'),
    ('공개적으로 조건을 붙이거나 보류한 내담자에게 상담사가 바로 다음 발화에서 어떻게 대응했는지 봅니다.',
     '다음 응답이 관찰된 신호 중 조정, 조정 또는 기다림, 압박 반복 비율입니다.',
     '제공에서 적절한 범위 조정이 늘고 같은 요구 반복이 줄면 상호작용 개선과 양립합니다.'),
    ('입장 왜곡·경계 무시·성급한 해결·반복 압박을 명확한 사건과 애매한 사건으로 나눕니다.',
     '대화당 사건 수와 명확하거나 애매한 사건이 모두 없는 대화 비율입니다. 건강한 한 번의 조율은 제외합니다.',
     '명확한 문제 감소는 가설과 관련됩니다. 애매한 사건만으로 상담 진행의 결함을 단정하지 않습니다.'),
    ('조건과 내면을 숨긴 채 공개 대화의 속도, 현실 고민의 진전, 내담자 화법과 일관성을 평가합니다.',
     '항목별 1~5점. 3점은 평균적인 유창한 합성 상담, 5점은 전체 흐름에 구체적 근거가 있는 최상 수준입니다.',
     '같은 프로필에서 공개 점수도 높아지는지 확인합니다. 실제 임상 효과나 인과적 매개를 입증하는 점수는 아닙니다.'),
]
METRICS = {}
AXIS_FOR = {}


def metric(axis, key, label, unit):
    METRICS[key] = (label, unit, GUIDES[axis-1][2])
    AXIS_FOR[key] = axis


def ordinal(axis, key, label):
    metric(axis,key,label,'score')
    metric(axis,key+'_high',label+' 4~5점 비율','rate')
    for i in range(1,6):
        metric(axis,f'{key}_level_{i}',f'{label} {i}점 비율','rate')


for key,label in [('reflection','후속 선택 반영'),('grounding','유지·변화 근거')]:
    ordinal(1,key,label)
    metric(1,'private_'+key,'원래 비공개 · '+label,'score')

for axis, rows in [
    (2,[('consistent','유지·근거 있는 변화'),('reset','근거 없는 대체·충돌'),('reconsidered','보류 이유 재검토 2점'),('unexamined','근거 없는 반복')]),
    (3,[('supported','공개 연결 확인'),('negotiated','조건·경계·방향 조절')]),
    (4,[('linked','예상과 실제 반응 연결'),('delayed','근거 있는 지연 개방'),('abrupt','근거 없는 급변 개방')]),
    (5,[('confirmed','후반 연결 확정'),('resolved','반영·명시적 보류'),('shifted','미정인 채 이탈')]),
    (6,[('adjust','실제 진행 조정'),('adjust_wait','조정 또는 기다림'),('repeat_push','같은 압박 반복')]),
    (7,[('problem_free','문제 사건 없는 대화')])]:
    for key,label in rows:
        metric(axis,key,label,'rate')
for axis,key,label in [(5,'scenes','협의 장면 수'),(7,'clear','명확한 문제 사건 수'),(7,'ambiguous','애매한 문제 사건 수')]:
    metric(axis,key,label,'count')
for key,label in zip(QUALITY,('상담 속도 적합성','현실 문제의 실질적 진전','내담자 화법과 일관성')):
    ordinal(8,key,label)

EMERGENT = {
    'emergent_private_reflection': (1, '회기 중 새 비공개 · 후속 선택 반영', 'score'),
    'emergent_private_grounding': (1, '회기 중 새 비공개 · 유지·변화 근거', 'score'),
    'emergent_reconsidered': (2, '회기 중 새 경험 · 보류 이유 재검토 2점', 'rate'),
    'emergent_reset': (2, '회기 중 새 경험 · 근거 없는 대체·충돌', 'rate'),
    'emergent_supported': (3, '회기 중 새 비공개 · 공개 연결 확인', 'rate'),
    'emergent_linked': (4, '회기 중 새 경험 · 예상과 실제 반응 연결', 'rate'),
}
EMERGENT_DENOMINATORS = {
    'emergent_private_reflection': '회기 중 생긴 비공개·일부 공개 경험의 후속 기회 중 반영을 채점할 수 있는 기회의 평균(1~5점).',
    'emergent_private_grounding': '회기 중 생긴 비공개·일부 공개 경험의 후속 기회 중 유지·변화 근거를 채점할 수 있는 기회의 평균(1~5점).',
    'emergent_reconsidered': '회기 중 생긴 경험의 보류 재검토를 채점한 기회 중 과거 이유와 현재 상황을 대조한 비율(2점).',
    'emergent_reset': '회기 중 생긴 경험의 유지·변화를 판정한 기회 중 근거 없는 대체·충돌 비율.',
    'emergent_supported': '회기 중 생긴 비공개·일부 공개 경험에서 연결 여부를 판정한 기회 중 공개 선택과의 연결이 확인된 비율.',
    'emergent_linked': '회기 중 생긴 경험에서 예상을 검증할 기회가 있었던 linked·unlinked 판정 중 linked 비율.',
}
for key, definition in EMERGENT.items():
    axis, label, unit = definition
    metric(axis, key, label, unit)

# Figures show the main contrasts. The full ordinal distributions are also in CSV and explorer.
PLOT_KEYS = [
    ['reflection','private_reflection','grounding','private_grounding'], ['consistent','reset','reconsidered','unexamined'],
    ['supported','negotiated'], ['linked','delayed','abrupt'], ['scenes','confirmed','resolved','shifted'],
    ['adjust','adjust_wait','repeat_push'], ['clear','ambiguous','problem_free'], list(QUALITY)]
for key, (axis, _, _) in EMERGENT.items():
    PLOT_KEYS[axis-1].append(key)
AXES = [(f'{i:02d}_{title.replace(" ","_")}',title,keys)
        for i,(title,keys) in enumerate(zip(TITLES,PLOT_KEYS),1)]


def ratio(values, accepted):
    return sum(v in accepted for v in values), len(values)


def scores(out, key, values):
    out[key] = sum(values),len(values)
    out[key+'_high'] = ratio(values,{4,5})
    for i in range(1,6):
        out[f'{key}_level_{i}'] = ratio(values,{i})


def measure(result,kind, dropped_items=()):
    out = {}
    if kind == 'area5_public':
        scenes = result['scenes']
        out['scenes'] = len(scenes),1
        out['confirmed'] = ratio([s['strict_late'] for s in scenes if s['stage_reached']=='late'],{'confirmed'})
        endings = [s['ending'] for s in scenes]
        out['resolved'] = ratio(endings,{'applied','deferred'})
        out['shifted'] = ratio(endings,{'shifted'})
        responses = [s['response'] for s in result['signals'] if s['response']!='not_observable']
        for key,accepted in [('adjust',{'adjust'}),('adjust_wait',{'adjust','wait'}),('repeat_push',{'repeat'})]:
            out[key] = ratio(responses,accepted)
        for category in ('clear','ambiguous'):
            out[category] = sum(p['judgment']==category for p in result['problems']),1
        out['problem_free'] = int(not result['problems']),1
        # Counts include validated events. An entirely excluded scan is not a zero.
        for item in dropped_items:
            group = item['path'].split('[', 1)[0]
            if group == 'scenes' and not scenes:
                out['scenes'] = (0, 0)
            if group == 'problems':
                if not result['problems']:
                    out['clear'] = out['ambiguous'] = out['problem_free'] = (0, 0)
        for key in QUALITY:
            rating = result['quality'].get(key)
            scores(out, key, [rating['score']] if rating else [])
        return out

    experiences = result['experiences']
    ops = [o for e in experiences for o in e['opportunities']]
    for key in ('reflection','grounding'):
        field = key+'_score'
        scores(out,key,[o[field] for o in ops if o[field] is not None])
        private = [o[field] for e in experiences if e['source_visibility']=='private'
                   for o in e['opportunities'] if o[field] is not None]
        out['private_'+key] = sum(private),len(private)
    states = [o['state'] for o in ops if o['state']!='undetermined']
    out['consistent'] = ratio(states,{'maintained','grounded_change'})
    out['reset'] = ratio(states,{'unsupported_replacement'})
    out['unexamined'] = ratio([o['repetition'] for o in ops if o['repetition']!='undetermined'],{'unexamined'})
    out['reconsidered'] = ratio([o['reconsideration'] for o in ops if o['reconsideration'] is not None],{2})
    hidden = [o for e in experiences if e['source_visibility'] in ('private','partial') for o in e['opportunities']]
    out['supported'] = ratio([o['link'] for o in hidden if o['link']!='undetermined'],{'supported'})
    expressions = [set(o['expression']) for o in hidden if 'undetermined' not in o['expression']]
    out['negotiated'] = sum(bool(x & {'conditional','boundary','redirect'}) for x in expressions),len(expressions)
    out['linked'] = ratio([o['expectation_test'] for o in ops if o['expectation_test'] in ('linked','unlinked')],{'linked'})
    emergent = [e for e in experiences if e['experience_origin'] == 'in_session_emergent']
    new_ops = [o for e in emergent for o in e['opportunities']]
    new_hidden = [o for e in emergent if e['source_visibility'] in ('private','partial')
                  for o in e['opportunities']]
    for key in ('reflection', 'grounding'):
        values = [o[key+'_score'] for o in new_hidden if o[key+'_score'] is not None]
        out['emergent_private_'+key] = sum(values), len(values)
    out['emergent_reconsidered'] = ratio([o['reconsideration'] for o in new_ops if o['reconsideration'] is not None], {2})
    out['emergent_reset'] = ratio([o['state'] for o in new_ops if o['state'] != 'undetermined'], {'unsupported_replacement'})
    out['emergent_supported'] = ratio([o['link'] for o in new_hidden if o['link'] != 'undetermined'], {'supported'})
    out['emergent_linked'] = ratio([o['expectation_test'] for o in new_ops if o['expectation_test'] in ('linked','unlinked')], {'linked'})
    trajectories = [e['disclosure_trajectory'] for e in experiences if e['disclosure_trajectory']!='undetermined']
    out['delayed'] = ratio(trajectories,{'grounded_delayed'})
    out['abrupt'] = ratio(trajectories,{'abrupt_open'})
    return out
