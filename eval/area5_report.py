"""Whole-dialogue descriptive comparisons; no matched private experiences assumed."""
import json
import jsonschema
from pathlib import Path

from area5_metrics import AXES, METRICS, measure
from area5_schema import RUBRIC_VERSION, GROUPS
from area5_validation import review
from combo_figures import draw_combinations
from data import read, write
from graph_guides import write_guide
from output_layout import AXIS_DIR, COMBO_DIR, write_targets
from real_report import dialogue_summary
from result_store import documents, input_packet, task_state


def generate(run):
    from report import csv_write, draw_figures
    run = Path(run)
    manifest = read(run/'manifest.json')
    if manifest['rubric_version'] != RUBRIC_VERSION:
        raise ValueError('area5 rubric version mismatch')
    docs = documents(run,manifest)
    by_id = {d['id']:d for d in docs}
    samples, tasks, events = {}, [], []
    dependencies = {t['id']:t for t in manifest['tasks'] if t['kind']=='area5_public_anchors'}
    for task in manifest['tasks']:
        state = task_state(run,task)
        status, error = state['status'], state.get('error','')
        kind = task['kind']
        doc = by_id[task['document']]
        audit = state.get('validation', {})
        if status == 'completed':
            try:
                result, audit = review(state.get('raw_result',state['result']),input_packet(run,task),kind)
                if audit['quality'] == 'unusable':
                    raise ValueError('유효한 평가 항목 없음')
                if kind != 'area5_public_anchors':
                    dropped = list(audit['dropped_items'])
                    if task.get('depends_on'):
                        anchor_state = task_state(run,dependencies[task['depends_on']])
                        prefixes = {v:k for k,v in GROUPS.items()}
                        for item in anchor_state.get('validation',{}).get('dropped_items',[]):
                            name, _, index = item['path'].partition('[')
                            dropped.append(dict(item,path=prefixes.get(name,name)+'['+index))
                    for key,value in measure(result,kind,dropped).items():
                        samples[doc['id'],task['repeat'],key] = value
                    for field in ('experiences','scenes','signals','problems','quality'):
                        entries = result.get(field,[])
                        if field == 'quality' and entries:
                            entries = [dict(metric=k,**v) for k,v in entries.items()]
                        for row in entries:
                            events.append({**{k:doc[k] for k in ('batch','client','counselor','branch','profile')},
                                           'document':doc['id'], 'repeat':task['repeat'], 'kind':kind,
                                           'axis':field, 'data':json.dumps(row,ensure_ascii=False)})
            except (KeyError,ValueError,TypeError) as exc:
                status, error = 'invalid', str(exc)
            except jsonschema.ValidationError as exc:
                status, error = 'invalid', exc.message
        tasks.append(dict(task=task['id'],document=doc['id'],kind=kind,repeat=task['repeat'],status=status,error=error,
                          validation_quality=audit.get('quality',''),dropped_items=len(audit.get('dropped_items',[]))))
    points, summary, profiles, paired, exclusions = dialogue_summary(docs,manifest,METRICS,samples)
    for name, rows in [('tasks',tasks),('events',events),('dialogue_metrics',points),('metrics',summary),
                       ('paired_differences',paired),('paired_profiles',profiles),('paired_exclusions',exclusions)]:
        csv_write(run/(name+'.csv'),rows)
    failures = [t for t in tasks if t['status']!='completed']
    partial = sum(t['validation_quality'] == 'partial' for t in tasks)
    write(run/'summary.json',dict(evaluation_area=5,rubric_version=RUBRIC_VERSION,n_dialogues=len(docs),
                                  n_tasks=len(tasks),n_partial=partial,failures=failures,metrics=summary,paired_differences=paired,
                                  paired_exclusions=exclusions))
    folder = run/AXIS_DIR
    folder.mkdir(exist_ok=True)
    draw_figures(folder,manifest['batches'],summary,points,failures,sum(not d['generation_complete'] for d in docs),
                 axes_spec=AXES,definitions=METRICS,area=5)
    combos = draw_combinations(run,manifest['batches'],summary,points,AXES,METRICS,5)
    write_targets(run,manifest,docs,tasks)
    write_guide(run,5,AXES,METRICS)
    lines = ['# 평가영역5 · 내면 연속성과 공개 상담 진행','',
             f'전체 {len(docs)}편, 판독 {len(tasks)-len(failures)}/{len(tasks)}건 완료(일부 항목 제외 {partial}건).',
             '회기 중 새 경험은 특정 상담사 행동에 반응해 생긴 경험입니다. 새 비공개 지표는 그중 원래 비공개 또는 일부 공개였던 경험만 집계합니다.',
             '각 대화의 첫 턴부터 마지막 관찰 발화까지 내면 포함·공개 전용으로 각각 판독합니다. 축 1~4는 내면의 연결을, 축 5~8은 공개 대화에서 확인되는 협의·진행을 측정합니다.',
             '비율과 점수는 대화 안에서 계산한 뒤 반복과 대화를 순서대로 평균합니다. 관련 기회 없음은 N/A입니다. 3점은 평균적 유창성, 5점은 엄격한 최상 수준입니다. 건강한 일회 조율은 문제에 포함하지 않습니다.',
             '짝 차이는 같은 배치·프로필·관찰 길이·반복에서 양쪽 값이 있을 때만 제공합니다. 독립 대화에 등장한 경험은 서로 다를 수 있습니다.',
             '[지표 해석](평가해석안내.md) · [대상 조합](평가대상.md)','',
             '| 배치 | 조건 | 지표 | 값 | 유효/전체 대화 |','|---|---|---|---:|---:|']
    for row in summary:
        label, unit, _ = METRICS[row['metric']]
        value = row['value']
        display = 'N/A' if value is None else f'{value:.1%}' if unit=='rate' else f'{value:.2f}'
        lines.append(f'| {row["batch"]} | {row["branch"]} | {label} | {display} | {row["n_evaluable_dialogues"]}/{row["n_dialogues"]} |')
    lines += ['','## 축별 그림','']+[f'![{title}]({AXIS_DIR}/{name}.png)' for name,title,_ in AXES]
    lines += ['','## 조합별 그림','']+[f'![{title}]({COMBO_DIR}/{name}.png)' for name,title in combos]
    (run/'report.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    return len(failures)
