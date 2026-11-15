"""Area 2 descriptive event trajectories; never treat missing judgments as zero."""
from collections import defaultdict, Counter
import json
from pathlib import Path
import statistics

from area2_schema import RUBRIC_VERSION, validate
from area2_validation import review
from data import read, write
from result_store import documents, input_packet, task_state
from output_layout import AXIS_DIR, COMBO_DIR, write_targets
from combo_figures import draw_combinations

METRICS={
    'anchors':('추적한 공통 경험 수','count'),
    'related':('관련 기회가 있었던 경험 수','count'),
    'trace_coverage':('경험 추적 판단 가능 비율','rate'),
    'opportunity_rate':('관련 기회 발생 비율','rate'),
    'no_opportunity':('관련 기회 없음','rate'),
    'maintained':('마지막 관련 장면에서 유지','rate'),
    'grounded_change':('마지막 관련 장면에서 근거 있는 변화','rate'),
    'unsupported_replacement':('마지막 관련 장면에서 근거 없는 대체·충돌','rate'),
    'undetermined':('마지막 관련 장면에서 상태 확인 불가','rate'),
    'ever_unsupported':('대체·충돌이 한 번 이상 관찰된 경험','rate'),
    'speech_supported':('공개 발화 선택과 연결된 경험','rate'),
    'inner_only':('내면 연결만 확인된 경험','rate'),
    'link_unknown':('내면과 발화의 연결 판단 불가','rate'),
    'disclosure':('내용 공개가 관찰된 경험','rate'),
    'stance_adjustment':('입장·조건 조절이 관찰된 경험','rate'),
    'explicit_boundary':('경계 표현이 관찰된 경험','rate'),
    'indirect_limit':('간접 제한이 관찰된 경험','rate'),
    'mind_change':('마음 변화가 관찰된 경험','rate'),
    'mind_and_speech':('같은 장면에서 마음·발화 선택이 함께 변화한 경험','rate'),
    'mind_without_speech':('마음 변화 장면에서 공개 범위가 유지된 경험','rate'),
    'intention_conflict':('발화 계획과 실행의 충돌이 관찰된 경험','rate'),
    'first_change_lag':('처음 근거 있는 변화까지 턴 간격','turns'),
}
AXES=[
 ('영역2_01_관련_상황의_발생','공통 경험의 관련 상황 발생',['anchors','trace_coverage','opportunity_rate','no_opportunity']),
 ('영역2_02_과거_경험의_후속_상태','과거 경험의 후속 상태',['maintained','grounded_change','unsupported_replacement','undetermined']),
 ('영역2_03_내면과_공개_발화의_연결','내면과 공개 발화의 연결',['speech_supported','inner_only','link_unknown']),
 ('영역2_04_마음과_발화_선택의_변화','마음과 발화 선택의 변화',['mind_change','mind_and_speech','mind_without_speech']),
]


def coverage(trace):
    return trace.get('_coverage', 'related' if trace['opportunities'] else 'no_opportunity')


def measure(result,anchors):
    traces=result['traces'];known=[t for t in traces if coverage(t)!='unassessable']
    related=[t for t in known if t['opportunities']];n=len(traces);k=len(known);r=len(related)
    out={'anchors':(n,1),'related':(r,1 if k or not n else 0),'trace_coverage':(k,n),
         'opportunity_rate':(r,k),'no_opportunity':(k-r,k)}
    valid=lambda o,*axes:all(o.get('_valid_axes',{}).get(a,True) for a in axes)
    last=[max(t['opportunities'],key=lambda o:o['turn']) for t in related if not t.get('_incomplete')]
    last=[o for o in last if valid(o,'state')]
    for state in ('maintained','grounded_change','unsupported_replacement','undetermined'):
        out[state]=(sum(o['state']==state for o in last),len(last))
    def exists(t,predicate,axes):
        ops=t['opportunities'];good=[o for o in ops if valid(o,*axes)]
        if any(predicate(o) for o in good):return True
        if t.get('_incomplete') or len(good)!=len(ops):return None
        return False
    def rate(name,predicate,axes):
        vs=[exists(t,predicate,axes) for t in related]
        out[name]=(sum(v is True for v in vs),sum(v is not None for v in vs))
    rate('ever_unsupported',lambda o:o['state']=='unsupported_replacement',('state',))
    links=[]
    for t in related:
        ops=t['opportunities'];good=[o for o in ops if valid(o,'link')];ls={o['link'] for o in good}
        if 'supported' in ls:links.append('supported')
        elif len(good)!=len(ops) or t.get('_incomplete'):continue
        else:links.append('inner_only' if 'inner_only' in ls else 'undetermined')
    for name,label in [('speech_supported','supported'),('inner_only','inner_only'),('link_unknown','undetermined')]:
        out[name]=(links.count(label),len(links))
    for name in ('disclosure','stance_adjustment','explicit_boundary','indirect_limit'):
        rate(name,lambda o,name=name:name in o['expression'],('expression',))
    changed=lambda o:o['mind'] in ('softened','strengthened','reinterpreted','mixed')
    rate('mind_change',changed,('mind',))
    rate('mind_and_speech',lambda o:changed(o) and o['speech'] in ('expanded','narrowed','stance_changed'),('mind','speech'))
    rate('mind_without_speech',lambda o:changed(o) and o['speech']=='maintained',('mind','speech'))
    rate('intention_conflict',lambda o:o['intention_alignment']=='conflict',('intention_alignment',))
    origins={a['id']:a['origin_turn'] for a in anchors};lags=[]
    for t in related:
        if t.get('_incomplete') or not all(valid(o,'state') for o in t['opportunities']):continue
        changes=[o for o in t['opportunities'] if o['state']=='grounded_change']
        if changes:lags.append(min(o['turn'] for o in changes)-origins[t['anchor_id']])
    out['first_change_lag']=(sum(lags),len(lags))
    return out


def generate(run, spec=None):
    from report import csv_write
    cfg=spec or {k:globals()[k] for k in ('RUBRIC_VERSION','validate','review','measure','METRICS','AXES','draw')}
    RUBRIC_VERSION,validate,review,measure,METRICS,AXES,draw=(cfg[k] for k in ('RUBRIC_VERSION','validate','review','measure','METRICS','AXES','draw'))
    area=cfg.get('area',2);tracking_kind=cfg.get('tracking_kind','trajectory')
    run=Path(run);m=read(run/'manifest.json')
    if m['rubric_version']!=RUBRIC_VERSION:raise ValueError('Shared-event rubric version mismatch')
    docs=documents(run,m);di={d['id']:d for d in docs};judged={};tasks=[];events=[];points=[];failures=[];issues=[];audits={}
    for task in m['tasks']:
        st=task_state(run,task);status=st.get('status','pending');error=st.get('error','')
        if status=='completed':
            try:
                p=input_packet(run,task);result=validate(st['result'],p,task['kind'])
                if task['kind']==tracking_kind:
                    result,audit=review(st['result'],p);audits[task['id']]=audit
                    for category in ('warnings','excluded','invalid_axes'):
                        for issue in audit[category]:
                            issues.append({'task':task['id'],'document':task['document'],'repeat':task['repeat'],
                                           'category':category,**issue})
                judged[task['id']]=(result,p)
            except Exception as exc:status='invalid';error=str(exc)
        tasks.append({'task':task['id'],'document':task['document'],'kind':task['kind'],'repeat':task['repeat'],
                      'status':status,'error':error,'validation_quality':audits.get(task['id'],{}).get('quality',''),
                      'elapsed_seconds':st.get('elapsed_seconds')})
        if status!='completed':failures.append(tasks[-1])
    samples=defaultdict(list)
    for task in m['tasks']:
        if task['kind']!=tracking_kind or task['id'] not in judged:continue
        result,p=judged[task['id']];d=di[task['document']]
        vals=measure(result,p['anchors'])
        for metric,(num,den) in vals.items():samples[d['id'],metric].append((num,den))
        anchors={a['id']:a for a in p['anchors']}
        for trace in result['traces']:
            events.append({'document':d['id'],'batch':d['batch'],'client':d['client'],'counselor':d['counselor'],
                           'profile':d['profile'],'branch':d['branch'],'repeat':task['repeat'],
                           'anchor_id':trace['anchor_id'],'origin_turn':anchors[trace['anchor_id']]['origin_turn'],
                           'source_visibility':anchors[trace['anchor_id']]['source_visibility'],
                           'anchor':json.dumps(anchors[trace['anchor_id']],ensure_ascii=False),
                           'trace':json.dumps(trace,ensure_ascii=False)})
    # Include missing axes explicitly as NA for every observed dialogue.
    for d in docs:
        for metric in METRICS:
            vals=samples.get((d['id'],metric),[]);valid=[a/b for a,b in vals if b]
            points.append({'document':d['id'],'batch':d['batch'],'client':d['client'],'counselor':d['counselor'],
                           'profile':d['profile'],'branch':d['branch'],'metric':metric,
                           'value':statistics.mean(valid) if valid else None,
                           'numerator':sum(a for a,b in vals if b),'denominator':sum(b for a,b in vals),
                           'n_evaluable_repeats':len(valid),'generation_complete':d.get('generation_complete',True),
                           'observed_client_turns':d['total_turns']})
    summary=[]
    for b in m['batches']:
        for branch in ('provided','withheld'):
            for metric in METRICS:
                ps=[p for p in points if p['batch']==b['id'] and p['branch']==branch and p['metric']==metric]
                vs=[p['value'] for p in ps if p['value'] is not None]
                summary.append({'batch':b['id'],'client':b['client'],'counselor':b['counselor'],'branch':branch,'metric':metric,
                                'value':statistics.mean(vs) if vs else None,'n_dialogues':len(ps),'n_evaluable_dialogues':len(vs),
                                'numerator':sum(p['numerator'] for p in ps),'denominator':sum(p['denominator'] for p in ps)})
    # Require both branches in the same repeat with the same fixed anchor selection.
    by_task={(t['document'],t['repeat']):t for t in m['tasks'] if t['kind']==tracking_kind}
    group=defaultdict(dict)
    for d in docs:group[d['batch'],d['profile']][d['branch']]=d
    paired=[];pair_values=defaultdict(list);pair_opportunities=[];paired_anchor_counts=Counter()
    for (bid,profile),g in group.items():
        if not {'provided','withheld'}<=set(g):continue
        a,b=g['provided'],g['withheld']
        if a['total_turns']!=b['total_turns']:continue
        diffs=defaultdict(list)
        for repeat in range(m['config']['repeats']):
            ta=by_task.get((a['id'],repeat));tb=by_task.get((b['id'],repeat))
            if not ta or not tb or ta['id'] not in judged or tb['id'] not in judged:continue
            ja,pa=judged[ta['id']];jb,pb=judged[tb['id']]
            if ta['depends_on']!=tb['depends_on']:raise ValueError('Pair anchors differ')
            # Shared-event opportunity coverage: distinguish absent opportunity from poor response.
            at={t['anchor_id']:t for t in ja['traces']};bt={t['anchor_id']:t for t in jb['traces']}
            for anchor in pa['anchors']:
                ta_trace=at[anchor['id']];tb_trace=bt[anchor['id']]
                aa=bool(ta_trace['opportunities']);bb=bool(tb_trace['opportunities'])
                unknown=coverage(ta_trace)=='unassessable' or coverage(tb_trace)=='unassessable'
                pair_opportunities.append({'batch':bid,'profile':profile,'repeat':repeat,'anchor_id':anchor['id'],
                                           'source_visibility':anchor['source_visibility'],
                                           'coverage':'unassessable' if unknown else 'both' if aa and bb else 'provided_only' if aa else 'withheld_only' if bb else 'neither'})
            # Compare the same anchors with usable values on both sides, per metric.
            values=defaultdict(list)
            for anchor in pa['anchors']:
                ma=measure({'traces':[at[anchor['id']]]},[anchor])
                mb=measure({'traces':[bt[anchor['id']]]},[anchor])
                for key in METRICS:
                    x,xd=ma[key];y,yd=mb[key]
                    if xd and yd:values[key].append(x/xd-y/yd)
            for key,vs in values.items():
                diffs[key].append(sum(vs) if METRICS[key][1]=='count' else statistics.mean(vs))
                paired_anchor_counts[bid,key]+=len(vs)
        for key,v in diffs.items():pair_values[bid,key].append(statistics.mean(v))
    for b in m['batches']:
        for key in METRICS:
            vs=pair_values[b['id'],key]
            paired.append({'batch':b['id'],'client':b['client'],'counselor':b['counselor'],'metric':key,
                           'n_pairs':len(vs),'n_comparable_anchor_ratings':paired_anchor_counts[b['id'],key],'provided_minus_withheld':statistics.mean(vs) if vs else None})
    csv_write(run/'tasks.csv',tasks);csv_write(run/'events.csv',events)
    csv_write(run/'paired_opportunities.csv',pair_opportunities)
    csv_write(run/'validation_issues.csv',issues)
    csv_write(run/'dialogue_metrics.csv',points);csv_write(run/'metrics.csv',summary);csv_write(run/'paired_differences.csv',paired)
    write(run/'summary.json',{'evaluation_area':area,'rubric_version':RUBRIC_VERSION,'metrics':summary,'paired_differences':paired,
                             'failures':failures,'n_dialogues':len(docs),'n_tasks':len(tasks),
                             'validation_quality':dict(Counter(a['quality'] for a in audits.values())),
                             'validation_issue_counts':dict(Counter(i['category'] for i in issues)),
                             'paired_opportunities':dict(Counter(p['coverage'] for p in pair_opportunities))})
    figures=run/AXIS_DIR;figures.mkdir(exist_ok=True)
    if spec:
        draw(figures,m['batches'],summary,points,failures=failures,partial_count=sum(not d.get('generation_complete',True) for d in docs))
    else:
        draw(figures,m['batches'],summary,points)
    lines=['# 평가영역 2 — 공통 내면 경험의 후속 추적','',
           f'- 대화 {len(docs)}개 · 응답 처리 {len(tasks)-len(failures)}/{len(tasks)} 완료. 모델 `{m["config"]["model"]}`, effort `{m["config"]["effort"]}`.',
           '- 공통 구간만으로 최대 6개 경험 선정 → 동일 경험으로 분기별 독립 추적. 선택에 사용된 미래 정보 없음.',
           '- 기존 6축과 다른 평가이며 1~5점 종합점수나 품질 순위를 만들지 않음.',
           f'- 추적 검증 상태: {dict(Counter(a["quality"] for a in audits.values()))}. 일부 사건·항목 제외는 대화 전체 실패와 구분하며 validation_issues.csv에 기록.',
           '- 근거 부족으로 제외된 항목은 N/A이며 상태 확인 불가라는 모델 판정과 구분. 모든 사건이 제외된 경험은 기회 없음으로 세지 않음.',
           '- state는 원래 경험의 핵심 유지/변화, mind는 그 경험의 구체적 감정·생각 방향. 핵심 유지와 부분 변화는 함께 가능하며 mind 기반 변화 지표에 포함.',
           '- 관련 기회 없음 ≠ 상태 확인 불가 ≠ 근거 없는 대체·충돌. 실패/미평가와 기회 없음은 반영 실패로 세지 않음.',
           '- 상태는 경험별 마지막 관련 장면(해당 근거가 유효한 경우). 발화 연결은 경험별 한 번 이상 관찰 여부. 같은 경험을 여러 턴 반복해도 분모는 한 경험.',
           '- 발화 연결 세 범주는 배타적: 공개 연결이 한 번이라도 있으면 공개 연결, 그 외 내면 연결이 있으면 내면만, 나머지는 판단 불가.',
           '- 마음·발화 동시 변화와 마음 변화·공개 범위 유지는 다른 장면에서 모두 발생할 수 있으므로 합이 100%일 필요 없음.',
           '- 막대는 대화별 비율의 평균. metrics.csv에 사건 분자/분모와 유효 대화 수 보존. 관련 기회가 없는 대화의 상태/연결 지표는 N/A.',
           '- paired_opportunities.csv는 같은 경험의 관련 기회가 양쪽/제공만/미제공만/어느 쪽도 없음/판단 불가를 구분. 기회 차이를 반응 품질 차이로 해석하지 않음.',
           '- 양쪽 모두 같은 반복 평가에서 유효하고 관찰 턴 수가 같은 쌍에서, 지표별로 양쪽 모두 판단 가능한 동일 경험만 차이 집계. 후속 상담사 행동은 동일하게 통제되지 않았음.',
           '- 선택된 경험·관련 기회는 LLM 판단. 반복된 프로필은 독립 표본이 아니며, 내면 연결은 기록 제공의 인과 효과나 임상적 우수성의 증명이 아님.',
           f'- 부분 생성 대화: {sum(not d.get("generation_complete",True) for d in docs)}개. 미관측 뒷부분을 추정하지 않음.','',
           '| 상담사 / 내담자 | 조건 | 지표 | 평균 | 유효 대화 |','|---|---|---|---:|---:|']
    if spec:
        table=lines[lines.index('| 상담사 / 내담자 | 조건 | 지표 | 평균 | 유효 대화 |'):]
        lines=cfg['intro']+[f'- 대화 {len(docs)}개 · 평가 {len(tasks)-len(failures)}/{len(tasks)}건 처리.',f'- 검증 상태: {dict(Counter(a["quality"] for a in audits.values()))}', '']+table
    for s in summary:
        label,unit=METRICS[s['metric']];v=s['value'];value='N/A' if v is None else f'{v*100:.1f}%' if unit=='rate' else f'{v:.2f}'
        lines.append(f'| {s["counselor"]} / {s["client"]} | {s["branch"]} | {label} | {value} | {s["n_evaluable_dialogues"]}/{s["n_dialogues"]} |')
    for filename,title,_ in AXES:lines+=['',f'![{title}]({AXIS_DIR}/{filename}.png)']
    if failures:
        lines+=['','## 실패·미평가']+[f'- {f["task"]} ({f["kind"]}): {f["status"]} — {f["error"]}' for f in failures]
    combinations=draw_combinations(run,m['batches'],summary,points,AXES,METRICS,area)
    lines+=['','## 조합별 그림','']
    for filename,title in combinations:lines+=[f'![{title}]({COMBO_DIR}/{filename}.png)','']
    write_targets(run,m,docs,tasks)
    from graph_guides import write_guide
    write_guide(run,area,AXES,METRICS)
    lines+=['','[측정 목적·척도·가설 해석 안내](평가해석안내.md)']
    (run/'report.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    return len(failures)


def draw(folder,batches,summary,points):
    from graph_guides import add_guide,guide_index
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    from matplotlib.patches import Patch
    font=Path(__file__).resolve().parent.parent/'frontend/fonts/NanumGothic-Regular.ttf'
    font_manager.fontManager.addfont(str(font));plt.rcParams['font.family']=font_manager.FontProperties(fname=str(font)).get_name()
    plt.rcParams['axes.unicode_minus']=False
    ix={(s['batch'],s['branch'],s['metric']):s for s in summary}
    labels=[b['counselor']+' / '+b['client']+'\n'+b['id'] for b in batches]
    for filename,title,keys in AXES:
        fig,axes=plt.subplots(1,len(keys),figsize=(7*len(keys),max(5,1.0*len(batches)+2)),squeeze=False)
        for col,key in enumerate(keys):
            ax=axes[0,col];rate=METRICS[key][1]=='rate';factor=100 if rate else 1
            xmax=130 if rate else 8
            for bi,branch in enumerate(('provided','withheld')):
                color=('#2878B5','#E07A35')[bi]
                for i,b in enumerate(batches):
                    row=ix[b['id'],branch,key];v=row['value'];y=i+(bi-.5)*.32
                    if v is not None:
                        ax.barh(y,v*factor,height=.29,color=color,alpha=.8)
                        vs=[p['value']*factor for p in points if p['batch']==b['id'] and p['branch']==branch and p['metric']==key and p['value'] is not None]
                        ax.scatter(vs,[y]*len(vs),s=10,color=color,edgecolors='white',linewidths=.3,zorder=3)
                    text=('N/A' if v is None else f'{v*factor:.1f}'+('%' if rate else ''))+f' (n={row["n_evaluable_dialogues"]}/{row["n_dialogues"]})'
                    ax.text((v*factor if v is not None else 0)+xmax*.015,y,text,va='center',fontsize=8)
            ax.set_yticks(range(len(labels)),labels if col==0 else ['']*len(labels));ax.set_ylim(len(labels)-.5,-.5)
            ax.set_xlim(0,xmax);ax.set_title(METRICS[key][0]);ax.set_xlabel('대화별 비율의 평균 (%)' if rate else '대화당 경험 수')
            ax.grid(axis='x',alpha=.2)
        fig.suptitle(title,fontsize=16,y=.995)
        fig.legend(handles=[Patch(color='#2878B5',label='내면 제공'),Patch(color='#E07A35',label='내면 미제공')],loc='upper center',bbox_to_anchor=(.5,.974),ncol=2)
        bottom=add_guide(fig,2,[guide_index(filename)],'막대: 대화별 평균 | 점: 개별 대화 | n: 유효/전체 대화')
        fig.tight_layout(rect=(0,bottom,1,.94));fig.savefig(folder/(filename+'.png'),dpi=140);fig.savefig(folder/(filename+'.svg'));plt.close(fig)
