"""Public scene counts shown as paired pies, with one sheet per question or version pair."""
from collections import defaultdict
from itertools import groupby
from pathlib import Path
import re
import textwrap

import matplotlib
from matplotlib import font_manager
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.patches import Circle, Rectangle, Wedge

from output_layout import AXIS_DIR, COMBO_DIR
from scope_analysis import TYPES
from scope_report import STRICT_AXES as AXES

# group, axis, observation window, title, question printed on both views
PANELS = [
    ('등장 빈도','occurrence','all','등장 대화 비율','평가한 대화 중 이 유형이 한 번이라도 등장한 대화는 얼마나 되나요?'),
    ('등장 빈도','frequency','all','대화당 등장 횟수','한 대화에서 이 유형의 서로 다른 사안이 몇 번 등장했나요?'),
    ('등장 빈도','occurrence','common_once','공통 구간에서 등장','두 분기가 갈라지기 전에 이 유형이 등장한 대화는 얼마나 되나요?'),
    ('등장 빈도','occurrence','post_new','분기 후 새로 등장','분기 이후 이 유형의 새로운 사안이 시작된 대화는 얼마나 되나요?'),
    ('개시 주체','initiator','all','장면을 연 주체','이 사안을 논의 대상으로 처음 꺼낸 사람은 누구인가요?'),
    ('개시 주체','initiator','common_once','공통 장면을 연 주체','분기 전 공통 대화에서 이 사안을 처음 꺼낸 사람은 누구인가요?'),
    ('단계 진행','early','all','초반 도달률','시작된 장면 중 내담자의 첫 반응이나 구체적인 쟁점이 드러난 비율은 얼마인가요?'),
    ('단계 진행','middle','all','중반 도달률','시작된 장면 중 조건을 조율하거나 해석을 고치는 등 쟁점을 함께 다룬 비율은 얼마인가요?'),
    ('단계 진행','late','all','후반 도달률','시작된 장면 중 협의한 범위에 대한 수용·유보나 수정된 해석에 대한 반응까지 관찰된 비율은 얼마인가요?'),
    ('단계 진행','late','shared_origin','공통에서 열린 장면의 후반 도달','분기 전에 열린 장면 중 각 대화에서 후반까지 관찰된 비율은 얼마인가요? 공통 구간에서 이미 도달한 경우도 포함합니다.'),
    ('마무리와 복귀','ending','all','마지막 상태','마지막으로 관찰했을 때 이 사안이 반영·보류되었나요, 다른 주제로 넘어갔나요, 아직 진행 중이었나요?'),
    ('마무리와 복귀','return','all','같은 사안 복귀율','시작된 장면 중 다른 사안으로 옮겨 갔다가 같은 사안으로 돌아온 비율은 얼마인가요?'),
]
STRICT_PANEL = ('단계 진행','strict_late','all','후반 장면의 구체적 연결','후반에 도달한 장면 중 한 사람의 구체적 조건이나 정정에 상대가 어떻게 응답했는지 확인되나요?')
COLORS = {'confirmed':'#197589','unconfirmed':'#80659d','not_observable':'#b8c1c8','uncertain':'#c47b35','yes':'#197589','no':'#d9e2e6','zero':'#d9e2e6','one':'#74aeab','two':'#39719c','many':'#63487f',
          'counselor':'#39719c','client':'#c47b35','unclear':'#b8c1c8','applied':'#197589','deferred':'#c47b35',
          'shifted':'#80659d','ongoing':'#7b9a71'}
INK, MUTED, LINE = '#183746','#486572','#d2dce0'
LEFT, COL, MARGIN = 3.85, 2.95, .25
WIDTH = LEFT + COL*len(TYPES) + MARGIN


def filename(name):
    return re.sub(r'[^\w-]+','_',name)+'.png'


def denominator(axis):
    if axis == 'strict_late': return '기존 후반에 도달한 해당 유형 장면'
    return '해당 유형을 평가한 전체 대화' if axis in ('occurrence','frequency') else '해당 유형으로 시작된 장면'


def row_height(axis,combo):
    if not combo:
        return 1.04 if axis in ('ending','strict_late') else .88
    return 1.66 if axis in ('ending','frequency','initiator','strict_late') else 1.39


def label(ax,x,y,text,size=10,color=INK,**kwargs):
    ax.text(x,y,text,fontsize=size,color=color,va='center',**kwargs)


def key(ax,x,y,category,text):
    ax.add_patch(Circle((x+.045,y),.042,color=COLORS[category]))
    label(ax,x+.13,y,text,8.5)


def pie(ax,x,y,values):
    total=sum(values.values())
    if not total:
        label(ax,x+COL/4,y,'—  분모 없음',9,MUTED,ha='center')
        return
    cx=x+.29
    angle=-90
    for k,n in values.items():
        if n:
            end=angle+360*n/total
            ax.add_patch(Wedge((cx,y),.235,angle,end,width=.125,facecolor=COLORS[k],edgecolor='white',lw=.45))
            angle=end
    if 'yes' in values:
        n=values['yes']
        label(ax,x+.61,y-.10,f'{100*n/total:.0f}%',12,weight='bold')
        label(ax,x+.61,y+.125,f'{n}/{total}',9,MUTED)
    else:
        for i,(cat,n) in enumerate(values.items()):
            yy=y+(i-(len(values)-1)/2)*.163
            key(ax,x+.59,yy,cat,f'{n}/{total} · {100*n/total:.0f}%')


def sheet(path,title,subtitle,groups,index,combo=False):
    """One data-coordinate unit equals one inch, also for the pie radii."""
    header=1.95
    strip=.32
    bottom=.42
    height=header+sum(strip+sum(row_height(p[1],combo) for _,p in rows) for _,rows in groups)+bottom
    fig=Figure(figsize=(WIDTH,height),facecolor='white')
    FigureCanvasAgg(fig)
    ax=fig.add_axes([0,0,1,1],xlim=(0,WIDTH),ylim=(height,0),aspect='equal')
    ax.axis('off')
    label(ax,MARGIN,.33,title,22,weight='bold')
    label(ax,MARGIN,.74,subtitle,12)
    sample=groups[0][1][0][1]
    if combo:
        label(ax,MARGIN,1.1,'왼쪽은 내면 제공, 오른쪽은 미제공이며 공통 구간은 원 하나로 표시합니다. 등장률·등장 횟수의 분모는 대화 수, 단계는 해당 유형 장면 수입니다. 후반 연결은 후반 도달 장면만 셉니다.',10,MUTED)
    else:
        axis=sample[1]
        label(ax,MARGIN,1.1,'분모  ·  '+denominator(axis),10,MUTED)
        x=4.15
        for cat,text in AXES[axis][1].items():
            key(ax,x,1.1,cat,text)
            x+=max(.95,.23+.16*len(text))
    ax.add_patch(Rectangle((0,1.35),WIDTH,.60,color='#edf3f4'))
    label(ax,MARGIN,1.64,'평가 항목' if combo else '상담사 / 내담자 버전',11,weight='bold')
    for i,text in enumerate(TYPES.values()):
        x=LEFT+COL*i
        label(ax,x+COL/2,1.51,text,12,ha='center',weight='bold')
        if not combo and sample[2]=='common_once':
            label(ax,x+COL/2,1.79,'공통',9,MUTED,ha='center')
        else:
            for offset,branch in [(1,'제공'),(3,'미제공')]:
                label(ax,x+COL*offset/4,1.79,branch,9,MUTED,ha='center')
    y=header
    for group,rows in groups:
        ax.add_patch(Rectangle((0,y),WIDTH,strip,color='#dce9ed',lw=0))
        label(ax,MARGIN,y+strip/2,group,10,weight='bold')
        y+=strip
        for b,panel in rows:
            _,axis,window,panel_title,question=panel
            cats=AXES[axis][1]
            h=row_height(axis,combo)
            if combo:
                label(ax,MARGIN,y+.20,panel_title,12,weight='bold')
                lines=textwrap.wrap(question,width=25)
                for j,line in enumerate(lines):
                    label(ax,MARGIN,y+.44+.17*j,line,9)
                # Put the categorical key next to the question, once per row.
                kstart=max(y+.49+.17*len(lines),y+h-(.48 if len(cats)>2 else .24))
                for j,(cat,text) in enumerate(cats.items()):
                    key(ax,MARGIN+(j%2)*1.72,kstart+(j//2)*.17,cat,text)
            else:
                label(ax,MARGIN,y+h*.43,b['client'],13,weight='bold')
                label(ax,MARGIN,y+h*.70,b['id'],8.5,MUTED)
            for i,kind in enumerate(TYPES):
                x=LEFT+i*COL
                ax.plot([x,x],[y,y+h],color=LINE,lw=.6)
                shared=window=='common_once'
                branches=('shared',) if shared else ('provided','withheld')
                for j,branch in enumerate(branches):
                    xx=x+(COL/4 if shared else j*COL/2)
                    vals={k:index[b['id'],branch,window,kind,axis,k] for k in cats}
                    if shared and combo:
                        label(ax,x+COL/2,y+.18,'공통',8.5,MUTED,ha='center')
                    pie(ax,xx,y+h/2,vals)
            y+=h
            ax.plot([MARGIN,WIDTH-MARGIN],[y,y],color=LINE,lw=.65)
    label(ax,MARGIN,y+.22,'건수/분모와 반올림한 백분율을 표시합니다.   — = 평가할 대화 또는 장면이 없음.   후반 도달에는 명시적인 보류·거절도 포함될 수 있습니다.',9,MUTED)
    fig.savefig(path,dpi=135)
    fig.clear()


def draw(run,batches,metrics):
    index={(r['batch'],r['branch'],r['window'],r['kind'],r['axis'],r['category']):r['count'] for r in metrics}
    font=Path(__file__).resolve().parents[1]/'frontend/fonts/NanumGothic-Regular.ttf'
    font_manager.fontManager.addfont(str(font))
    order=sorted(batches,key=lambda b:(b['counselor'],b['client'],b['id']))
    families={c:list(bs) for c,bs in groupby(order,key=lambda b:b['counselor'])}
    pairs=defaultdict(list)
    for b in order:
        pairs[b['client'],b['counselor']].append(b)
    panels = [*PANELS, STRICT_PANEL] if any(r['axis']=='strict_late' for r in metrics) else PANELS
    paths=[]
    for folder in (AXIS_DIR,COMBO_DIR):
        (run/folder).mkdir(exist_ok=True)
    with matplotlib.rc_context({'font.family':font_manager.FontProperties(fname=str(font)).get_name()}):
        for panel in panels:
            _,_,_,title,question=panel
            path=run/AXIS_DIR/filename(title)
            groups=[('상담사  '+c,[(b,panel) for b in bs]) for c,bs in families.items()]
            sheet(path,title,question,groups,index)
            paths.append(path)
        for (client,counselor),bs in pairs.items():
            path=run/COMBO_DIR/filename(client+'__'+counselor)
            groups=[]
            for b in bs:
                for section,section_panels in groupby(panels,key=lambda p:p[0]):
                    heading=b['id']+'  ·  '+section if len(bs)>1 else section
                    groups.append((heading,[(b,panel) for panel in section_panels]))
            sheet(path,client+'   ×   '+counselor,'내담자와 상담사의 이 조합에서 어떤 장면이 열리고, 어디까지 이어졌나요?',groups,index,combo=True)
            paths.append(path)
    return paths
