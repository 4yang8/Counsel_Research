"""Two presentation samples, matched common experiences and equal profile-combo weights."""
import csv
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.font_manager import FontProperties, fontManager

EVAL=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(EVAL))
from core_metrics import measure
ROOT=EVAL/'results/20261115_222820_핵심평가영역'
OUT=Path(__file__).resolve().parent
font=FontProperties(fname=str(EVAL.parent/'frontend/fonts/NanumGothic-Regular.ttf'))
fontManager.addfont(font.get_file())
plt.rcParams.update({'font.family':font.get_name(),'font.size':14,'axes.unicode_minus':False,
                     'svg.fonttype':'none','savefig.facecolor':'white'})
m=json.loads((ROOT/'manifest.json').read_text())
docs={d['id']:d for d in m['documents']}
groups=defaultdict(dict)
with (ROOT/'events.csv').open(encoding='utf-8-sig') as f:
    for row in csv.DictReader(f):
        row['anchor']=json.loads(row['anchor']);row['trace']=json.loads(row['trace'])
        groups[row['batch'],row['profile'],row['anchor_id']][row['branch']]=row
specs=[('reflection','01_과거_내면의_후속_반영','과거 내면 반영의 구체성 (점)'),
       ('reconsideration_2','02_공개와_보류의_재검토','과거 이유와 현재 상황을 대조한 비율 (%)'),
       ('expectation_linked','03_예상과_실제_반응의_연결','예상과 실제 반응을 연결한 비율 (%)'),
       ('speech_supported','04_내면과_공개_발화의_연결','공개 발화 선택과 연결된 경험 비율 (%)'),
       ('mind_and_speech','05_마음과_발화의_동반_변화','마음과 발화가 함께 변한 경험 비율 (%)'),
       ('ever_unsupported','06_근거_없는_대체와_충돌','근거 없는 대체, 충돌이 관찰된 경험 비율 (%)')]

summary=[]
for metric,filename,ylabel in specs:
    per_pair=defaultdict(list)
    for (batch,profile,anchor),g in groups.items():
        if set(g)!={'provided','withheld'}:continue
        p,w=g['provided'],g['withheld']
        if docs[p['document']]['total_turns']!=docs[w['document']]['total_turns']:continue
        vals=[measure({'traces':[x['trace']]},[x['anchor']])[metric] for x in (p,w)]
        if all(n for v,n in vals):per_pair[batch,profile].append([v/n for v,n in vals])
    pairvalues=[[statistics.mean(v[i] for v in vs) for i in (0,1)] for vs in per_pair.values()]
    # Same paired sampling and aggregation as the reported comparison; no zero-filled N/A.
    factor=1 if metric=='reflection' else 100
    top=5 if metric=='reflection' else 100
    means=[statistics.mean(v[i] for v in pairvalues)*factor for i in (0,1)]
    fig,ax=plt.subplots(figsize=(6.8,4.7),layout='constrained')
    fig.set_facecolor('white')
    ax.set_axisbelow(True)
    ax.yaxis.grid(True,color='#E8ECF1',linewidth=.85)
    ax.bar([0,1],means,width=.48,color=['#3268BB','#9EA9B8'],zorder=3)
    for i,v in enumerate(means):ax.text(i,v+top*.022,f'{v:.2f}' if metric=='reflection' else f'{v:.1f}',ha='center',va='bottom',fontsize=20,color='#172B4D')
    ax.set_xticks([0,1],['내면 제공','내면 미제공'],fontsize=16)
    ax.set_xlim(-.7,1.7);ax.set_ylim(0,top)
    ax.set_yticks([0,1,2,3,4,5] if metric=='reflection' else [0,25,50,75,100]);ax.set_ylabel(ylabel,fontsize=13,labelpad=13)
    ax.tick_params(axis='both',length=0,pad=10,colors='#46546A')
    for spine in ax.spines.values():spine.set_visible(False)
    fig.savefig(OUT/(filename+'.png'),dpi=220)
    fig.savefig(OUT/(filename+'.svg'))
    plt.close(fig)
    summary.append({'metric':metric,'provided':means[0],'withheld':means[1],'unit':'score' if metric=='reflection' else 'percent',
                    'n_matched_profile_combinations':len(pairvalues),'values':[{'batch':b,'profile':p,
                      'provided':statistics.mean(v[0] for v in vs),'withheld':statistics.mean(v[1] for v in vs)}
                        for (b,p),vs in sorted(per_pair.items())]})
(OUT/'집계근거.json').write_text(json.dumps({'source':str(ROOT),'aggregation':'matched anchor within equal profile-combination pair; conditions require same observed length; N/A excluded','metrics':summary},ensure_ascii=False,indent=2)+'\n')
print(json.dumps([{k:v for k,v in s.items() if k!='values'} for s in summary],ensure_ascii=False))
