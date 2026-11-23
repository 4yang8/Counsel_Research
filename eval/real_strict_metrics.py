"""Refine observable baseline uptake level 2, keeping the original metrics."""
from real_metrics import METRICS as BASE_METRICS, AXES as BASE_AXES, GUIDES as BASE_GUIDES
from real_schema import FOLLOWTHROUGH

METRICS = dict(BASE_METRICS)
for key, label in FOLLOWTHROUGH.items():
    METRICS['followthrough_'+key] = (label+' 비율', 'rate', '세부 판정이 유효한 상담사 반응 반영 2점 중 비율')
METRICS['followthrough_coverage'] = ('2점 세부 판정 유효 비율', 'rate', '기존 유효 2점 행 중 세부 판정이 있는 비율')
AXES = [*BASE_AXES, ('08_구체적_확인과_진행_조정','구체적 확인과 실제 진행 조정',
                      ['followthrough_'+k for k in (*FOLLOWTHROUGH, 'coverage')])]
GUIDES = [*BASE_GUIDES, ('내담자의 조건을 상담사가 구체적으로 확인했는지, 다음 진행을 실제로 바꿨는지 살핀다.',
                         '세 범주는 세부 판정이 유효한 2점 반응 중 비율. 유효 비율의 분모는 기존 2점 반응.',
                         '조정과 확인은 우열 관계가 없다. 같은 조건에 어떤 후속 행동이 이어졌는지 근거를 확인한다.')]


def measure(result):
    eligible = [r for r in result['counselor_uptake'] if r['_valid'] and r['status']=='scored' and r['score']==2]
    labels = [r['followthrough'] for r in eligible if r['followthrough'] is not None]
    return {'followthrough_coverage': (len(labels), len(eligible)),
            **{'followthrough_'+k:(labels.count(k),len(labels)) for k in FOLLOWTHROUGH}}
