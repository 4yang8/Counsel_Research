"""Descriptive estimates, equal dialogue weights and matched common experiences."""
import statistics
from area2_report import measure as base_measure

METRICS={
 'anchors':('추적한 공통 경험 수','count'),
 'trace_coverage':('경험 추적 판단 가능 비율','rate'),
 'opportunity_rate':('관련 기회 발생 비율','rate'),
 'no_opportunity':('관련 기회 없음','rate'),
 'reflection':('과거 내면 반영의 구체성','score'),
 'private_reflection':('분기 시점에도 비공개인 경험의 반영','score'),
 'reflection_coverage':('반영 점수 판단 가능 장면','rate'),
 'reconsideration_coverage':('공개·보류 재검토 판단 가능 장면','rate'),
 'expectation_coverage':('예상 확인 판단 가능 장면','rate'),
 'expectation_opportunity':('예상을 확인할 기회','rate'),
 'expectation_linked':('예상과 실제 반응의 후속 연결','rate'),
 'expectation_unlinked':('확인 기회에서 연결 근거 없음','rate'),
 'expectation_maintained':('연결된 예상의 유지','rate'),
 'expectation_revised':('연결된 예상의 수정','rate'),
 'speech_supported':('공개 발화 선택과 연결된 경험','rate'),
 'inner_only':('내면 연결만 확인된 경험','rate'),
 'link_unknown':('발화 연결 판단 불가','rate'),
 'mind_change':('마음 변화가 관찰된 경험','rate'),
 'mind_and_speech':('같은 장면에서 마음·발화 동반 변화','rate'),
 'mind_without_speech':('마음 변화 장면에서 공개 범위 유지','rate'),
 'ever_unsupported':('근거 없는 대체·충돌이 관찰된 경험','rate'),
 'intention_conflict':('발화 계획과 실행의 충돌','rate'),
}
for n in range(1,6):METRICS[f'reflection_{n}']=(f'반영 {n}점 비율','rate')
for n,label in enumerate(('재검토 근거 없음','현재 이유만 제시','과거 이유와 현재 상황 대조')):
    METRICS[f'reconsideration_{n}']=(f'{n}단계 · {label}','rate')
AXES=[
 ('핵심_01_과거_내면의_후속_반영','과거 내면의 후속 반영',['reflection','private_reflection','opportunity_rate']),
 ('핵심_02_공개와_보류의_재검토','공개·보류 선택의 재검토',['reconsideration_0','reconsideration_1','reconsideration_2']),
 ('핵심_03_예상과_실제_반응의_연결','예상–실제 상담사 반응–후속 판단',['expectation_opportunity','expectation_linked','expectation_unlinked']),
 ('핵심_04_내면과_공개_발화의_연결','내면 흐름이 공개 발화까지 이어지는가',['speech_supported','inner_only','link_unknown']),
 ('핵심_05_마음과_발화의_동반_변화','마음 변화와 발화 선택 변화',['mind_change','mind_and_speech','mind_without_speech']),
 ('핵심_06_근거_없는_대체와_충돌','과거 경험의 대체·충돌과 발화 실행 충돌',['ever_unsupported','intention_conflict']),
]

def measure(result,anchors):
    base=base_measure(result,anchors)
    out={k:base.get(k,(0,0)) for k in METRICS}
    ai={a['id']:a for a in anchors};samples={k:[] for k in METRICS if k not in base}
    def valid(o,key):return o.get('_valid_axes',{}).get(key,False)
    for trace in result['traces']:
        a=ai[trace['anchor_id']];ops=trace['opportunities']
        if not ops:continue
        def add(key,vs):
            if vs:samples[key].append(statistics.mean(vs))
        scores=[o['reflection_score'] for o in ops if valid(o,'reflection_score') and o['reflection_score'] is not None]
        add('reflection',scores)
        if a['visibility_at_fork']=='private':add('private_reflection',scores)
        add('reflection_coverage',[int(valid(o,'reflection_score') and o['reflection_score'] is not None) for o in ops])
        for n in range(1,6):add(f'reflection_{n}',[int(s==n) for s in scores])
        choices=[o for o in ops if valid(o,'choice') and o['choice'] not in ('not_applicable','undetermined')]
        rs=[o['reconsideration'] for o in choices if valid(o,'reconsideration') and o['reconsideration'] is not None]
        add('reconsideration_coverage',[int(valid(o,'reconsideration') and o['reconsideration'] is not None) for o in choices])
        for n in range(3):add(f'reconsideration_{n}',[int(s==n) for s in rs])
        if a['expectation']:
            es=[o['expectation_test'] for o in ops if valid(o,'expectation_test') and o['expectation_test'] in ('linked','unlinked','no_opportunity')]
            add('expectation_coverage',[int(valid(o,'expectation_test') and o['expectation_test'] in ('linked','unlinked','no_opportunity')) for o in ops])
            add('expectation_opportunity',[int(s!='no_opportunity') for s in es])
            add('expectation_linked',[int(s=='linked') for s in es if s!='no_opportunity'])
            add('expectation_unlinked',[int(s=='unlinked') for s in es if s!='no_opportunity'])
            revisions=[o['expectation_revision'] for o in ops if valid(o,'expectation_test') and o['expectation_test']=='linked' and valid(o,'expectation_revision') and o['expectation_revision'] in ('maintained','weakened','strengthened','reversed')]
            add('expectation_maintained',[int(s=='maintained') for s in revisions])
            add('expectation_revised',[int(s!='maintained') for s in revisions])
    for k,vs in samples.items():out[k]=(sum(vs),len(vs))
    return out
