"""Descriptive, dialogue-level summaries. No clinical or causal score."""
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
import statistics

from data import read, write
from schema import validate, RUBRIC_VERSION
from result_store import documents, input_packet, task_state
from output_layout import AXIS_DIR, COMBO_DIR, write_targets
from combo_figures import draw_combinations

# label, units, interpretation. Events within a dialogue are not independent.
AXES = [
    ('01_내면과_발화의_불일치', '내면과 발화의 불일치', ['mismatch_count','mismatch_rate']),
    ('02_내담자의_마음_변화', '내담자의 마음 변화', ['mind_changes','changed_turn_rate']),
    ('03_상담사의_개입', '상담사의 개입', ['interventions','intervention_rate']),
    ('04_개입_이후_확인과_추가_탐색', '개입 이후 확인과 추가 탐색', ['same_turn_checks','later_initial_checks','further_checks']),
    ('05_과거_내면의_후속_반영', '과거 내면의 후속 반영', ['reflection','private_reflection']),
    ('06_마음_유지와_변화의_근거', '마음 유지와 변화의 근거', ['maintained_grounding','changed_grounding']),
]
METRICS = {
    'mismatch_count': ('불일치가 있는 내담자 턴 수','count','descriptive'),
    'mismatch_rate': ('불일치 턴 비율','rate','descriptive'),
    'mismatch_coverage': ('불일치 판단 가능 턴 비율','rate','coverage'),
    'mind_changes': ('서로 다른 마음 변화 사건 수','count','descriptive'),
    'changed_turn_rate': ('마음 변화가 확인된 턴 비율','rate','descriptive'),
    'interventions': ('개입이 있는 상담사 턴 수','count','descriptive'),
    'intervention_rate': ('개입 턴 비율','rate','descriptive'),
    'same_turn_checks': ('같은 발화 내 즉시 확인 턴 수','count','opportunity'),
    'later_initial_checks': ('이후 턴에서 최초 확인한 턴 수','count','opportunity'),
    'initial_checks': ('최초 반응 확인 턴 수','count','opportunity'),
    'further_checks': ('답변 이후 추가 탐색 턴 수','count','opportunity'),
    'checked_targets': ('확인한 서로 다른 개입·발언 수','count','opportunity'),
    'check_rate': ('확인·추가 탐색 턴 비율','rate','opportunity'),
    'reflection': ('전체 관련 장면의 과거 내면 반영','score','specificity'),
    'private_reflection': ('원래 내면에만 있던 경험의 반영','score','specificity'),
    'followup_count': ('과거 경험과 관련된 후속 연결 수','count','opportunity'),
    'reflection_coverage': ('후속 반영 점수 판단 가능 비율','rate','coverage'),
    'grounding': ('유지·변화의 근거 수준','score','specificity'),
    'maintained_grounding': ('마음 유지의 근거 수준','score','specificity'),
    'changed_grounding': ('마음 변화의 근거 수준','score','specificity'),
    'grounding_coverage': ('유지·변화 근거 판단 가능 비율','rate','coverage'),
}
for key,label in [('softened','완화 표현'),('withheld','표현 보류'),('opposite','반대 표현')]:
    METRICS['mismatch_'+key]=(label+' 턴 수','count','descriptive')
for key,label in [('softened','완화'),('strengthened','강화'),('reversed','반전'),('reinterpreted','재해석'),('mixed','복합')]:
    METRICS['change_'+key]=(label+' 변화 사건 수','count','descriptive')
for key,label in [('suggest','관점·조언'),('interpret','해석'),('task','행동·과제')]:
    METRICS['intervention_'+key]=(label+' 개입 턴 수','count','descriptive')
for key,label in [('public','이미 공개된 경험'),('partial','일부 공개된 경험'),('private','내면에만 있던 경험'),('undetermined','공개 범위 미상')]:
    METRICS['source_'+key]=(label+'의 후속 연결 수','count','descriptive')
# Histograms retain ordinal information; means alone can hide distinct patterns.
for axis in ('reflection','grounding'):
    for score in range(1,6):
        METRICS[f'{axis}_score_{score}']=(('후속 반영' if axis=='reflection' else '유지·변화 근거')+f' {score}점 비율','rate','distribution')

def csv_write(path, rows):
    rows = list(rows)
    with Path(path).open('w', encoding='utf-8-sig', newline='') as stream:
        if rows:
            w = csv.DictWriter(stream, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)


def measure(doc, public=None, private=None):
    """Values are dialogue-level (numerator, eligible denominator). Missing != zero."""
    out={}
    if public is not None:
        actions=public['counselor_actions'];n=len(actions)
        known=[a for a in actions if a['intervention']!='undetermined']
        interventions=[a for a in known if a['intervention']!='none']
        checks=[a for a in actions if a['check'] in ('initial','further')]
        check_known=[a for a in actions if a['check']!='undetermined']
        complete=int(n>0 and len(known)==n);checks_complete=int(n>0 and len(check_known)==n)
        out.update(interventions=(len(interventions),complete),intervention_rate=(len(interventions),len(known)),
                   check_rate=(len(checks),len(check_known)),
                   checked_targets=(len({a['target_turn'] for a in checks if a['target_turn'] is not None}),
                                    int(bool(checks_complete) and all(a['target_turn'] is not None for a in checks))))
        for name in ('suggest','interpret','task'):
            out['intervention_'+name]=(sum(a['intervention']==name for a in known),complete)
        initial=[a for a in checks if a['check']=='initial']
        located=int(bool(checks_complete) and all(a['target_turn'] is not None for a in initial))
        out['same_turn_checks']=(sum(a['target_turn']==a['turn'] for a in initial),located)
        out['later_initial_checks']=(sum(a['target_turn'] is not None and a['target_turn']<a['turn'] for a in initial),located)
        for name in ('initial','further'):
            out[name+'_checks']=(sum(a['check']==name for a in checks),checks_complete)
    if private is not None:
        hs=[h for h in private['hidden_reactions'] if h['turn']>=doc['fork_turn']]
        known=[h for h in hs if h['status']!='undetermined'];complete=int(bool(hs) and len(known)==len(hs))
        mismatch=[h for h in known if h['status']!='none']
        changes=private['mind_changes'];fs=private['followups']
        out.update(mismatch_count=(len(mismatch),complete),mismatch_rate=(len(mismatch),len(known)),
                   mismatch_coverage=(len(known),len(hs)),mind_changes=(len(changes),int(bool(hs))),
                   changed_turn_rate=(len({c['turn'] for c in changes}),len(hs)),followup_count=(len(fs),int(bool(hs))))
        for name in ('softened','withheld','opposite'):
            out['mismatch_'+name]=(sum(h['status']==name for h in known),complete)
        for name in ('softened','strengthened','reversed','reinterpreted','mixed'):
            out['change_'+name]=(sum(c['direction']==name for c in changes),int(bool(hs)))
        for name in ('public','partial','private','undetermined'):
            out['source_'+name]=(sum(f['source_visibility']==name for f in fs),int(bool(hs)))
        def scored(name,field,items):
            values=[f[field] for f in items if f[field] is not None]
            out[name]=(sum(values),len(values))
        scored('reflection','reflection_score',fs)
        scored('private_reflection','reflection_score',[f for f in fs if f['source_visibility']=='private'])
        scored('grounding','grounding_score',fs)
        for state in ('maintained','changed'):
            scored(state+'_grounding','grounding_score',[f for f in fs if f['dynamics']==state])
        for axis in ('reflection','grounding'):
            values=[f[axis+'_score'] for f in fs if f[axis+'_score'] is not None]
            out[axis+'_coverage']=(len(values),len(fs))
            for score in range(1,6):out[f'{axis}_score_{score}']=(values.count(score),len(values))
    return out


def draw_figures(figures, batches, summary, points, failures, partial_count, axes_spec=None, definitions=None, area=1):
    from graph_guides import add_guide,guide_index
    axes_spec=AXES if axes_spec is None else axes_spec
    definitions=METRICS if definitions is None else definitions
    import numpy as np
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    from matplotlib.patches import Patch
    font=Path(__file__).resolve().parent.parent/'frontend/fonts/NanumGothic-Regular.ttf'
    if not font.is_file(): raise RuntimeError('한글 그래프 폰트를 찾을 수 없습니다: '+str(font))
    font_manager.fontManager.addfont(str(font))
    plt.rcParams['font.family']=font_manager.FontProperties(fname=str(font)).get_name()
    plt.rcParams['axes.unicode_minus']=False
    labels=[b['counselor']+' / '+b['client']+'\n'+b['id'] for b in batches]
    index={(s['batch'],s['branch'],s['metric']):s for s in summary}
    for filename,title,metrics in axes_spec:
        fig,axes=plt.subplots(1,len(metrics),figsize=(7*len(metrics),max(5,1.1*len(batches)+2)),squeeze=False)
        for col,metric in enumerate(metrics):
            ax=axes[0,col];unit=definitions[metric][1];factor=100 if unit=='rate' else 1
            xmax=105 if unit=='rate' else 5.5 if unit=='score' else 2.2 if unit=='score2' else max([p['value'] or 0 for p in points if p['metric']==metric]+[s['value'] or 0 for s in summary if s['metric']==metric]+[1])*1.2
            for bi,branch in enumerate(('provided','withheld')):
                color=('#2878B5','#E07A35')[bi]
                for i,b in enumerate(batches):
                    y=i+(bi-.5)*.32;s=index[(b['id'],branch,metric)];v=s['value']
                    text='평가 불가' if v is None else f'{v*factor:.1f}'+('%' if unit=='rate' else '')
                    text+=f'  (n={s["n_evaluable_dialogues"]}/{s["n_dialogues"]})'
                    if v is not None:
                        ax.barh(y,v*factor,height=.29,color=color,alpha=.8)
                        vs=[p['value']*factor for p in points if p['batch']==b['id'] and p['branch']==branch and p['metric']==metric and p['value'] is not None]
                        jitter=np.linspace(-.09,.09,len(vs))
                        ax.scatter(vs,y+jitter,s=9,color=color,edgecolors='white',linewidths=.3,zorder=3)
                    ax.text((v*factor if v is not None else 0)+xmax*.015,y,text,va='center',fontsize=8)
            ax.set_yticks(range(len(labels)),labels if col==0 else ['']*len(labels));ax.set_ylim(len(labels)-.5,-.5)
            ax.set_xlim(0,xmax*1.3);ax.set_title(definitions[metric][0],fontsize=12,pad=12)
            ax.set_xlabel({'rate':'대화별 비율의 평균 (%)','count':('대화별 경험당 평균 횟수·연속 턴' if area==3 else '대화당 평균 횟수'),'score':'대화별 평균 점수 (1~5)','score2':'대화별 연결 수준 평균 (0~2)','turns':'평균 턴 간격 (발생 사례만)'}[unit])
            if unit=='score':ax.set_xticks(range(1,6))
            if unit=='score2':ax.set_xticks(range(3))
            ax.grid(axis='x',alpha=.2)
        suffix=(' · 평가 미완료' if failures else '')+(' · 부분 대화 포함' if partial_count else '')
        fig.suptitle(title+suffix,fontsize=16,y=.995)
        fig.legend(handles=[Patch(color='#2878B5',label='내면 제공'),Patch(color='#E07A35',label='내면 미제공')],loc='upper center',bbox_to_anchor=(.5,.974),ncol=2)
        bottom=add_guide(fig,area,[guide_index(filename)],'막대: 대화별 평균 | 점: 개별 대화 | n: 유효/전체 대화')
        fig.tight_layout(rect=(0,bottom,1,.94))
        fig.savefig(figures/(filename+'.png'),dpi=140);fig.savefig(figures/(filename+'.svg'));plt.close(fig)

def generate(run):
    import numpy as np
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    run = Path(run)
    manifest = read(run/'manifest.json')
    if manifest.get('config',{}).get('evaluation_area') == 'area_final':
        from area_final_report import generate as generate_area_final
        return generate_area_final(run)
    if manifest.get('config',{}).get('evaluation_area') == 6:
        from area6_report import generate as generate_pairs
        return generate_pairs(run)
    if manifest.get('config',{}).get('evaluation_area') == 5:
        from area5_report import generate as generate_area5
        return generate_area5(run)
    if manifest.get('config',{}).get('evaluation_area') in ('scope','scope_strict'):
        from scope_report import generate as generate_scope
        return generate_scope(run)
    if manifest.get('config',{}).get('evaluation_area') in ('real','real_strict'):
        from real_report import generate as generate_real
        return generate_real(run)
    if manifest.get('config',{}).get('evaluation_area',1)==4:
        from core_report import generate as generate_core
        return generate_core(run)
    if manifest.get('config',{}).get('evaluation_area',1)==3:
        from area3_report import generate as area3_generate
        return area3_generate(run)
    if manifest.get('config',{}).get('evaluation_area',1)==2:
        from area2_report import generate as area2_generate
        return area2_generate(run)
    if manifest.get('rubric_version') != RUBRIC_VERSION:
        raise ValueError('평가 기준이 다른 결과입니다. 기존 결과는 보존하고 새 평가를 시작하세요.')
    docs = documents(run, manifest)
    by_id = {d['id']:d for d in docs}
    judged, failures, events, task_rows = {}, [], [], []
    for task in manifest['tasks']:
        status = task_state(run, task)
        state = status.get('status','pending')
        error = status.get('error','')
        if state=='completed':
            try:
                packet = input_packet(run, task)
                result = validate(status['result'],packet,task['kind'])
                judged[(task['document'],task['repeat'],task['kind'])]=result
                for name in ('counselor_actions','hidden_reactions','mind_changes','followups'):
                    for item in result.get(name,[]):
                        events.append({'document':task['document'],'repeat':task['repeat'],'kind':name,'data':json.dumps(item,ensure_ascii=False)})
            except Exception as exc:
                state, error = 'invalid', str(exc)
        if state!='completed':
            failures.append({'task':task['id'],'status':state,'error':error})
        task_rows.append({'task':task['id'],'document':task['document'],'kind':task['kind'],'repeat':task['repeat'],
                          'status':state,'elapsed_seconds':status.get('elapsed_seconds'),
                          'usage':json.dumps(status.get('usage'),ensure_ascii=False),'error':error})
    rows = []
    for doc in docs:
        samples = []
        for repeat in range(manifest['config']['repeats']):
            pub=judged.get((doc['id'],repeat,'public'));priv=judged.get((doc['id'],repeat,'private'))
            samples.append((repeat,measure(doc,pub,priv)))
        for repeat, metrics in samples:
            for metric,(num,den) in metrics.items():
                rows.append({'document':doc['id'],'batch':doc['batch'],'counselor':doc['counselor'],'client':doc['client'],
                             'branch':doc['branch'],'profile':doc['profile'],'repeat':repeat,'metric':metric,
                             'numerator':num,'denominator':den,'value':num/den if den else None})
    # First average repeated judgments of one dialogue; then average dialogues.
    per_doc=defaultdict(list)
    for row in rows:
        per_doc[(row['document'],row['metric'])].append(row)
    points=[]
    for (did,metric), rs in per_doc.items():
        values=[r['value'] for r in rs if r['value'] is not None]
        d=by_id[did]
        points.append({'document':did,'batch':d['batch'],'counselor':d['counselor'],'client':d['client'],'branch':d['branch'],
                       'profile':d['profile'],'observed_client_turns':d['total_turns'],'observed_counselor_turns':d.get('observed_counselor_turns',d['total_turns']),
                       'planned_turns':d.get('planned_turns',d['total_turns']),'generation_complete':d.get('generation_complete',True),'metric':metric,'value':statistics.mean(values) if values else None,
                       'n_ratings':len(rs),'n_evaluable_ratings':len(values),
                       'numerator':sum(r['numerator'] for r in rs if r['denominator']),
                       'denominator':sum(r['denominator'] for r in rs)})
    grouped=defaultdict(list)
    for p in points:
        grouped[(p['batch'],p['counselor'],p['client'],p['branch'],p['metric'])].append(p)
    summary=[]
    # Include absent metrics as NA, never as zero.
    for batch in manifest['batches']:
        for branch in ('provided','withheld'):
            n_expected=sum(d['batch']==batch['id'] and d['branch']==branch for d in docs)
            for metric in METRICS:
                key=(batch['id'],batch['counselor'],batch['client'],branch,metric)
                ps=grouped.get(key,[]);vs=[p['value'] for p in ps if p['value'] is not None]
                num=sum(p['numerator'] for p in ps);den=sum(p['denominator'] for p in ps)
                summary.append(dict(zip(('batch','counselor','client','branch','metric'),key),
                                    value=statistics.mean(vs) if vs else None, median=statistics.median(vs) if vs else None,
                                    n_dialogues=n_expected,n_evaluable_dialogues=len(vs),
                                    n_ratings=sum(p['n_ratings'] for p in ps),numerator=num,denominator=den,
                                    pooled_value=num/den if den else None,units=METRICS[metric][1]))
    differences=[]
    for batch in manifest['batches']:
        for metric in METRICS:
            matched=defaultdict(dict)
            for p in points:
                if p['batch']==batch['id'] and p['metric']==metric and p['value'] is not None:
                    matched[p['profile']][p['branch']]=p
            pairs=[v for v in matched.values() if set(v)=={'provided','withheld'}]
            same_length=[v for v in pairs if
                         (v['provided']['observed_client_turns'],v['provided']['observed_counselor_turns']) ==
                         (v['withheld']['observed_client_turns'],v['withheld']['observed_counselor_turns'])]
            ds=[v['provided']['value']-v['withheld']['value'] for v in same_length]
            differences.append({'batch':batch['id'],'counselor':batch['counselor'],'client':batch['client'],'metric':metric,
                                'n_pairs':len(ds),'n_unequal_length_pairs':len(pairs)-len(same_length),'provided_minus_withheld':statistics.mean(ds) if ds else None})
    csv_write(run/'metrics.csv',summary);csv_write(run/'dialogue_metrics.csv',points)
    csv_write(run/'ratings.csv',rows);csv_write(run/'events.csv',events);csv_write(run/'tasks.csv',task_rows)
    csv_write(run/'paired_differences.csv',differences)
    observation=[{'document':d['id'],'batch':d['batch'],'profile':d['profile'],'branch':d['branch'],
                  'observed_client_turns':d['total_turns'],
                  'observed_counselor_turns':d.get('observed_counselor_turns',d['total_turns']),
                  'planned_turns':d.get('planned_turns',d['total_turns']),
                  'generation_complete':d.get('generation_complete',True)} for d in docs]
    skipped=[dict(x,batch=b['id']) for b in manifest['batches'] for x in b.get('skipped_dialogues',[])]
    partial_count=sum(not x['generation_complete'] for x in observation)
    write(run/'summary.json',{'rubric_version':RUBRIC_VERSION,'observations':observation,'skipped_dialogues':skipped,'metrics':summary,'paired_differences':differences,'incomplete_tasks':failures,
                             'definitions':METRICS,'complete':not failures})
    figures=run/AXIS_DIR;figures.mkdir(exist_ok=True)
    draw_figures(figures,manifest['batches'],summary,points,failures,partial_count)
    lines=['# 상담 대화 평가 결과','',f'- 상태: {"완료" if not failures else "미완료 — 실패/미평가를 0점으로 처리하지 않음"}',
           f'- 평가 설정: `{manifest["config"].get("agent","codex")}` / `{manifest["config"]["model"]}`, effort `{manifest["config"]["effort"]}`, 반복 {manifest["config"]["repeats"]}',
           f'- 평가 작업: {len(task_rows)-len(failures)}/{len(task_rows)} 유효. 대화 {len(docs)}개.',
           '- 범위: 내담자 n턴부터, 상담사 n+1턴부터. n턴 상담사 발언은 공통 생성이므로 비교 집계에서 제외.',
           '- 막대는 대화별 값의 평균, 점은 대화별 값. 반복 평가는 먼저 대화 안에서 평균. N/A는 부재/미평가이며 0점 아님.',
           '- 불일치와 변화 횟수는 분기 이후만 집계. 공통 내면은 후속 반영의 출발점으로 사용할 수 있으나 독립 표본으로 보지 않음.',
           '- 1~5점은 대화 품질이 아니라 구체적 연결의 수준. 관련 기회 없음/자료 부족은 N/A. 내면에만 있었음은 프로필에서 추론 불가능함을 뜻하지 않음.',
           '- 모든 비율의 유효 대화 수와 사건 분자/분모는 metrics.csv에 있음. 반복 수>1이면 사건 분모에는 반복 판정이 포함됨.',
           '- 하나의 종합점수나 유의성 주장은 만들지 않음. 다른 배치의 생성 시점/프롬프트/프로필 차이는 버전 효과와 혼재할 수 있음.','',
           '| 상담사 / 내담자 | 배치 | 프로필 수 | 턴 / 분기 |','|---|---|---:|---|']
    for b in manifest['batches']:
        lines.append(f'| {b["counselor"]} / {b["client"]} | {b["id"]} | {len(b["profiles"])} | {b["turns"]} / {b["fork_turn"]} |')
    if partial_count or skipped:
        lines+=['',f'**생성 자료 범위:** 부분 대화 {partial_count}개 포함, 읽을 수 없거나 분기 후 답변이 없는 대화 {len(skipped)}개 제외.',
                '실행 시작 시 확정된 내용만 평가한다. 짧은 관찰 범위에서 문제가 없다는 것은 전체 대화의 우수성을 뜻하지 않는다.',
                '제공/미제공의 실제 관찰 길이가 다른 쌍은 paired_differences.csv에서 제외한다. 조건별 평균에는 포함되므로 길이 차이에 주의한다.',
                '', '| 배치 | 프로필 / 조건 | 내담자 턴 | 상담사 턴 | 계획 턴 |', '|---|---|---:|---:|---:|']
        for o in observation:
            if not o['generation_complete']:
                lines.append(f'| {o["batch"]} | {o["profile"]} / {o["branch"]} | {o["observed_client_turns"]} | {o["observed_counselor_turns"]} | {o["planned_turns"]} |')
        if skipped:
            lines+=['','### 생성 자료 제외 사유','']+[f'- {x["batch"]} / {x["profile"]} / {x["branch"]}: {x["reason"]}' for x in skipped]
    if len({(b['turns'],b['fork_turn']) for b in manifest['batches']})>1:
        lines+=['','**비교 범위 차이:** 배치별 턴 수 또는 분기 시점이 다르다. 횟수 차이를 버전 성능 차이로 직접 해석하지 말 것.']
    if len({json.dumps(b['profile_hashes'],sort_keys=True) for b in manifest['batches']})>1:
        lines+=['','**프로필 구성 차이:** 배치별 프로필 목록/내용이 다르다. 동일 구성으로 제한한 후 비교할 것.']
    lines+=['','## 지표별 결과','', '| 버전 / 조건 | 지표 | 평균 | 유효 대화 |','|---|---|---:|---:|']
    for s in summary:
        value='N/A' if s['value'] is None else f'{s["value"]*100:.1f}%' if s['units']=='rate' else f'{s["value"]:.2f}'
        lines.append(f'| {s["counselor"]} / {s["client"]} / {s["branch"]} | {METRICS[s["metric"]][0]} | {value} | {s["n_evaluable_dialogues"]}/{s["n_dialogues"]} |')
    lines+=['','## 평가축별 그림','']
    for filename,title,_ in AXES: lines += [f'![{title}]({AXIS_DIR}/{filename}.png)','']
    lines += [
            '## 검토할 제한','', '실험 상황의 발생이나 공개 빈도 자체를 품질로 간주하지 않는다. LLM 판정도 독립적인 임상 정답이 아니다.',
            '동일 프로필의 반복/분기는 독립 표본이 아니다. paired_differences.csv는 같은 배치·프로필에서 두 조건 모두 평가 가능하고 실제 관찰 길이가 같은 경우만 비교한다.',
            '평가가 없는 경우 횟수나 점수를 추정하지 않는다. 평가 근거와 결과는 events.csv 및 조합별 대화 JSON에 보존된다. 기존 형식은 judgments/를 참조한다.']
    if failures:
        lines+=['','### 미완료 작업','']+[f'- {f["task"]}: {f["status"]} — {f["error"]}' for f in failures]
    combinations=draw_combinations(run,manifest['batches'],summary,points,AXES,METRICS,1)
    lines+=['','## 조합별 그림','']
    for filename,title in combinations:lines+=[f'![{title}]({COMBO_DIR}/{filename}.png)','']
    write_targets(run,manifest,docs,task_rows)
    from graph_guides import write_guide
    write_guide(run,1,AXES,METRICS)
    lines+=['','[측정 목적·척도·가설 해석 안내](평가해석안내.md)']
    (run/'report.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    return len(failures)
