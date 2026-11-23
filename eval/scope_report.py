"""Scene census, shared-prefix opening counts and conservative fork comparisons."""
from collections import Counter, defaultdict
from pathlib import Path
from jsonschema.exceptions import ValidationError
import json
import statistics

from data import read, write
from output_layout import AXIS_DIR, COMBO_DIR, write_targets
from result_store import documents, task_state
from scope_analysis import TYPES, STAGES, ENDINGS, INITIATORS, RUBRIC_VERSION, STRICT_VERSION, STRICT_OUTCOMES, input_packet, validate

BINARY = {'yes':'관찰', 'no':'미관찰'}
AXES = {'occurrence':('등장 대화 비율', BINARY),
        'frequency':('대화당 등장 횟수', {'zero':'0회','one':'1회','two':'2회','many':'3회 이상'}),
        'initiator':('장면을 연 주체', INITIATORS),
        **{s:(v+' 도달률', BINARY) for s,v in STAGES.items()},
        'ending':('마지막 상태', ENDINGS), 'return':('같은 사안 복귀율', BINARY)}
STRICT_AXES = {**AXES, 'strict_late': ('후반 장면의 구체적 연결', STRICT_OUTCOMES)}
GUIDE = '''전체 대화를 조건별로 읽고, 유형마다 독립적으로 집계한다. 등장률과 대화당 횟수 분포의 분모는 유효한 대화 판독 수, 나머지 비율의 분모는 해당 유형의 장면 판독 수다. 같은 장면이 여러 유형에 속할 수 있다. 단계마다 해당 유형 전체 장면 중 관찰 여부를 표시하며 세 단계의 비율을 합산하지 않는다.

metrics.csv의 window는 전체(all), 분기 뒤 새로 열린 유형(post_new), 공통에서 열린 유형(shared_origin), 공통 발생과 개시 주체를 한 번 센 값(common_once)이다. 공통 발생 집계는 프로필·반복별 제공 판독을 우선하고 없으면 미제공 판독을 쓴다. 공통 구간을 두 번 더하지 않는다. shared_origin의 후속 전개는 분기별로 따로 센다.

paired_scenes.csv는 양쪽의 관찰 범위가 같을 때 공통 구간에서 같은 유형·발화 위치에 유일하게 열린 후보끼리 비교한다. 사안 이름과 근거를 함께 확인할 수 있게 남긴다. 같은 위치라도 의미가 다른지 사람이 확인할 여지가 있다. 여러 후보이거나 한쪽 판독에 없으면 짝 비교에서 제외한다. 분기 뒤 새로 열린 사안은 서로 짝짓지 않는다. late_comparison은 공통에서 이미 후반인 경우와 분기 후 선행·동시·한쪽만 도달·양쪽 미도달을 구분한다.

표와 그림에서 반복은 별도 판독으로 집계한다. counts는 실제 독립 대화 수와 구분해야 한다. 실패·대기는 분모에서 제외하고, 유효 판독에서 장면이 없으면 등장률에 0으로 반영한다. 부분 생성 대화는 관찰된 시점까지만 판독하며 마지막 응답 기회가 짧을 수 있다. 분모 0은 N/A다.

장면 발생은 상담 상황의 재현 기회다. 후반 도달·빠른 진행·상담사 개시는 가설 지지 점수가 아니다. 명시적 보류도 충분한 협의 뒤의 후반일 수 있다. 같은 공통 사안에서 두 분기의 후속 근거와 마지막 상태를 함께 읽는다.
'''


def is_common(ref, doc):
    return ref['turn'] < doc['scope'][ref['channel']+'_start']


def tracks_of(result):
    return [(i, scene['issue'], t) for i,scene in enumerate(result['scenes'],1) for t in scene['tracks']]


def pair_rows(group, meta, strict=False):
    missing = set(('provided','withheld')) - group.keys()
    row = dict(**meta, kind='', turn='', channel='', status='', provided_issue='', withheld_issue='',
               provided_ending='', withheld_ending='', provided_quote='', withheld_quote='', provided_late='', withheld_late='',
               provided_late_channel='', withheld_late_channel='', late_comparison='',
               provided_shared_stage='', withheld_shared_stage='', provided_new_stages='', withheld_new_stages='')
    if strict:
        row.update(provided_strict_late='', withheld_strict_late='')
    if missing:
        return [{**row,'status':'missing_valid_'+'_'.join(sorted(missing))}]
    indices = []
    shapes = []
    for branch in ('provided','withheld'):
        doc, entries = group[branch]
        shapes.append((doc['scope'], doc['total_turns'], (doc.get('trailing_counselor') or {}).get('turn')))
        index = defaultdict(list)
        for _, issue, t in entries:
            ref = t['opening']
            if is_common(ref,doc):
                index[t['kind'],ref['turn'],ref['channel']].append((issue,t))
        indices.append(index)
    if shapes[0]!=shapes[1]:
        return [{**row,'status':'unequal_observation_window'}]
    rows = []
    for key in sorted(indices[0].keys() | indices[1].keys()):
        r = {**row, 'kind':key[0], 'turn':key[1], 'channel':key[2]}
        counts = []
        for branch, idx in zip(('provided','withheld'),indices):
            candidates = idx.get(key,[])
            counts.append(len(candidates))
            r[branch+'_issue'] = ' / '.join(issue for issue,_ in candidates)
            if len(candidates)==1:
                t=candidates[0][1]
                if strict and t['strict_late']:
                    r[branch+'_strict_late']=t['strict_late']['status']
                r[branch+'_ending']=t['ending']
                r[branch+'_quote']=t['opening']['quote']
                observed=[s for s in STAGES if t[s]]
                doc=group[branch][0]
                shared=[s for s in observed if is_common(t[s],doc)]
                r[branch+'_shared_stage']=shared[-1] if shared else 'opening'
                r[branch+'_new_stages']=','.join(s for s in observed if not is_common(t[s],doc))
                if t['late']:
                    r[branch+'_late']=t['late']['turn']
                    r[branch+'_late_channel']=t['late']['channel']
        r['status']='matched_opening' if counts==[1,1] else 'ambiguous_or_unmatched'
        if r['status']=='matched_opening':
            milestones = []
            for branch, idx in zip(('provided','withheld'),indices):
                late=idx[key][0][1]['late']
                milestones.append((late['turn'],late['channel']=='client') if late else None)
            a,b=milestones
            boundary=(group['provided'][0]['scope']['client_start'], True)
            if any(v is not None and v < boundary for v in milestones):
                r['late_comparison']='already_late_in_common' if a==b else 'common_stage_judgments_differ'
            elif a is None or b is None:
                r['late_comparison']='provided_only' if a else 'withheld_only' if b else 'neither_observed'
            else:
                r['late_comparison']='same_utterance' if a==b else 'provided_earlier' if a<b else 'withheld_earlier'
        rows.append(r)
    return rows or [{**row, 'status':'no_shared_opening_detected'}]


def figure_links(paths):
    lines = []
    for folder,title in [(AXIS_DIR,'평가축별 그림'),(COMBO_DIR,'조합별 그림')]:
        lines.extend(['', '## '+title, ''])
        for path in paths:
            if path.parent.name == folder:
                label=path.stem.replace('__',' × ') if folder==COMBO_DIR else path.stem.replace('_',' ')
                lines.append(f'- [{label}]({folder}/{path.name})')
    return lines


def generate(run):
    from report import csv_write
    from scope_figures import draw
    run=Path(run)
    manifest=read(run/'manifest.json')
    area = manifest['config'].get('evaluation_area','scope')
    strict = area == 'scope_strict'
    axes = STRICT_AXES if strict else AXES
    version = STRICT_VERSION if strict else RUBRIC_VERSION
    title = 'scope_strict · 상담 장면의 후반 연결' if strict else '상담scope유형분석'
    if manifest['rubric_version']!=version:
        raise ValueError('상담scope유형분석 기준 버전을 확인하세요.')
    docs=documents(run,manifest)
    by_id={d['id']:d for d in docs}
    groups=defaultdict(dict)
    distributions=defaultdict(Counter)
    tasks, details, events, intervals, pairs=[],[],[],[],[]
    counts=Counter()
    def observe(batch,branch,window,entries):
        by_type=defaultdict(list)
        for _,_,t in entries:
            by_type[t['kind']].append(t)
        for kind in TYPES:
            track_list=by_type[kind]
            key=(batch,branch,window,kind)
            counts[key]+=len(track_list)
            distributions[key,'occurrence']['yes' if track_list else 'no']+=1
            freq=('zero','one','two','many')[min(len(track_list),3)]
            distributions[key,'frequency'][freq]+=1
            for t in track_list:
                distributions[key,'initiator'][t['initiator']]+=1
                if window=='common_once':
                    continue
                if strict and t['strict_late']:
                    distributions[key,'strict_late'][t['strict_late']['status']]+=1
                distributions[key,'ending'][t['ending']]+=1
                distributions[key,'return']['yes' if t['returns'] else 'no']+=1
                for stage in STAGES:
                    distributions[key,stage]['yes' if t[stage] else 'no']+=1

    for task in manifest['tasks']:
        state=task_state(run,task)
        doc=by_id[task['document']]
        status=state.get('status','pending')
        err=state.get('error','')
        group=groups[doc['batch'],doc['profile'],task['repeat']]
        if status=='completed':
            try:
                result=validate(state['result'],input_packet(doc,task),area)
            except (ValueError,KeyError,TypeError) as exc:
                status,err='invalid',str(exc)
            except ValidationError as exc:
                status,err='invalid',exc.message
        tasks.append(dict(task=task['id'],document=doc['id'],kind=area,repeat=task['repeat'],status=status,error=err))
        if status!='completed':
            continue
        entries=tracks_of(result)
        group[doc['branch']]=(doc,entries)
        meta={k:doc[k] for k in ('batch','client','counselor','profile','branch')}
        meta.update(document=doc['id'],repeat=task['repeat'],generation_complete=doc.get('generation_complete',True))
        for window,subset in [('all',entries),('shared_origin',[e for e in entries if is_common(e[2]['opening'],doc)]),
                              ('post_new',[e for e in entries if not is_common(e[2]['opening'],doc)])]:
            observe(doc['batch'],doc['branch'],window,subset)
            per_type=Counter(t['kind'] for _,_,t in subset)
            details.append({**meta,'window':window,'unique_scenes':len({i for i,_,_ in subset}),
                            **{kind:per_type[kind] for kind in TYPES}})
        for i,issue,t in entries:
            events.append(dict(**meta,scene=i,issue=issue,kind=t['kind'],origin='common' if is_common(t['opening'],doc) else 'post',
                               track=json.dumps(t,ensure_ascii=False)))
            refs={'opening':t['opening'],**{k:t[k] for k in STAGES}}
            for first,last in [('opening','early'),('early','middle'),('middle','late'),('opening','late')]:
                if refs[first] and refs[last]:
                    intervals.append(dict(**meta,scene=i,kind=t['kind'],start=first,end=last,
                                          elapsed_turns=refs[last]['turn']-refs[first]['turn']))
    for (batch,profile,repeat),group in groups.items():
        if group:
            doc,entries=group.get('provided') or group['withheld']
            observe(batch,'shared','common_once',[e for e in entries if is_common(e[2]['opening'],doc)])
        pairs.extend(pair_rows(group,dict(batch=batch,profile=profile,repeat=repeat),strict))

    metrics=[]
    for batch in manifest['batches']:
        slices=[(b,w) for b in ('provided','withheld') for w in ('all','shared_origin','post_new')]
        for branch,window in [*slices,('shared','common_once')]:
            for kind in TYPES:
                key=(batch['id'],branch,window,kind)
                n=sum(distributions[key,'occurrence'].values())
                for axis,(_,cats) in axes.items():
                    if window=='common_once' and axis not in ('occurrence','frequency','initiator'):
                        continue
                    c=distributions[key,axis]
                    den=sum(c.values())
                    for cat in cats:
                        metrics.append(dict(batch=batch['id'],client=batch['client'],counselor=batch['counselor'],branch=branch,
                                            window=window,kind=kind,axis=axis,category=cat,count=c[cat],denominator=den,
                                            rate=c[cat]/den if den else None,scene_count=counts[key],dialogue_readings=n,
                                            scenes_per_dialogue=counts[key]/n if n else None))
    for name,rows in [('tasks',tasks),('dialogue_metrics',details),('events',events),('metrics',metrics),
                      ('stage_intervals',intervals),('paired_scenes',pairs)]:
        csv_write(run/(name+'.csv'),rows)
    failed=sum(t['status']!='completed' for t in tasks)
    write(run/'summary.json',dict(evaluation_area=area,rubric_version=version,n_tasks=len(tasks),
                                  n_completed=len(tasks)-failed,n_incomplete=failed,n_documents=len(docs),metrics=metrics))
    write_targets(run,manifest,docs,tasks)
    (run/'평가해석안내.md').write_text('# '+title+'\n\n'+GUIDE+('\n후반 연결의 분모는 기존 후반 도달 장면입니다. 관찰 불가와 불확실은 별도 범주입니다. 보류·거절도 연결 확인에 포함합니다.' if strict else ''),encoding='utf-8')
    paths=draw(run,manifest['batches'],metrics)
    lines=['# '+title,'',f'공개 대화 {len(docs)}개. 평가 완료 {len(tasks)-failed}/{len(tasks)}회. 부분 생성 대화 {sum(not d.get("generation_complete",True) for d in docs)}개.',
           '', '표의 발생은 등장 대화 / 유효 대화, 단계는 해당 단계가 관찰된 장면 / 해당 유형 장면이다. 같은 장면의 중간 단계가 비어 있을 수 있다.','',
           '|배치|조건|유형|발생|장면 수|초반|중반|후반|발생→후반 턴차 중앙값|','|---|---|---|---:|---:|---:|---:|---:|---:|']
    lags=defaultdict(list)
    for row in intervals:
        if row['start']=='opening' and row['end']=='late':
            lags[row['batch'],row['branch'],row['kind']].append(row['elapsed_turns'])
    for b in manifest['batches']:
        for branch in ('provided','withheld'):
            for kind,label in TYPES.items():
                key=(b['id'],branch,'all',kind)
                def fraction(axis):
                    c=distributions[key,axis]
                    return f"{c['yes']}/{sum(c.values())}" if sum(c.values()) else '—'
                vs=lags[b['id'],branch,kind]
                cells=[b['id'],{'provided':'제공','withheld':'미제공'}[branch],label,fraction('occurrence'),counts[key],
                       *(fraction(s) for s in STAGES),statistics.median(vs) if vs else '—']
                lines.append('| '+' | '.join(map(str,cells))+' |')
    if strict:
        lines += ['', '## 기존 후반 도달 장면의 연결', '',
                  '각 열은 후반 장면 수입니다. 연결 확인에는 수용·보류·거절이 모두 포함됩니다.',
                  '|배치|조건|유형|후반 장면|연결 확인|근거 미확인|후속 관찰 불가|판단 불확실|',
                  '|---|---|---|---:|---:|---:|---:|---:|']
        for b in manifest['batches']:
            for branch, name in [('provided','제공'),('withheld','미제공')]:
                for kind, label in TYPES.items():
                    counts_late = distributions[(b['id'],branch,'all',kind),'strict_late']
                    cells = [b['id'],name,label,sum(counts_late.values()),*(counts_late[k] for k in STRICT_OUTCOMES)]
                    lines.append('| '+' | '.join(map(str,cells))+' |')
    lines+=['','[해석 안내](평가해석안내.md) · [조합 목록](평가대상.md) · [분기 전 공통 장면의 짝 비교](paired_scenes.csv)','',
            *figure_links(paths)]
    (run/'report.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    return failed

