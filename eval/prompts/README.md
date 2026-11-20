# 평가 프롬프트 목록

실행 영역은 `eval/config.json`의 `evaluation_area` 또는 `--evaluation-area 1|2|3|4|real (또는 core)`으로 선택한다. 각 영역의 common.md와 해당 작업 파일을 결합한다. 판정 JSON 구조는 `schema.py`, `area2_schema.py`, `area3_schema.py`, `core_schema.py`에 정의돼 있다.

| 폴더 | 파일 | 입력·역할 |
|---|---|---|
| area1 | common.md | 기존 6축의 공통 원칙 |
| area1 | public.md | 공개 대화: 상담사 개입·반응 확인·추가 탐색 |
| area1 | private.md | 내면+공개: 불일치·마음 변화·과거 경험 반영·변화 근거 |
| area2 | common.md | 경험 추적의 공통 원칙 |
| area2 | anchors.md | 분기 전 공통 경험 고정 |
| area2 | trajectory.md | 조건별 관련 기회·경험 상태·공개 연결·마음/발화 동반 변화 |
| area3 | common.md | 시간적 전개와 선택의 공통 원칙 |
| area3 | seeds.md | 분기 전 사건별 경험·공개 상태·예상 고정 |
| area3 | process.md | 공통/새 경험의 축 1·2·5·6·7·8·9·10 추적 |
| area3 | counselor.md | 공개 대화만으로 축3 상담사 행동·전환 판정 |
| area3 | traits.md | 실제 선택 특성+내면+공개 대화로 축4 반영 정도 판정 |

| core | common.md | 핵심 6축의 독립 판정 원칙 |
| core | anchors.md | 미래 분기 없이 공통 경험·보류 이유·예상 고정 |
| core | trajectory.md | 반영·재검토·예상 연결·공개 연결·동반 변화·대체/충돌 통합 판정 |

제공/미제공 한 쌍·반복 1회 기준 작업 수는 영역1=4, 영역2=3, 영역3=7, 핵심=3이다. 평가 가능 입력이 없는 작업은 자동 결측 기록으로 대체할 수 있다. 공통 경험을 읽는 판정은 먼저 실행하며, 관련 조건별 추적은 그 결과를 기다린다. 같은 작업 안의 여러 축은 한 JSON에 함께 출력한다.

프롬프트 재배치는 기존 결과 파일을 수정하지 않는다. 생성 기록·평가 모델의 자기 설명을 사실로 간주하지 않고 근거 기반으로 판정한다. 그림 설명은 `eval/graph_guides.py`, 집계와 단위는 각 영역의 report/metrics 모듈에서 관리한다.

## real · 공개 대화의 맥락 반영과 상호작용 연결

`--evaluation-area real` / config `"evaluation_area": "real"`. `real/common.md` + `real/dialogue.md`를 한 호출에 결합합니다. 세 가지 0~2 연결 축, 평가 기회/판단 불가, 명확한 문제 사건을 공개 발화만으로 평가합니다. 스키마는 `real_schema.py`, 집계는 `real_metrics.py`입니다. 내면이나 프로필은 평가 입력에 포함하지 않습니다.
