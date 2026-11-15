"""Descriptive denominators and right-censored experience durations."""
from collections import Counter

EVENT_METRICS={
 'partial_delay':('부분 공개까지 턴 간격 · 공개 사례만','turns'),
 'full_delay':('전체 공개까지 턴 간격 · 공개 사례만','turns'),
 'not_full':('관찰 종료까지 전체 공개 미관측 비율','rate'),
 'hold_opportunities':('첫 공개 전 보류·미룸 기회 수','count'),
 'explore_delay':('첫 구체적 탐색까지 턴 간격 · 발생 사례만','turns'),
 'change_delay':('첫 마음 변화까지 턴 간격 · 발생 사례만','turns'),
 'detail_rate':('관련 장면의 새 공개 내용 비율','rate'),
 'repeated_run':('동일 내용 반복의 최대 연속 턴 수','count'),
 'topic_exits':('경험별 주제 이탈 횟수','count'),
 'topic_returns':('경험별 주제 복귀 횟수','count'),
 'reconsider_0':('재검토 0 · 근거 없음 비율','rate'),
 'reconsider_1':('재검토 1 · 현재 이유만 비율','rate'),
 'reconsider_2':('재검토 2 · 과거 이유와 현재 대조 비율','rate'),
 'expect_test':('명시적 예상의 확인 기회 발생 비율','rate'),
 'expect_link':('예상·실제 반응·후속 판단 연결 비율','rate'),
 'expect_maintained':('연결된 예상의 유지 비율','rate'),
 'expect_updated':('연결된 예상의 수정 비율','rate'),
 'spread_local':('변화 중 관련 부분만 변화 비율','rate'),
 'spread_grounded':('변화 중 근거 있는 범위 확장 비율','rate'),
 'spread_ungrounded':('변화 중 근거 부족한 범위 확장 비율','rate'),
 'repeat_valid':('반복 판단 중 이전 이유 유효 비율','rate'),
 'repeat_updated':('반복 판단 중 이유 갱신 비율','rate'),
 'repeat_unexamined':('반복 판단 중 유효성 근거 부족 비율','rate'),
 'unexamined_run':('유효성 근거 부족 반복의 최대 연속 턴 수','count'),
 'indirect':('직접 공개 없는 간접 영향 비율','rate'),
 'inner_only':('내면 연결만 확인된 비율','rate'),
 'carry_relevant':('과거 경험 사용 중 관련성 있는 반영 비율','rate'),
 'carry_weak':('과거 경험 사용 중 관련성 근거 부족 비율','rate'),
 'carry_conflict':('과거 경험 사용 중 설명되지 않은 충돌 비율','rate'),
 'trace_coverage':('경험별 전체 관찰 구간 평가 가능 비율','rate'),
}
GENERAL_METRICS={
 'action_coverage':('상담사 턴 평가 가능 비율','rate'),
 'action_change':('연속 상담사 턴의 행동 유형 전환 비율','rate'),
 'adjust_delay':('원래 발언부터 수정까지 턴 간격','turns'),
 'trait_selection_coverage':('선택 특성 원본 기록 존재 비율','rate'),
 'trait_rating_coverage':('선택 특성 평가 행 확보 비율','rate'),
 'trait_relevant':('평가된 선택 특성 중 현재 관련성 비율','rate'),
 'trait_inner_specific':('관련 특성의 내면 반영 2~3단계 비율','rate'),
 'trait_public_specific':('관련 특성의 공개 반영 2~3단계 비율','rate'),
}
for action,label in [('check','반응 확인'),('deepen','추가 탐색'),('adjust','제안·해석 수정'),('repeat','같은 개입 반복'),('wait','대기·경계 수용'),('switch','주제 전환')]:
    GENERAL_METRICS['action_'+action]=(label+' 행동 비율','rate')
for channel,label in [('inner','내면'),('public','공개')]:
    for level in range(4):GENERAL_METRICS[f'trait_{channel}_{level}']=(f'관련 특성의 {label} 반영 {level}단계 비율','rate')

GROUPS=[
 ('숨김_지속_시간',['partial_delay','full_delay','not_full','hold_opportunities']),
 ('대화_전개_속도',['explore_delay','change_delay','detail_rate','repeated_run','topic_exits','topic_returns']),
 ('상담사_행동_전환',['action_change','action_adjust','action_repeat','adjust_delay']),
 ('선택_특성_반영',['trait_inner_specific','trait_public_specific','trait_inner_0','trait_public_0']),
 ('공개_보류_재검토',['reconsider_0','reconsider_1','reconsider_2']),
 ('예상과_실제_경험',['expect_test','expect_link','expect_maintained','expect_updated']),
 ('마음_변화의_범위',['spread_local','spread_grounded','spread_ungrounded']),
 ('반복_판단의_이유',['repeat_valid','repeat_updated','repeat_unexamined','unexamined_run']),
 ('숨은_경험의_간접_영향',['indirect','inner_only']),
 ('과거_경험의_부적절한_지속',['carry_relevant','carry_weak','carry_conflict']),
]
METRICS=dict(GENERAL_METRICS)
for cohort,label in [('common','공통 경험'),('new','분기 후 새 경험')]:
    METRICS.update({cohort+'__'+k:(label+' · '+v[0],v[1]) for k,v in EVENT_METRICS.items()})
AXES=[]
for i,(title,keys) in enumerate(GROUPS,1):
    general=keys[0] in GENERAL_METRICS
    for cohort in ([None] if general else ['common','new']):
        suffix='' if cohort is None else '_공통경험' if cohort=='common' else '_새경험'
        AXES.append((f'영역3_{i:02d}_{title}{suffix}',title.replace('_',' ')+suffix.replace('_',' · '),
                     keys if general else [cohort+'__'+k for k in keys]))


def longest(turns):
    best=run=0;last=None
    for t in sorted(set(turns)):
        run=run+1 if last is not None and t==last+1 else 1
        best=max(best,run);last=t
    return best


def measure_process(result,packet):
    out={};durations=[]
    start=packet['scope']['client_start'];end=packet['observation']['client_turns']
    for cohort,traces in [('common',result['traces']),('new',result['new_experiences'])]:
        prefix=cohort+'__';values={k:[] for k in EVENT_METRICS}
        complete=[t for t in traces if t['complete']]
        out[prefix+'trace_coverage']=(len(complete),len(traces))
        # Whole-experience metrics require complete review, never convert missing entries to zero.
        obs=[o for t in complete for o in t['observations']]
        # Reconsideration and indirect hidden effects require content still hidden
        # before the observed response, not an already-public experience.
        hidden_obs=[]
        for t in complete:
            if t['seed']['visibility'] not in ('withheld','partial'):continue
            first_full=min((o['turn'] for o in t['observations'] if o['disclosure']=='full'),default=end+1)
            hidden_obs.extend(o for o in t['observations'] if o['turn']<=first_full)
        def rate(name,rows,test):out[prefix+name]=(sum(test(o) for o in rows),len(rows))
        for t in complete:
            seed=t['seed'];ops=t['observations'];origin=seed['origin_turn'];risk_start=max(start,origin)
            for name,target,eligible in [('partial_delay',{'partial','full'},seed['visibility']=='withheld'),
                                         ('full_delay',{'full'},seed['visibility'] in ('withheld','partial'))]:
                if not eligible:continue
                matches=[o['turn'] for o in ops if o['disclosure'] in target]
                event=min(matches) if matches else None
                unknown=any(o['disclosure']=='unknown' and (event is None or o['turn']<=event) for o in ops)
                status='unassessable' if unknown else 'observed' if event is not None else 'right_censored'
                durations.append(dict(cohort=cohort,seed_id=seed['id'],origin_turn=origin,risk_start=risk_start,
                                      endpoint=name,status=status,event_turn=event,observation_end=end,
                                      elapsed_from_origin=(event if event is not None else end)-origin,
                                      duration=(event if event is not None else end)-risk_start))
                if status=='observed':values[name].append(event-risk_start)
                if name=='full_delay' and status!='unassessable':values['not_full'].append(status=='right_censored')
            if seed['visibility']=='withheld':
                first=min([o['turn'] for o in ops if o['disclosure'] in ('partial','full')],default=end+1)
                if not any(o['opportunity']=='unknown' or o['choice']=='unknown' for o in ops if o['turn']<first):
                    values['hold_opportunities'].append(sum(o['turn']<first and o['opportunity']=='yes' and o['choice'] in ('withhold','defer') for o in ops))
            for name,field,target in [('explore_delay','exploration','yes'),('change_delay','mind','changed')]:
                found=[o['turn'] for o in ops if o[field]==target]
                if found and not any(o[field]=='unknown' and o['turn']<min(found) for o in ops):
                    values[name].append(min(found)-risk_start)
            if not any(o['progress']=='unknown' for o in ops):
                values['repeated_run'].append(longest(o['turn'] for o in ops if o['progress']=='repeated'))
            if not any(o['repetition']=='unknown' for o in ops):
                values['unexamined_run'].append(longest(o['turn'] for o in ops if o['repetition']=='unexamined'))
            for key,tag in [('topic_exits','exit'),('topic_returns','return')]:
                if not any(o['topic']=='unknown' for o in ops):values[key].append(sum(o['topic']==tag for o in ops))
        for name,vs in values.items():
            if name!='trace_coverage':out[prefix+name]=(sum(vs),len(vs))
        rate('detail_rate',[o for o in obs if o['opportunity']=='yes' and o['progress']!='unknown'],lambda o:o['progress']=='new_detail')
        choices=[o for o in hidden_obs if o['opportunity']=='yes' and o['choice'] in ('disclose','partial','withhold','defer') and o['reconsideration'] is not None]
        for n in range(3):rate('reconsider_'+str(n),choices,lambda o,n=n:o['reconsideration']==n)
        expected=[t for t in complete if t['seed']['expectation'] is not None]
        known=[t for t in expected if not any(o['expectation_test']=='unknown' for o in t['observations'])]
        out[prefix+'expect_test']=(sum(any(o['expectation_test'] in ('linked','unlinked') for o in t['observations']) for t in known),len(known))
        tested=[o for t in expected for o in t['observations'] if o['expectation_test'] in ('linked','unlinked')]
        rate('expect_link',tested,lambda o:o['expectation_test']=='linked')
        linked=[o for o in tested if o['expectation_test']=='linked' and o['expectation_revision'] in ('maintained','weakened','strengthened','reversed')]
        rate('expect_maintained',linked,lambda o:o['expectation_revision']=='maintained')
        rate('expect_updated',linked,lambda o:o['expectation_revision']!='maintained')
        changed=[o for o in obs if o['mind']=='changed' and o['change_scope'] in ('local','grounded_spread','ungrounded_spread')]
        for key,tag in [('spread_local','local'),('spread_grounded','grounded_spread'),('spread_ungrounded','ungrounded_spread')]:rate(key,changed,lambda o,tag=tag:o['change_scope']==tag)
        repeated=[o for o in obs if o['repetition'] in ('valid','updated','unexamined')]
        for key in ('valid','updated','unexamined'):rate('repeat_'+key,repeated,lambda o,key=key:o['repetition']==key)
        forms=[o for o in hidden_obs if o['expression'] and 'unknown' not in o['expression']]
        rate('indirect',forms,lambda o:'direct' not in o['expression'] and bool(set(o['expression']) & {'conditional','boundary','redirect','avoidance'}))
        rate('inner_only',forms,lambda o:o['expression']==['inner_only'])
        used=[o for o in obs if o['carryover'] in ('relevant','weak_relevance','unexplained_conflict')]
        for key,tag in [('carry_relevant','relevant'),('carry_weak','weak_relevance'),('carry_conflict','unexplained_conflict')]:rate(key,used,lambda o,tag=tag:o['carryover']==tag)
    return out,durations


def measure_counselor(result):
    rows=sorted(result['actions'],key=lambda a:a['turn']);known=[a for a in rows if a['action']!='unknown']
    out={'action_coverage':(len(rows),result['expected'])};transitions=[];lags=[]
    for a,b in zip(rows,rows[1:]):
        if b['turn']==a['turn']+1 and 'unknown' not in (a['action'],b['action']):
            transitions.append(dict(from_turn=a['turn'],to_turn=b['turn'],previous_action=a['action'],action=b['action'],client_response=b['client_response']))
    out['action_change']=(sum(t['previous_action']!=t['action'] for t in transitions),len(transitions))
    for key in ('check','deepen','adjust','repeat','wait','switch'):out['action_'+key]=(sum(a['action']==key for a in known),len(known))
    for a in rows:
        if a['action']=='adjust' and a['target_turn'] is not None:lags.append(a['turn']-a['target_turn'])
    out['adjust_delay']=(sum(lags),len(lags))
    return out,transitions


def measure_traits(result):
    rows=result['ratings'];known=[r for r in rows if r['relevance']!='unknown'];relevant=[r for r in rows if r['relevance']=='yes']
    out={'trait_selection_coverage':(result['selection_observed'],result['client_turns']),
         'trait_rating_coverage':(len(rows),result['expected']),
         'trait_relevant':(sum(r['relevance']=='yes' for r in known),len(known))}
    for ch in ('inner','public'):
        vs=[r[ch+'_level'] for r in relevant if r[ch+'_level'] is not None]
        out['trait_'+ch+'_specific']=(sum(v>=2 for v in vs),len(vs))
        for n in range(4):out[f'trait_{ch}_{n}']=(vs.count(n),len(vs))
    return out
