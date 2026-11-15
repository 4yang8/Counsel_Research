"""Ten-axis report; independent missingness and common/new experience cohorts."""
from collections import defaultdict, Counter
from pathlib import Path
import json
import statistics

from data import read,write
from result_store import documents,input_packet,task_state
from area3_schema import RUBRIC_VERSION,validate
from area3_validation import review
from area3_metrics import METRICS,AXES,measure_process,measure_counselor,measure_traits
from output_layout import AXIS_DIR,COMBO_DIR,write_targets
from combo_figures import draw_combinations
from graph_guides import write_guide


def survival_table(rows):
    grouped=defaultdict(list)
    for r in rows:
        if r['status'] in ('observed','right_censored'):
            grouped[r['batch'],r['branch'],r['cohort'],r['endpoint'],r['repeat']].append(r)
    out=[]
    for key,rs in grouped.items():
        survival=1.
        for duration in sorted({r['duration'] for r in rs}):
            risk=sum(r['duration']>=duration for r in rs)
            events=sum(r['duration']==duration and r['status']=='observed' for r in rs)
            censored=sum(r['duration']==duration and r['status']=='right_censored' for r in rs)
            survival*=1-events/risk
            out.append(dict(zip(('batch','branch','cohort','endpoint','repeat'),key),duration=duration,
                            at_risk=risk,disclosed=events,censored=censored,not_disclosed_estimate=survival))
    return out


def generate(run):
    from report import csv_write,draw_figures
    run=Path(run);m=read(run/'manifest.json')
    if m['rubric_version']!=RUBRIC_VERSION:raise ValueError('Area 3 rubric version mismatch')
    docs=documents(run,m);di={d['id']:d for d in docs};tasks=[];issues=[];events=[];durations=[];transitions=[];traits=[];samples=defaultdict(list)
    judged={};audits={}
    for t in m['tasks']:
        st=task_state(run,t);status=st.get('status','pending');error=st.get('error','');audit={}
        if status=='completed':
            try:
                p=input_packet(run,t);validate(st['result'],p,t['kind'])
                if t['kind']!='a3_seeds':
                    clean,audit=review(st['result'],p,t['kind']);audits[t['id']]=audit
                    judged[t['document'],t['repeat'],t['kind']]=(clean,p)
                    for category in ('warnings','excluded','invalid_axes'):
                        for issue in audit[category]:issues.append(dict(task=t['id'],document=t['document'],category=category,detail=json.dumps(issue,ensure_ascii=False)))
            except Exception as exc:status='invalid';error=str(exc)
        tasks.append(dict(task=t['id'],document=t['document'],kind=t['kind'],repeat=t['repeat'],status=status,
                          validation_quality=audit.get('quality',''),error=error,elapsed_seconds=st.get('elapsed_seconds')))
    for (did,repeat,kind),(result,packet) in judged.items():
        d=di[did];meta={k:d[k] for k in ('batch','client','counselor','profile','branch')};meta.update(document=did,repeat=repeat)
        if kind=='a3_process':
            measures,ds=measure_process(result,packet)
            durations.extend({**meta,**x} for x in ds)
            for cohort,key in [('common','traces'),('new','new_experiences')]:
                for trace in result[key]:events.append({**meta,'kind':kind,'cohort':cohort,'data':json.dumps(trace,ensure_ascii=False)})
        elif kind=='a3_counselor':
            measures,ts=measure_counselor(result);transitions.extend({**meta,**x} for x in ts)
            events.extend({**meta,'kind':kind,'cohort':'dialogue','data':json.dumps(x,ensure_ascii=False)} for x in result['actions'])
        else:
            measures=measure_traits(result)
            traits.extend({**meta,**{k:v for k,v in x.items() if k!='evidence'},'evidence':json.dumps(x['evidence'],ensure_ascii=False)} for x in result['ratings'])
        for metric,(num,den) in measures.items():samples[did,metric].append((num,den))
    points=[]
    for d in docs:
        for metric in METRICS:
            rs=samples[d['id'],metric];vs=[a/b for a,b in rs if b]
            points.append(dict(document=d['id'],**{k:d[k] for k in ('batch','client','counselor','profile','branch')},
                metric=metric,value=statistics.mean(vs) if vs else None,n_evaluable_repeats=len(vs),
                numerator=sum(a for a,b in rs if b),denominator=sum(b for a,b in rs),
                generation_complete=d.get('generation_complete',True),observed_client_turns=d['total_turns']))
    summary=[]
    for b in m['batches']:
        for branch in ('provided','withheld'):
            for key in METRICS:
                ps=[p for p in points if p['batch']==b['id'] and p['branch']==branch and p['metric']==key]
                vs=[p['value'] for p in ps if p['value'] is not None]
                summary.append(dict(batch=b['id'],client=b['client'],counselor=b['counselor'],branch=branch,metric=key,
                    value=statistics.mean(vs) if vs else None,n_dialogues=len(ps),n_evaluable_dialogues=len(vs),
                    numerator=sum(p['numerator'] for p in ps),denominator=sum(p['denominator'] for p in ps)))
    # Conservative paired descriptions: equal observation length and valid common
    # experience on both sides. No statistical independence or causal claim.
    groups=defaultdict(dict);paired_values=defaultdict(list)
    for d in docs:groups[d['batch'],d['profile']][d['branch']]=d
    for (bid,profile),g in groups.items():
        if set(g)!={'provided','withheld'}:continue
        a,b=g['provided'],g['withheld']
        if (a['total_turns'],a.get('observed_counselor_turns'))!=(b['total_turns'],b.get('observed_counselor_turns')):continue
        diff=defaultdict(list)
        for repeat in range(m['config']['repeats']):
            left=judged.get((a['id'],repeat,'a3_process'));right=judged.get((b['id'],repeat,'a3_process'))
            if left and right:
                la={t['seed']['id']:t for t in left[0]['traces'] if t['complete']}
                rb={t['seed']['id']:t for t in right[0]['traces'] if t['complete']}
                anchor_diffs=defaultdict(list)
                for sid in la.keys() & rb.keys():
                    if la[sid]['seed']!=rb[sid]['seed']:continue
                    lm,_=measure_process({'traces':[la[sid]],'new_experiences':[]},left[1])
                    rm,_=measure_process({'traces':[rb[sid]],'new_experiences':[]},right[1])
                    for key,(num,den) in lm.items():
                        rnum,rden=rm[key]
                        if key.startswith('common__') and den and rden:anchor_diffs[key].append(num/den-rnum/rden)
                for key,vs in anchor_diffs.items():diff[key].append(statistics.mean(vs))
        for key,vs in diff.items():paired_values[bid,key].append(statistics.mean(vs))
        for key in METRICS:
            if key.startswith('common__'):continue
            ps=[p for p in points if p['document']==a['id'] and p['metric']==key and p['value'] is not None]
            qs=[p for p in points if p['document']==b['id'] and p['metric']==key and p['value'] is not None]
            if ps and qs:paired_values[bid,key].append(ps[0]['value']-qs[0]['value'])
    paired=[dict(batch=b['id'],client=b['client'],counselor=b['counselor'],metric=key,
                 n_pairs=len(paired_values[b['id'],key]),provided_minus_withheld=statistics.mean(paired_values[b['id'],key]) if paired_values[b['id'],key] else None,
                 comparison='same_common_experiences' if key.startswith('common__') else 'dialogue_descriptive') for b in m['batches'] for key in METRICS]
    for name,rows in [('tasks',tasks),('events',events),('durations',durations),('counselor_transitions',transitions),
                      ('trait_ratings',traits),('survival',survival_table(durations)),('dialogue_metrics',points),('metrics',summary),('paired_differences',paired),('validation_issues',issues)]:
        csv_write(run/(name+'.csv'),rows)
    failures=[t for t in tasks if t['status']!='completed']
    write(run/'summary.json',dict(evaluation_area=3,rubric_version=RUBRIC_VERSION,metrics=summary,paired_differences=paired,
                                n_dialogues=len(docs),n_tasks=len(tasks),failures=failures,
                                validation_quality=dict(Counter(a['quality'] for a in audits.values()))))
    folder=run/AXIS_DIR;folder.mkdir(exist_ok=True)
    draw_figures(folder,m['batches'],summary,points,failures,sum(not d.get('generation_complete',True) for d in docs),axes_spec=AXES,definitions=METRICS,area=3)
    combos=[]
    for cohort in ('common','new'):
        axes=[axis for axis in AXES if any(k.startswith(cohort+'__') for k in axis[2]) or cohort=='common' and not any('__' in k for k in axis[2])]
        combos+=draw_combinations(run,m['batches'],summary,points,axes,METRICS,3,suffix=('_공통경험' if cohort=='common' else '_새경험'))
    write_targets(run,m,docs,tasks);write_guide(run,3,AXES,METRICS)
    lines=['# 평가영역3 — 시간적 전개와 선택 과정','',
           f'- 대화 {len(docs)}개, 평가 작업 {len(tasks)-len(failures)}/{len(tasks)} 처리 완료.',
           f'- 검증 상태: {dict(Counter(a["quality"] for a in audits.values()))}',
           '- [축별 목적·척도·가설 해석 안내](평가해석안내.md) / [평가 대상과 설정](평가대상.md)',
           '- 공통 경험과 새 경험은 별도 집계. 공통 경험 쌍 비교는 양쪽에서 완전하게 관찰된 동일 경험만 사용한다.',
           '- 시간 간격은 분기 시작(공통) 또는 발생 턴(새 경험)부터 센다. 공개·탐색·변화 발생 사례만의 평균은 전체 속도를 뜻하지 않는다.',
           '- 미공개 종료는 우측 검열. durations.csv와 survival.csv의 검열·위험집합을 함께 확인한다. 동일 프로필/경험은 독립 표본이 아니다.',
           '- 그래프 막대는 대화별 값 평균, 결측은 N/A. 결과를 종합 순위·임상적 우수성·기억 주입의 인과 효과로 해석하지 않는다.','',
           '| 배치 | 조건 | 지표 | 평균 | 유효/전체 대화 |','|---|---|---|---:|---:|']
    for s in summary:
        v=s['value'];unit=METRICS[s['metric']][1];value='N/A' if v is None else f'{100*v:.1f}%' if unit=='rate' else f'{v:.2f}'
        lines.append(f'| {s["batch"]} | {s["branch"]} | {METRICS[s["metric"]][0]} | {value} | {s["n_evaluable_dialogues"]}/{s["n_dialogues"]} |')
    lines+=['','## 평가축별 그림','']
    for name,title,_ in AXES:lines.append(f'![{title}]({AXIS_DIR}/{name}.png)')
    lines+=['','## 조합별 그림','']
    for name,title in combos:lines.append(f'![{title}]({COMBO_DIR}/{name}.png)')
    if failures:lines+=['','## 실패·미평가','']+[f'- {t["kind"]}: {t["status"]} — {t["error"]}' for t in failures]
    (run/'report.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    return len(failures)
