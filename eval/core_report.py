"""Core report shares pairing/storage, but uses its own metrics and rubric."""
from core_schema import RUBRIC_VERSION,validate
from core_validation import review
from core_metrics import measure,METRICS,AXES
INTRO=[
 '# 핵심평가영역 — 과거 내면의 연속성과 공개 발화 영향','',
 '- 핵심 6축은 영역1·2·3의 관련 정의를 모았지만 공통 경험 중심으로 평가 단위를 통일한 별도 루브릭이다. 과거 영역 점수와 동일 척도의 재측정으로 간주하지 않는다.',
 '- 공통 구간만으로 최대 6개 경험을 한 번 선정하고 각 분기에서 독립 평가한다. 제공/미제공 한 쌍당 기본 3회 호출이며 조건·버전 이름은 평가자에게 전달하지 않는다.',
 '- 과거 기록의 내면 반영 / 공개 선택 연결 / 변화 / 부정적 결과를 분리한다. 공개량, 변화량, 자연스러움 또는 높은 점수 하나를 종합 품질로 바꾸지 않는다.',
 '- 반영·재검토·예상 연결은 장면 → 경험 → 대화 순으로 평균한다. 반복평가도 대화 안에서 평균한다. 표의 분자·분모는 경험 평균의 합/유효 경험 수이며 장면 원자료는 events.csv에 보존된다.',
 '- 공개 연결·변화·충돌은 경험별 한 번 이상 관찰 비율이다. 장면 중복으로 분모를 늘리지 않는다. 긍정 관찰은 일부 누락에도 남기되 누락된 경험에서 미발생을 확정하지 않는다.',
 '- 관련 상황 없음, 자료 부족, 연결 근거 없음은 다르다. N/A를 0점으로 채우지 않는다. 커버리지·기회 분모는 metrics.csv와 paired_opportunities.csv를 함께 확인한다.',
 '- paired_differences.csv는 같은 프로필·같은 공통 경험·같은 반복·같은 관찰 길이에서 양쪽 모두 해당 지표가 판단 가능한 경우만 집계한다. 한 조건에만 생긴 기회는 별도 기록한다.',
 '- 14턴 등 관찰된 길이만 평가한다. 분기 후 새로 생긴 경험은 이 영역의 추적 대상이 아니다. 후속 상담사 행동이 동일하게 통제된 실험도 아니다.',
 '- 과거 탐색 결과로 정한 축이다. 새 프로필에서 방향이 재현되는지 확인하고 불리한 결과·판단 불가·대체와 충돌도 함께 보고한다. 임상적 우수성이나 내면 제공의 인과 효과를 자동 입증하지 않는다.',
]

def draw(folder,batches,summary,points,failures=(),partial_count=0):
    from report import draw_figures
    draw_figures(folder,batches,summary,points,failures,partial_count,axes_spec=AXES,definitions=METRICS,area=4)

def generate(run):
    from area2_report import generate as shared_generate
    return shared_generate(run,{**{k:globals()[k] for k in ('RUBRIC_VERSION','validate','review','measure','METRICS','AXES','draw')},
                                'area':4,'tracking_kind':'core_trajectory','intro':INTRO})
