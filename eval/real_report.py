"""Public-only descriptive reports. Branch opportunities are not matched events."""
from collections import defaultdict, Counter
from pathlib import Path
import json
import statistics

from data import read, write
from result_store import documents, input_packet, task_state
from real import AXIS_KEYS
from real_schema import RUBRIC_VERSION, review
import real_metrics
import real_strict_metrics
from real_schema import STRICT_VERSION
from output_layout import AXIS_DIR, COMBO_DIR, write_targets


def dialogue_summary(docs, manifest, metrics, samples):
    points=[]
    for doc in docs:
        for key in metrics:
            values=[samples[doc['id'],r,key] for r in range(manifest['config']['repeats']) if (doc['id'],r,key) in samples]
            valid=[(a,b) for a,b in values if b]
            points.append(dict(document=doc['id'],**{k:doc[k] for k in ('batch','profile','client','counselor','branch')},
                               metric=key,value=statistics.mean(a/b for a,b in valid) if valid else None,
                               numerator=sum(a for a,b in valid),denominator=sum(b for a,b in valid),
                               n_evaluable_repeats=len(valid),generation_complete=doc.get('generation_complete',True)))
    summary=[]
    for batch in manifest['batches']:
        for branch in ('provided','withheld'):
            for key in metrics:
                ps=[p for p in points if p['batch']==batch['id'] and p['branch']==branch and p['metric']==key]
                vs=[p['value'] for p in ps if p['value'] is not None]
                summary.append(dict(batch=batch['id'],client=batch['client'],counselor=batch['counselor'],branch=branch,metric=key,
                                    value=statistics.mean(vs) if vs else None,n_dialogues=len(ps),n_evaluable_dialogues=len(vs),
                                    numerator=sum(p['numerator'] for p in ps),denominator=sum(p['denominator'] for p in ps)))
    # Equal length, same batch/profile/repeat. Pair dialogue values, not unrelated events.
    groups=defaultdict(dict)
    for doc in docs: groups[doc['batch'],doc['profile']][doc['branch']]=doc
    pair_rows=[]; pair_skips=[]
    for (bid,profile),group in groups.items():
        if set(group)!={'provided','withheld'}:
            pair_skips.append(dict(batch=bid,profile=profile,reason='missing_branch'));continue
        left,right=group['provided'],group['withheld']
        def shape(d):
            return (d['scope'],[(t['turn'], 'client' in t, 'counselor' in t) for t in d['turns']],
                    (d.get('trailing_counselor') or {}).get('turn'))
        if shape(left)!=shape(right):
            pair_skips.append(dict(batch=bid,profile=profile,reason='different_observation_scope'));continue
        for key in metrics:
            differences=[]
            for repeat in range(manifest['config']['repeats']):
                a=samples.get((left['id'],repeat,key));b=samples.get((right['id'],repeat,key))
                if a and b and a[1] and b[1]:differences.append(a[0]/a[1]-b[0]/b[1])
            if differences:
                pair_rows.append(dict(batch=bid,profile=profile,metric=key,n_repeats=len(differences),
                                      provided_minus_withheld=statistics.mean(differences)))
    paired=[]
    for batch in manifest['batches']:
        for key in metrics:
            vs=[r['provided_minus_withheld'] for r in pair_rows if r['batch']==batch['id'] and r['metric']==key]
            paired.append(dict(batch=batch['id'],client=batch['client'],counselor=batch['counselor'],metric=key,
                               n_pairs=len(vs),provided_minus_withheld=statistics.mean(vs) if vs else None,
                               comparison='equal_scope_dialogue_descriptive_not_matched_events'))
    return points,summary,pair_rows,paired,pair_skips


def generate(run):
    from report import csv_write, draw_figures
    from combo_figures import draw_combinations
    from graph_guides import write_guide
    run=Path(run); manifest=read(run/'manifest.json')
    area = manifest['config'].get('evaluation_area','real')
    strict = area == 'real_strict'
    version = STRICT_VERSION if strict else RUBRIC_VERSION
    definitions = real_strict_metrics if strict else real_metrics
    metrics, axes = definitions.METRICS, definitions.AXES
    if manifest['rubric_version']!=version: raise ValueError('real rubric version mismatch')
    docs=documents(run,manifest); di={d['id']:d for d in docs}
    tasks=[];events=[];issues=[];audits=[];samples=defaultdict(list)
    for task in manifest['tasks']:
        state=task_state(run,task);status=state.get('status','pending');error=state.get('error','');audit={}
        if status=='completed':
            try:
                packet=input_packet(run,task)
                result,audit=review(state['result'],packet,area);audits.append(audit)
                doc=di[task['document']]
                meta={k:doc[k] for k in ('batch','profile','client','counselor','branch')}
                meta.update(document=doc['id'],repeat=task['repeat'])
                for axis in (*AXIS_KEYS,'problems'):
                    events.extend({**meta,'axis':axis,'data':json.dumps(row,ensure_ascii=False)} for row in result[axis])
                for category in ('warnings','excluded'):
                    issues.extend(dict(task=task['id'],category=category,detail=json.dumps(x,ensure_ascii=False)) for x in audit[category])
                values = real_metrics.measure(result,packet)
                if strict: values.update(real_strict_metrics.measure(result))
                for key,value in values.items(): samples[doc['id'],task['repeat'],key]=value
            except Exception as exc: status='invalid';error=str(exc)
        tasks.append(dict(task=task['id'],document=task['document'],kind=task['kind'],repeat=task['repeat'],
                          status=status,validation_quality=audit.get('quality',''),error=error,
                          elapsed_seconds=state.get('elapsed_seconds')))
    points,summary,pair_rows,paired,pair_skips = dialogue_summary(docs,manifest,metrics,samples)
    for name,rows in [('tasks',tasks),('events',events),('validation_issues',issues),('dialogue_metrics',points),
                      ('metrics',summary),('paired_differences',paired),('paired_profiles',pair_rows),('paired_exclusions',pair_skips)]:
        csv_write(run/(name+'.csv'),rows)
    failures=[t for t in tasks if t['status']!='completed']
    quality=dict(Counter(a['quality'] for a in audits))
    write(run/'summary.json',dict(evaluation_area=area,rubric_version=version,metrics=summary,
                                 paired_differences=paired,paired_exclusions=pair_skips,
                                 n_dialogues=len(docs),n_tasks=len(tasks),failures=failures,validation_quality=quality))
    folder=run/AXIS_DIR;folder.mkdir(exist_ok=True)
    draw_figures(folder,manifest['batches'],summary,points,failures,
                 sum(not d.get('generation_complete',True) for d in docs),axes_spec=axes,definitions=metrics,area=area)
    combos=draw_combinations(run,manifest['batches'],summary,points,axes,metrics,area)
    write_targets(run,manifest,docs,tasks);write_guide(run,area,axes,metrics)
    lines=[f'# {area} — 공개 대화의 맥락 반영과 상호작용 연결','',
           f'- 대화 {len(docs)}개, 평가 작업 {len(tasks)-len(failures)}/{len(tasks)} 처리 완료. 검증 상태: {quality}.',
           '- 대화당 1회 호출(반복·재시도 별도). 공개 발화만 입력하며 조건·버전·프로필·내면 기록을 숨깁니다.',
           '- 세 축은 0=연결 미관찰, 1=내용상 연결, 2=구체적 행동·전개 반영입니다. 0은 비현실적·오류를 뜻하지 않습니다.',
           '- 채점 가능/기회 없음/후속 관찰 불가/해석 불확실/검증 제외를 구분합니다. N/A를 0점으로 대체하지 않습니다.',
           '- 모든 지정 턴에서 기회를 판정합니다. 연결 점수와 분포는 채점 가능한 장면만 대상으로 장면→대화→조합 순으로 평균합니다. 반복도 대화 안에서 평균합니다.',
           '- 해석 불확실·기회 없음 비율의 분모는 유효 평가 행입니다. 누락·오류는 커버리지를 낮추고 불확실 비율에 섞지 않습니다.',
           '- 명확한 문제의 빈도는 입장 왜곡/경계 무시/해결 확정을 별도로 셉니다. 문제 발화 비율은 분기 후 관찰된 공개 발화 수가 분모이며, 같은 발화의 복수 유형은 한 번 셉니다.',
           '- 문제 탐색이 불완전하면 사건은 보존하지만 전체 빈도/미발생은 N/A입니다. 연결이 없다고 문제 사건으로 간주하지 않습니다.',
           '- 그래프는 조건별 대화 평균입니다. paired_differences.csv는 같은 프로필·동일 관찰 범위·같은 반복의 양쪽 유효 대화 차이입니다. 분기별 기회 내용은 같지 않으므로 동일 사건 효과가 아닙니다.',
           '- 같은 프로필이 조합에 반복되므로 독립 표본으로 합쳐 유의성을 주장하지 않습니다. 종합 점수·승자 순위는 만들지 않습니다.',
           '- 공개 연결 차이는 가설과 관련된 관찰일 뿐 임상적 현실성·상담 효과·과거 내면이 원인이라는 단독 증거는 아닙니다. 가설에 불리한 결과도 같은 기준으로 보고합니다.',
           '- [평가해석안내](평가해석안내.md) · [대상과 설정](평가대상.md)','',
           '| 배치 | 조건 | 지표 | 값 | 유효/전체 대화 |','|---|---|---|---:|---:|']
    for row in summary:
        value=row['value'];unit=metrics[row['metric']][1]
        rendered='N/A' if value is None else f'{value*100:.1f}%' if unit=='rate' else f'{value:.2f}'
        lines.append(f'| {row["batch"]} | {row["branch"]} | {metrics[row["metric"]][0]} | {rendered} | {row["n_evaluable_dialogues"]}/{row["n_dialogues"]} |')
    lines+=['','## 축별 그림','']+[f'![{title}]({AXIS_DIR}/{name}.png)' for name,title,_ in axes]
    lines+=['','## 조합별 그림','']+[f'![{title}]({COMBO_DIR}/{name}.png)' for name,title in combos]
    (run/'report.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    return len(failures)
