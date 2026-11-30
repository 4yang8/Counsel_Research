# 생성 에이전트 하네스 개선 구현 요청 (`Q4_neon6`, `P4_edit7`, `P4_neon7` + Trace 자동 진단)

## 0. 배경 및 절대 준수 원칙
- `1127_172914` 배치(`Q4_neon5 × P4_edit6 / P4_neon6`)에서 완주율 100%, 추상 은유/몸 감각 편향/조기 작별 대폭 감소, 축1(내면 연속성·재검토) 통계적 유의성까지 확보했다.
- 그러나 정밀 분석 결과, 프롬프트 문구 땜질이 아닌 **하네스 구조 자체**에서 비롯된 3가지 한계가 남아 있다:
  1. **상담사 과잉 조립(Multi-Agent Trap) + 미세 과제 규칙 튜닝 과몰입**: 1~30턴 매 턴 예외 없이 `intervention_designer` + `scope_negotiator`가 강제 실행되어, 이미 합의된 과제조차 10~25턴에 걸쳐 사소한 실행 규칙(서서 쓸지 앉아서 쓸지 등)을 계속 쪼개며 `pacing`이 떨어지고, 상담사가 내담자 신호의 미묘한 차이(`provided` vs `withheld`, 축2 H5)에 둔감해진다.
  2. **상담사 누적 프롬프트 비대화(Over-Prompting)**: v1→v6 패치 문단이 덧붙으며 서로 충돌하는 지시(예: `scope_negotiator`에서 "두 가지 선택 열어라" vs "매번 두 가지 나열하지 마라")가 혼재한다.
  3. **내담자 발화 과교정(`client_realism` ~2.5~3.1)**: `stage_client_inner`의 정돈된 분석 JSON(`expression_plan` 포함)을 `speech`가 보고서처럼 번역하고 `review`가 다시 깔끔하게 다듬어, 실제 내담자 특유의 자연스러운 망설임·구어 질감이 평탄화된다.
- **절대 준수 원칙**:
  - 기존 버전(`Q4_neon5`, `P4_edit6`, `P4_neon6` 및 모든 이전 버전), 프로필, 기존 배치/평가 로그는 **절대 수정·삭제하지 않는다**.
  - 모든 개선은 **신규 버전(`Q4_neon6`, `P4_edit7`, `P4_neon7`)**으로 추가하고 UI/카탈로그/배치 실행기에 정식 등록한다.
  - 상담사는 전 단계 **공개 대화만 사용(Public-Only)**하고, 내담자의 `provided` vs `withheld`는 **과거 비공개 기록 접근 여부 외 모든 하네스·프롬프트·검증 조건이 100% 대칭**이어야 한다.

---

## 1. 내담자 신규 버전: `Q4_neon6`
- 위치: `src/client/Q4_neon6/` + `src/client/memory_access/` 카탈로그·레지스트리 등록 (`Q4_neon5`와 공존).
- 기반: `Q4_neon5`의 Pull 기반 기억 조회(`inspect_public_turn`, `provided` 전용 `inspect_private_turn` + `guard_tools`), `trait_router`, `stage_client_inner`, 발화 후 `state` 갱신 구조는 유지한다.

### 1-1. 내면 → 발화(`speech`) 핸드오프 경량화 (Anti-Report Handoff)
- `speech` 단계 입력에서 장황한 구조화 분석 문장(`expression_plan` 전체 서술 등)을 그대로 넘기지 않는다.
- `speech`에는 다음의 **짧고 직접적인 발화 단서**만 전달한다 (`provided`/`withheld` 완전 동일):
  - `basic_profile`, `session_progress`, `recent_dialogue` (최근 공개 대화)
  - `core_intent`: 이번에 전할 핵심 1줄 (`private_position.intended_message` 기반)
  - `keep_unspoken`: 입 밖에 내지 않을 내용 (`private_position.withheld_content`)
  - `tone_cue`: 짧은 태도 단서 1개 (`response_plan.action` 수준의 간결한 키워드/짧은 구, 장문 설명 제외)
- 목적: 내담자가 체크리스트를 조리 있게 번역해 읊는 대신, 방금 상담사 말에 반응하는 평범한 사람의 구어 1~3문장을 쓰도록 유도한다.

### 1-2. 계층형 검증 분리 (0비용 코드 게이트 + 치명 오류 전용 `review`)
- 기존 `Q4_neon5`에서 LLM `review`가 매 턴 잡던 기계적 오류를 **0비용 파이썬 결정론적 게이트(`check_client_draft`)**로 승격해 `speech` 단계 검증(`checker`)에서 즉시 잡는다 (실패 시 구체적 복구 피드백을 주어 `speech` 1회 재시도):
  1. 빈 발화 또는 한글/숫자 3자 이하 단답
  2. 영문 `turn N` / 턴 번호 메타 표기
  3. 회기 막바지 이전(`turn < planned_turns - 4`) 조기 작별 표현(`check_early_goodbye`)
  4. 일반인이 상담에서 쓰기 어려운 명시적 메타/분석 금지어 패턴(예: `확인 루프`, `메커니즘`, `프레이밍`, `봉인의 외곽선`, `경계의 층위`)
- **LLM `review` 서브에이전트 축소·재설계**:
  - `speech`가 코드 게이트를 통과한 뒤 실행하되, 역할을 **진짜 의미적 치명 오류 3가지**로 엄격히 한정한다:
    1. 상담사 시점/상담사 말투로 역할이 뒤바뀐 경우
    2. `keep_unspoken`(숨기기로 한 내용)이 발화에 그대로 유출된 경우
    3. 의도(`core_intent`)와 정반대로 오해될 심각한 왜곡(예: 거절을 전면 동의로 씀)
  - `review.md`에 **"다소 투박하거나 머뭇거리거나 말끝이 흐린 구어체, 짧은 대답은 자연스러운 내담자 발화이므로 절대 `revise`로 매끈하게 다듬지 말고 `keep`하라"**를 핵심 원칙으로 명시한다.
- 파이프라인 trace에 `code_gate_retries`, `review_decision`, `review_issue`를 기록한다.

---

## 2. 상담사 신규 버전: `P4_edit7` & `P4_neon7`
- 위치:
  - `P4_edit7`: `src/counselor/P4_edit7/` + `src/counselor/rs_variants/` 등록 (`P4_edit6` 보존)
  - `P4_neon7`: `src/counselor/P4_neon7/` + `src/counselor/catalog.py` 등록 (`P4_neon6` 보존)
- 전 단계 **공개 대화 전용(Public-Only)** 원칙 엄수.

### 2-1. 상태 기반 조건부 라우팅 (State-Gated Conditional Routing)
- 매 턴 무조건 전체 서브에이전트(`intervention_designer` + `scope_negotiator` + `plan` / `debate` 4회)를 돌리지 않고, **파이썬 코드가 공개 보드 + 런타임 신호 + 직전 내담자 발화를 바탕으로 `route`를 결정론적으로 분기**한다.
- **`full` 경로(설계·조율 활성화) 진입 조건** (하나라도 해당하면 `full`):
  1. `decision_point_needed`, `stall_signal`(또는 런타임 정체 신호), `scene_saturation`, `revisit_opportunity` 중 하나 이상 발생
  2. 직전 내담자 공개 발화에 **경계·망설임·부분 동의·거절/부담 신호**가 감지됨 (명확한 한국어 휴리스틱 + 직전 보드 `active_proposals` 중 `offered`/`negotiating` 상태 존재)
  3. 회기 전환점(예: 1~2턴 오프닝 이후 첫 작업 탐색 시점 `turn in (3, 4)` 또는 `active_proposals`가 아직 하나도 없고 `turn >= 5`, 또는 막바지 정리 구간 `turn >= planned_turns - 3`)
- **`fast` 경로(경량 탐색·공감·생활 장면 심화) 동작**:
  - 위 조건에 해당하지 않는 일반 흐름(내담자가 생활 사건을 자연스럽게 풀어내거나, 이미 합의된 흐름 안에서 감정을 탐색 중인 턴):
  - **`P4_edit7` `fast` 경로**: `working_board` 갱신 → **`intervention_designer` / `scope_negotiator` / `plan` 생략** → 바로 `draft`(메인 발화, 경량 모드 지시·스키마 적용) → 필요 시 `review` (또는 경량 코드 게이트 통과 시 `review` 유지/최소화). 턴당 호출 6회 → **3~4회**로 단축.
  - **`P4_neon7` `fast` 경로**: **Round 1·2(4개 토론 서브에이전트) 생략** → 바로 Judge 도구 루프(`update_working_board` → `commit_counselor_turn`) 실행. 턴당 호출 6회 → **2~3회**로 단축.
- **추적 기록**: 모든 턴의 `pipeline` trace에 `route` (`"fast"` | `"full"`)와 `route_reasons` (발동 조건 리스트)를 반드시 저장한다.

### 2-2. 합의/반복 과제 포화 게이트 (Proposal Tuning Saturation Gate)
- 파이썬 코드가 최근 턴들의 `working_board.active_proposals`를 추적해 다음 조건을 감지한다:
  - 동일한(또는 높은 토큰/문자 겹침을 가진) `proposal` 항목이 **`accepted` 상태에서 2턴 이상**, 또는 **`negotiating` 상태에서 3턴 이상 연속**으로 보드에 남아 미세 조정되고 있는 경우.
- 감지 시 런타임 신호 `proposal_tuning_saturated`를 주입한다:
  - 내용: 포화된 과제명 + *"이 과제의 세부 규칙(자세·단어 수·장소·형식 등)을 더 쪼개지 말고, 합의된 그대로 두고 내담자의 실제 생활 장면·관계·감정이나 실행 시 걸리는 현실 장벽으로 화제를 옮기세요."*
- `P4_neon7`의 `check_scope`에서는 `proposal_tuning_saturated`가 켜져 있을 때 혹은 새 범위 충돌이 아닐 때 **무조건 2개 옵션을 억지로 쪼개는 강제를 완화**하고, 내부 비교용 대안이 공개 발화의 기계적 2지선다로 새지 않도록 유지한다.

### 2-3. 누적 프롬프트 압축 재작성 (De-bloating)
- `P4_edit7/*.md`와 `P4_neon7/*.md`는 `P4_edit6`/`P4_neon6`의 끝부분에 문단을 또 덧붙이지 말고, **처음부터 충돌 없이 간결하게 재작성**한다.
- 반드시 유지할 장점:
  - 일상적인 한국어 구어 상담체 (추상 은유·이론 용어 금지)
  - 내담자 실제 생활 사건·사람 중심 탐색 (몸 감각 과몰입 금지)
  - 습관적 수동 후퇴("그냥 두세요", "안 해도 돼요") 및 기계적 "두 가지 선택" 나열 금지
  - 막바지 전 조기 작별 차단 (`check_early_goodbye`)
- 반드시 제거할 충돌:
  - `scope_negotiator`의 "두 가지 선택을 열어라" vs "매번 나열하지 마라" 충돌 해소
  - `fast` 경로에서 `candidates`/`action_plan`이 없을 때도 `selection_reason` / `draft` 스키마와 프롬프트가 깔끔하게 정합되도록 처리 (기존 로그/평가 호환 유지).

---

## 3. 0비용 Trace 자동 진단 스크립트 추가
- 위치: `scripts/diagnose_batch_traces.py` (CLI 실행 가능)
- 입력: 생성된 배치 디렉터리 경로 (예: `data/batches/...` 또는 세션 JSON 폴더)
- 출력 (터미널 요약 표 + 선택적 `--json-out` 저장), 조합별(`client × counselor`) 및 `provided` vs `withheld` 비교:
  1. 완주율, 평균 턴 수, 턴당 평균 LLM 호출 수
  2. 상담사 라우팅 분포 (`fast` % vs `full` %, 주요 `route_reasons` 빈도)
  3. 과제 미세 튜닝 포화(`proposal_tuning_saturated`) 발생 횟수 및 동일 과제 연속 조율 최대 턴 수
  4. 내담자 `code_gate_retries`, `review` 수정률(`revise` %), `inspect_private_turn` 평균 호출 수(`provided` vs `withheld`, `withheld`는 반드시 0 검증)
  5. 현실성/클리셰 자동 지표: 추상 은유/메타 용어율, 몸 감각 편향율, 기계적 2지선다율, 습관적 후퇴율, 300자 이상 장문 비율, 25턴 이전 조기 작별 건수
  6. 상담사 행동 분화(`provided` vs `withheld`): 평균 발화 길이, `move` 분포(있을 경우), 질문/제안 비율 차이

---

## 4. 검증 및 완료 기준
1. 기존 `Q4_neon5`, `P4_edit6`, `P4_neon6` 및 이전 버전의 파일·동작·기존 테스트가 100% 그대로 통과할 것.
2. 신규 단위 테스트 추가 및 통과:
   - `Q4_neon6`: `withheld`에서 `inspect_private_turn` 및 비공개 이력 완전 차단, `speech` 입력에 과거 비공개 색인·장문 `expression_plan` 미포함, 코드 게이트(단답/`turn N`/조기 작별/메타 금지어) 동작, `review` `keep`/`revise` 동작.
   - `P4_edit7`, `P4_neon7`: `fast` vs `full` 조건부 라우팅 분기 및 trace 기록, `proposal_tuning_saturated` 감지 동작, 공개 대화 전용 격리, 카탈로그/스펙/프리뷰 등록 정상.
   - `scripts/diagnose_batch_traces.py`: 기존 `1127_172914` 배치 및 신규 trace 목 데이터에서 오류 없이 리포트 출력.
3. 완료 후 변경 파일 목록, 테스트 결과, `1127_172914` 대상 `diagnose_batch_traces.py` 실행 요약 샘플을 보고할 것.
