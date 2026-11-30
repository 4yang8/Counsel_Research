"""Read the two stored blind ballots before decoding the presentation order."""
from collections import defaultdict
import json
from pathlib import Path

from area6_schema import DIMS, RUBRIC_VERSION
from result_store import safe
from area6_metrics import OUTCOMES, classify, summarize
from data import read
from result_store import task_state
from output_layout import write_targets
from report import csv_write


def plot(run, rows):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    font = Path(__file__).resolve().parents[1]/'frontend/fonts/NanumGothic-Regular.ttf'
    font_manager.fontManager.addfont(str(font))
    labels = {k:('공개' if kind=='area6_public_pair' else '내면')+' · '+v
              for kind,dims in DIMS.items() for k,v in dims.items()}
    colors = ['#15569b','#68a9df','#d3d6da','#e8c457','#f3aa86','#c0582b']
    folder = run/'figures_조합별'
    folder.mkdir(exist_ok=True)
    groups = defaultdict(list)
    for r in rows:
        groups[(r['level'],r['client'],r['counselor'])].append(r)
    with plt.rc_context({'font.family':font_manager.FontProperties(fname=str(font)).get_name()}):
        for (level,client,counselor), group in groups.items():
            group = sorted(group,key=lambda r:list(labels).index(r['dimension']))
            title = '전체' if level=='overall' else f'{client} × {counselor}'
            fig,ax = plt.subplots(figsize=(10,5.5))
            for i,row in enumerate(group):
                n,left = row['valid_pairs'],0
                if not n:
                    ax.text(1,i,'판정 없음',va='center')
                for (outcome,label),color in zip(OUTCOMES.items(),colors):
                    width = 100*row[outcome]/n if n else 0
                    ax.barh(i,width,left=left,color=color,label=label if i==0 else None)
                    left += width
            ax.set_yticks(range(len(group)),[labels[r['dimension']] for r in group])
            ax.invert_yaxis()
            ax.set(xlim=(0,100),xlabel='양순서 유효 판독 중 비율 (%)',title=title+' · 공개와 내면 대칭 비교')
            ax.legend(loc='upper center',bbox_to_anchor=(.5,-.12),ncol=3)
            fig.tight_layout()
            filename = '전체' if level=='overall' else safe(client)+'__'+safe(counselor)
            fig.savefig(folder/(filename+'.png'),dpi=135)
            plt.close(fig)


def generate(run):
    run = Path(run)
    m = read(run/'manifest.json')
    if m['rubric_version'] != RUBRIC_VERSION:
        raise ValueError('area6 rubric version mismatch')
    docs = {d['id']:d for d in m['documents']}
    pairs = {}
    tasks = []
    for t in m['tasks']:
        state = task_state(run,t)
        provided, withheld = (t['document'],t['peer']) if t['order']=='ab' else (t['peer'],t['document'])
        doc = docs[provided]
        base = {k:doc[k] for k in ('batch','client','counselor','profile')}
        for dim in DIMS[t['kind']]:
            key = (t['pair'],t['repeat'],dim)
            row = pairs.setdefault(key,dict(**base,pair=t['pair'],document=provided,peer=withheld,repeat=t['repeat'],dimension=dim))
            reading = state.get('result',{}).get('ratings',{}).get(dim) if state['status']=='completed' else None
            row[t['order']] = reading
            row[t['order']+'_status'] = ('valid' if reading else 'excluded_dimension') if state['status']=='completed' else state['status']
        tasks.append(dict(task=t['id'],status=state['status'],validation_quality=state.get('validation',{}).get('quality')))
    details,points,events = [],[],[]
    grouped = defaultdict(list)
    for row in pairs.values():
        ab,ba = row['ab'] or {},row['ba'] or {}
        outcome = classify(ab.get('winner'),ba.get('winner'))
        row['outcome'] = outcome
        for key in [('overall','','',row['dimension']),('combo',row['client'],row['counselor'],row['dimension'])]:
            grouped[key].append(row)
        details.append({**row,'ab_winner':ab.get('winner'),'ab_reason':ab.get('reason'),
                        'ba_winner':ba.get('winner'),'ba_reason':ba.get('reason'),
                        'ab':json.dumps(ab,ensure_ascii=False),'ba':json.dumps(ba,ensure_ascii=False)})
        metadata = {k:row[k] for k in ('batch','client','counselor','profile','document','repeat')}
        events.append(dict(**metadata,kind=row['dimension'],data=json.dumps(dict(ab=ab,ba=ba,outcome=outcome),ensure_ascii=False)))
        for category in OUTCOMES:
            points.append(dict(**metadata,metric=row['dimension'],branch=category,value=int(outcome==category) if outcome else None,
                               generation_complete=docs[row['document']]['generation_complete'] and
                               docs[row['peer']]['generation_complete']))
    summary = [dict(level=k[0],client=k[1],counselor=k[2],dimension=k[3],**summarize(v)) for k,v in sorted(grouped.items())]
    csv_write(run/'summary.csv',summary)
    csv_write(run/'pair_details.csv',details)
    csv_write(run/'dialogue_metrics.csv',points)
    csv_write(run/'events.csv',events)
    plot(run,summary)
    write_targets(run,m,m['documents'],tasks)
    lines = ['# 평가영역6 · 대칭 블라인드 페어 비교','',
             '같은 페어·차원·반복에서 두 순서 모두 유효해야 분모에 포함합니다. 약한 승은 한 순서에서만 승리하고 다른 순서는 무승부인 경우입니다. 순서 뒤집힘은 승패에서 제외하고 별도로 표시합니다.',
             '엄격 승률의 분모는 무승부와 뒤집힘을 포함한 모든 유효 판독 쌍입니다. summary.csv의 strict_decisive_provided_rate는 양쪽 일치 승패만 분모로 사용합니다.',
             'p는 일치 승패만 사용한 양측 정확 이항검정입니다. 반복이 있으면 같은 대화의 판독이 중복되므로 페어당 한 표로 계산한 p도 함께 확인하세요. 여러 차원의 p값은 다중비교 보정 전입니다.','',
             '| 조합 | 차원 | 유효 판독 쌍 | 제공 일치 승 | 미제공 일치 승 | 제공 약한 승 | 미제공 약한 승 | 순서 뒤집힘 | p | 페어당 1표 p |',
             '|---|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    labels = {k:v for dims in DIMS.values() for k,v in dims.items()}
    def fmt(v):
        return '—' if v is None else f'{v:.3g}'
    for r in summary:
        name = '전체' if r['level']=='overall' else r['client']+' × '+r['counselor']
        n = r['valid_pairs']
        vals = [f'{r[k]/n:.1%}' if n else '—' for k in ('consistent_provided','consistent_withheld','weak_provided','weak_withheld','order_flipped_tie')]
        lines.append('| '+' | '.join([name,labels[r['dimension']],str(n),*vals,fmt(r['sign_test_p_value']),fmt(r['unique_pair_sign_test_p_value'])])+' |')
    lines += ['','## 제외된 페어','']
    lines += [' · '.join(str(r[k]) for k in ('batch','client','counselor','profile','reason')) for r in m.get('skipped_pairs',[])] or ['없음']
    (run/'report.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    return sum(row['status']!='completed' for row in tasks)
