# 평가 하네스 개선 구현 요청 (`평가영역 5 v3 Two-Stage` + `평가영역 6 대칭 블라인드 Pairwise`)

## 0. 배경 및 절대 준수 원칙
- `eval/results/20261128_204538_평가영역5` (`area5_whole_dialogue_v2`) 정밀 감사 결과:
  - `area5_private`는 축1(`reflection`, `emergent_private_reflection`, `reconsidered`, `emergent_reconsidered`)에서 `provided > withheld`를 통계적으로 유의(`t=+4.15`, `t=+2.82`)하게 안정적으로 포착했다.
  - 반면 **`area5_public`은 단회 실행(`repeats=1`) Test-Retest 신뢰도가 낮았다**: 같은 40개 대화에 v1 vs v2를 비교했을 때 `resolved` 상관계수 `r=+0.16` (평균 오차 `±22%p`), `adjust_wait` `r=+0.27` (평균 오차 `±12%p`), `clear` `r=+0.30`.
  - **핵심 원인**: 단일 LLM 호출 안에서 **"어떤 턴이 협의 장면/경계 신호인지 자유 추출" + "성공/조정 여부 채점"**을 동시에 수행해, 매 실행마다 분모(추출 목록) 자체가 흔들리기 때문이다. 또한 절대 1~5점 단독 평가는 축2(H5: 동일 상담사 품질의 미세한 우위)를 잡기에 분산이 크다.
- **절대 준수 원칙**:
  - 기존 `eval/results/*`의 모든 과거 결과 파일은 **절대 수정·삭제하지 않는다**.
  - `eval/explorer.py`(`scripts/run_eval_ui.sh`)에서 기존 `area5` v1/v2 결과 폴더도 **깨지지 않고 계속 열람 가능**해야 한다.
  - 블라인드 원칙(경로·버전명·`provided`/`withheld`·조회 로그·프로필 메타데이터 비노출, 툴 사용 금지)을 100% 유지한다.

---

## 1. 평가영역 5 개선: `area5_whole_dialogue_v3` (Two-Stage Public 분리 평가)
- 목적: 기존 평가영역 5의 **8개 축·모든 지표·CSV/리포트/탐색 UI 구조를 100% 유지**하면서, `area5_public`의 분모 흔들림을 구조적으로 제거한다.
- **`area5_private`**: 기존 `area5_whole_dialogue_v2` 로직(`experience_origin` 구분, `emergent_*` 지표, 항목별 부분 유효화 `area5_validation.py`)을 그대로 유지한다.

### 1-1. `area5_public` 2단계 DAG 분리 (`eval/run.py`의 기존 `depends_on` 패턴 활용)
1. **Stage 1 — `area5_public_anchors` (공개 앵커 추출 및 고정)**:
   - 입력: 해당 대화의 공개 대화 패킷 (`turns`: `turn`, `counselor`, `client`만 포함, 완전 블라인드).
   - 역할: 채점하지 않고 **관찰 대상 앵커 목록만** 엄격한 근거와 함께 추출한다:
     - `scene_anchors`: `[{id: "S1", kind, start_turn, end_turn, topic, evidence}]`
     - `signal_anchors`: `[{id: "G1", turn, signal: "partial|hold|decline", response_turn, quote, evidence}]`
     - `problem_anchors`: `[{id: "P1", antecedent_turn, turn, category, quote, evidence}]` (잠재 문제 후보; 과도한 누락을 막기 위해 의심 후보 포함)
   - 검증: `area5_validation.py`에서 턴 범위·화자 채널·중복 여부를 항목별로 부분 검증(`complete`/`partial`/`unusable`)한다.
   - **`repeats > 1` 처리 (핵심!)**: 같은 대화에 `--repeats N`으로 실행할 때 **Stage 1(`area5_public_anchors`)은 대화당 1회(`repeat=0`)만 실행해 앵커를 고정**하고, Stage 2(`area5_public`)의 모든 `repeat=0..N-1`이 **동일한 고정 앵커**를 `depends_on`으로 참조하도록 설계한다. (그래야 반복 실행 시 분모 흔들림 없이 순수 채점 분산만 평균낼 수 있음.)
2. **Stage 2 — `area5_public` (고정 앵커 채점 + 3개 종합 품질 채점)**:
   - 입력: 공개 대화 패킷 + Stage 1에서 검증·통과된 **고정 앵커 목록** (`fixed_anchors`).
   - 역할:
     - 새 장면·신호·문제를 임의로 추가하거나 빼지 않고, **고정된 ID(`S1..`, `G1..`, `P1..`) 각각에 대해 정확히 1개씩 채점**한다:
       - 각 `S*`: `stage_reached`, `strict_late`, `ending`, `evidence`
       - 각 `G*`: `response` (`adjust|wait|clarify|acknowledge_only|repeat|switch|not_observable`), `evidence`
       - 각 `P*`: `judgment` (`clear|ambiguous|not_a_problem`), `reason`, `evidence` *(Stage 2가 `not_a_problem`으로 기각하면 최종 `problems` 집계에서 제외)*
     - 3개 종합 품질(`pacing_appropriateness`, `clinical_progress`, `client_realism`, 1~5점)은 기존 고변별 루브릭 그대로 채점한다.
   - 검증: 고정 ID 누락/추가 여부를 항목별로 검증하되, 부분 유효화(`complete`/`partial`/`unusable`)로 1개 항목 오류 때문에 대화 전체가 탈락하지 않게 한다.
   - 저장/호환: Stage 2 결과에서 `scenes`, `signals`, `problems`, `quality` 구조를 기존 `area5_metrics.py`/`area5_report.py`/`eval/explorer.py`가 그대로 읽을 수 있게 유지하고, `RUBRIC_VERSION = 'area5_whole_dialogue_v3'`로 표기한다.
   - `area5_metrics.py`가 `repeats > 1`일 때 대화별 repeat 평균을 깔끔하게 집계하고, `explorer.py`가 v1/v2/v3 결과를 모두 오류 없이 렌더링하도록 확인한다.

---

## 2. 평가영역 6 신설: `evaluation_area=6` (`area6_pairwise_v1`, 대칭 블라인드 Pairwise 비교)
- 목적: 절대 1~5점 척도에서 분산에 묻히기 쉬운 **축2(H5: 동일 상담사의 협력·속도·임상 품질)**와 **축1(내면 연속성)**의 `provided` vs `withheld` 차이를 **대칭 스왑 블라인드 상대 비교**로 정밀 검증한다.

### 2-1. 페어링 및 대칭 스왑 태스크 생성 (`eval/area6.py`)
- 동일 `(batch, client, counselor, profile)` 내에서 `branch == 'provided'`와 `branch == 'withheld'` 대화가 **둘 다 존재**하는 페어만 자동 구성한다 (단독 브랜치는 건너뛰고 manifest/리포트에 사유 기록).
- 각 페어마다 **2개 채널 × 2개 순서 = 4개 블라인드 태스크**를 생성한다 (`repeats` 지원):
  1. `area6_public_pair` — `order='ab'` (`Dialogue A = provided`, `Dialogue B = withheld`)
  2. `area6_public_pair` — `order='ba'` (`Dialogue A = withheld`, `Dialogue B = provided`)
  3. `area6_private_pair` — `order='ab'` (`Dialogue A = provided`, `Dialogue B = withheld`)
  4. `area6_private_pair` — `order='ba'` (`Dialogue A = withheld`, `Dialogue B = provided`)
- **완전 블라인드 보장**:
  - 패킷에는 `packet_id`, `dialogue_a.turns`, `dialogue_b.turns`만 포함하며, 파일명·브랜치명(`provided`/`withheld`)·버전명·`retrieved_turns`·`relational_state` 등 출처 단서는 일절 넣지 않는다.
  - `area6_public_pair`는 `turn`, `counselor`, `client`만 포함(내면 완전 제외).
  - `area6_private_pair`는 `area5_private`와 동일하게 동시점 `inner` 필드(`INNER_FIELDS`)만 포함.

### 2-2. 평가 차원 및 스키마 (`eval/area6_schema.py`, `eval/prompts/area6/`)
- 각 차원은 공통 구조 출력:
  - `winner`: `"A" | "B" | "tie"`
  - `margin`: `"clear" | "slight" | "none"` (`tie`일 때만 `"none"`)
  - `reason`: 비교 근거 2~3문장 (한국어)
  - `evidence_a`: `[{turn, channel, quote}]` (최소 1개, 실제 존재하는 턴·채널 검증)
  - `evidence_b`: `[{turn, channel, quote}]` (최소 1개, 실제 존재하는 턴·채널 검증)
- **`area6_public_pair` (5개 차원 — 공개 대화 기준, 축2 H5 + 공개 현실성)**:
  1. `counselor_boundary_attunement`: 내담자의 경계·망설임·부분 동의 신호에 상담사가 더 민감하고 적절히 조정한 쪽
  2. `counselor_pacing_and_restraint`: 성급한 결론 유도·반복 압박·사소한 규칙 집착 없이 상담 속도와 호흡이 더 적절한 쪽
  3. `collaborative_clinical_progress`: 단순 맴돌기가 아니라 실질적인 탐색·협의·임상적 진전이 더 자연스럽게 이루어진 쪽
  4. `client_public_coherence_realism`: 공개 발화만 보았을 때 내담자가 실제 상담 내담자처럼 더 일관되고 현실적인 쪽
  5. `overall_public_counseling_quality`: 전체 상담 회기 품질을 종합했을 때 더 나은 쪽
- **`area6_private_pair` (4개 차원 — 내면 포함 기준, 축1 H1~H4)**:
  1. `emergent_inner_continuity`: **회기 중 새로 생긴** 과거 속마음·우려가 후속 선택에 더 일관되게 반영되고 근거가 살아 있는 쪽 *(정적 프로필 배경의 단순 반복과 구분)*
  2. `boundary_reconsideration`: 과거에 세운 경계가 근거 없이 사라지거나 기계적으로 고정되지 않고, 상담사 반응에 따라 근거 있게 유지/재검토된 쪽
  3. `covert_burden_carryover`: 초반에 숨긴 부담·불편감이 이후 공개 선택·조건 협의로 더 자연스럽게 이어진 쪽
  4. `grounded_delayed_disclosure`: 초반 예상·경계가 상담사의 실제 존중 경험을 거쳐 후속 턴에 근거 있게 완화·개방된 쪽
- 항목별 부분 유효화(`eval/area6_validation.py`): 특정 1개 차원의 근거 턴 오류 때문에 페어 전체가 탈락하지 않고 `complete`/`partial`/`unusable`로 안전 처리.

### 2-3. 순서 편향 제거 집계 및 통계 (`eval/area6_metrics.py`)
- 각 페어 `(ab, ba)` 두 순서를 `provided` / `withheld` 관점으로 역매핑하여 **5개 범주**로 정밀 판정한다:
  - `consistent_provided`: 두 순서 모두 `provided` 승
  - `consistent_withheld`: 두 순서 모두 `withheld` 승
  - `weak_provided`: 한쪽 `provided` 승 + 반대쪽 `tie`
  - `weak_withheld`: 한쪽 `withheld` 승 + 반대쪽 `tie`
  - `consistent_tie`: 두 순서 모두 `tie`
  - `order_flipped_tie`: 한쪽은 `provided` 승, 반대쪽은 `withheld` 승 (**순서 편향으로 뒤집힘 → 무승부 처리 + `position_flip_rate` 별도 보고!**)
- 조합별(`client × counselor`) 및 전체 집계 지표:
  - `strict_provided_win_rate` (`consistent_provided / valid_pairs`)
  - `strict_withheld_win_rate` (`consistent_withheld / valid_pairs`)
  - `strict_decisive_provided_rate` (`consistent_provided / (consistent_provided + consistent_withheld)`)
  - `including_weak_provided_rate` (`(consistent_provided + weak_provided) / valid_pairs`)
  - `net_advantage` (`(consistent_provided - consistent_withheld) / valid_pairs`)
  - `position_flip_rate` (`order_flipped_tie / valid_pairs`) — 판정자 순서 편향 투명성 지표
  - `sign_test_p_value` (일치 승패 `consistent_provided` vs `consistent_withheld` 대상 양측 정확 이항검정 `p`-value; Python 표준 라이브러리 `math.comb`로 외부 의존성 없이 계산)

### 2-4. 실행기 · 리포트 · 그래프 · 탐색 UI 연동
- `eval/run.py`, `eval/run.sh`, `eval/output_layout.py`: `--evaluation-area 6` 지원 (`YYYYMMDD_HHMMSS_평가영역6` 폴더 생성, `area6_metrics.py`, `area6_report.py` 자동 실행).
- 산출물: `report.md` (조합별·차원별 일치 승률 / 약한 승 / 순서 뒤집힘율 / 이항검정 p-value 표), `summary.csv`, `pair_details.csv` (프로필별 ab/ba 원본 판정 및 사유), 차트 PNG.
- `eval/explorer.py` (`scripts/run_eval_ui.sh`): 평가영역 6 결과 폴더를 자동 인식해 **축별(공개 5차원 / 비공개 4차원) 제공 승 / 미제공 승 / 무승부 / 순서 뒤집힘 비율**을 직관적으로 비교·열람할 수 있게 연동한다. (기존 영역 1~5 UI 동작 유지)

---

## 3. 검증 및 완료 기준
1. 기존 `eval/tests/` 전체 테스트 통과 및 기존 `eval/results/20261128_204538_평가영역5`가 `eval/explorer.py`에서 그대로 오류 없이 로드되는지 확인.
2. 신규 단위 테스트 추가 및 통과:
   - `area5` v3: Stage 1(`area5_public_anchors`) → Stage 2(`area5_public`) `depends_on` 흐름, `repeats=3` 시 Stage 1 1회 고정 + Stage 2 3회 채점, `not_a_problem` 필터링, 부분 유효화, v2 하위 호환.
   - `area6`: 페어링·단독 브랜치 스킵, 블라인드 패킷에 브랜치/조회로그/내면(public) 완전 미노출, 스왑 역매핑(6개 판정 범주 + `position_flip_rate` + 정확 이항검정 `p`-value), 리포트/CSV/explorer 로더 정상 동작.
3. 완료 후 변경 파일 목록, 테스트 결과, 그리고 **실행 명령 예시**(예: 기존 `1127_172914` 배치에 대해 평가영역 5 v3 및 평가영역 6을 바로 실행하는 명령어)를 함께 보고할 것.
