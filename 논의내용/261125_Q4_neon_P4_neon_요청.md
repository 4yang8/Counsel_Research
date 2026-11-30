# Q4_neon · P4_neon 대조 아키텍처 생성 요청 (2026-11-25)

## 0. 목적 및 공통 원칙
- **목적**: 고정 순차 파이프라인(`Q4_edit1 × P4_edit2`)과 구조적으로 뚜렷하게 대조되는 **Agentic + Multi-Agent Debate + Context Engineering/Injection + Harness Engineering** 기반 신규 버전 **`Q4_neon`**(내담자)과 **`P4_neon`**(상담사)를 구현한다.
- **의도적 제외**: 단일 회기(30턴) 단계이므로 벡터/임베딩 **RAG는 이번 버전에 넣지 않고 보류**한다(추후 다회기 확장 시 붙일 수 있도록 깔끔한 툴 인터페이스만 유지).
- **기존 보존 (`CLAUDE.md` 준수)**: 기존 `Q4`, `Q4_edit1`, `P4`, `P4_edit1`, `P4_edit2`와 기존 실험 기록·테스트는 건드리지 않고 보존한다.
- **비공개 격리 및 실험 공정성**:
  - 내담자 비공개 자료는 상담사 입력·툴·컨텍스트에 절대 전달하지 않는다.
  - `Q4_neon`의 `provided`와 `withheld`는 **완전히 동일한 에이전트 루프·하네스·컨텍스트 계층**을 사용하며, 차이는 오직 **과거 비공개 내면 인덱스 및 `inspect_private_turn` 툴 접근 여부**로만 제한한다.

---

## 1. 공통 실행 계층: Harness Engineering
LLM 프롬프트 외부에서 실행을 제어·관측·복구하는 결정적(Deterministic) 하네스 계층을 분리 구현한다(예: `src/runtime/neon_harness.py` 등 프로젝트 구조에 맞는 위치).

1. **Privacy Boundary Guard (결정적 정보 격리)**
   - `withheld` 조건이나 `P4_neon` 상담사 실행 시 비공개 내면 필드 또는 `inspect_private_turn` 툴이 노출·호출되면 런타임에서 즉시 차단한다.
2. **Context Engineering & Dynamic Context Injection**
   - 장문 누적 프롬프트 대신 계층형 컨텍스트를 조립한다:
     `[Static Core Role]` + `[Compact State / L1 Index]` + `[Recent Dialogue Window]` + `[Dynamic Runtime Signals]` + `[Playbook Slot]`
   - **Deterministic Stall / Meta-Loop Detector (상담사용)**:
     - 최근 공개 대화와 `working_board`를 코드로 점검해 (a) 연속 단답(`"네."` 등 2턴 이상), (b) `in_session_meta` 모드 2턴 이상 체류, (c) 회기 중반 이후 `active_proposals` 부재를 감지한다.
     - 감지 시 문자열 차단 같은 땜질 대신 해당 턴 컨텍스트에 구조화된 **`[RUNTIME_SIGNAL]`** 블록을 동적 주입(**Dynamic Context Injection**)해 에이전트 디베이트·판단이 이를 근거로 전환하도록 한다.
3. **Tool Sandbox, Budget & Stage-Level Local Recovery**
   - 툴 호출 루프의 최대 스텝(`max_steps`), 호출 횟수 상한, 컨텍스트 문자/토큰 예산을 하네스가 관리한다.
   - 스키마/툴 인자/검증 오류 발생 시 턴 전체를 중단·재시작하지 않고 **실패한 스텝/단계만 `validation_feedback`과 함께 국소 복구(local retry)**한다.
4. **Structured Observability Trace**
   - 턴별 `tool_calls`(툴명·인자·결과 요약), 내담자가 자발적으로 조회한 과거 턴 목록(`retrieved_turns`), 상담사 디베이트 라운드별(`alliance`, `progress`, `critique`, `judge`) 논거와 통합 결정, 주입된 `[RUNTIME_SIGNAL]`, `playbook_version`, 단계별 토큰 사용량을 구조화 로그로 저장한다.

---

## 2. `Q4_neon` (내담자): Context Engineering + Autonomous Tool Calling (Pull)

기존 `Q4`/`Q4_edit1`의 외부 `memory_selector` 강제 주입(Push) + 고정 순차 파이프라인과 대조되는 **자율 Pull 에이전트**로 설계한다.

### 2-1. 상시 컨텍스트 (L1, 경량 Context Engineering)
- 내담자 프로필 + `trait_router` 출력(공개 정보만 사용, `provided`/`withheld` 동일)
- 최근 공개 대화 윈도우(예: 최근 8~10턴 원문) + 현재 턴 번호
- `relational_state` (`perceived_counselor_attitude`, `trust_and_safety`, `unresolved_tension`, `active_boundaries` — 실제 공개 대화상의 해소·변화 근거 없이 기존 경계·긴장이 증발하지 않도록 유지 규칙 적용)
- **L1 `episodic_index`** (턴별 1줄 경량 인덱스):
  - `provided`: `{turn, public_gist, private_gist, tags(emotion/boundary/unresolved), status}`
  - `withheld`: `{turn, public_gist}` *(비공개 정보 일체 없음)*

### 2-2. 자율 툴 호출 루프 (Multi-step Tool Calling, 예: `max_steps=4~5`)
내담자 에이전트가 L1 컨텍스트를 보고 **필요하다고 판단할 때만 스스로 툴을 호출**한다:
- `inspect_private_turn(turns: list[int])` *(**`provided` 전용**; `withheld`에는 툴 정의 자체 미제공 및 호출 차단)*
  - L1 인덱스에서 걸리는 과거 턴(호출당 최대 3턴)의 당시 원본 내면(`appraisal`, `private_position`, 숨긴 이유, 당시 발화)을 조회해 컨텍스트에 동적 주입한다.
- `inspect_public_turn(turns: list[int])` *(양쪽 공통)*
  - 최근 윈도우 밖의 과거 공개 발화 원문을 조회한다.
- `commit_client_turn(...)` *(종결 툴, 양쪽 공통)*
  - 이번 턴 내면(`appraisal`, `private_position`, `turn_goal`, `response_plan`, `experience_links`), 공개 발화 초안(`utterance`, 1~4문장), 갱신된 `relational_state`, 이번 턴 `episodic_index` 엔트리를 제출한다.

### 2-3. 경량 `review` 검수 (양쪽 공통, 최대 1회 수정)
- `commit_client_turn`으로 생성된 발화 초안을 검수해, `intended_message`의 핵심 한정·범위 조건 탈락(예: *"이 생각만 멈추려는 것, 상담을 끝내려는 건 아님"*이 `"여기까지만 하겠습니다"`로 축약되는 오류)이나 기계적 반복 문형이 있으면 1회 보완 후 최종 확정한다.

### 2-4. 기존 시스템 호환성
- 기존 UI·배치(`profile_batch`, `compare_branch`)·평가 파이프라인이 읽는 필수 저장 필드(`utterance`, `inner`, `relational_state`, `memory_mode`, `selected_turns`/`retrieved_turns` 등)와 호환되게 저장한다.

---

## 3. `P4_neon` (상담사): Multi-Agent Structured Debate + Tool Calling + Playbook Slot

단일 프롬프트의 보수 편향(`"네."` 교착)을 구조적으로 돌파하기 위해 **상충 목표(안전/경계 vs. 상담 진전)의 명시적 디베이트 → Judge 통합** 구조로 설계한다.

### 3-1. 작업 메모리 (`working_board`)
매 턴 갱신되는 상담사 작업 메모리:
- `outside_situations`: 내담자가 언급한 실제 일상 장면·어려움·맥락
- `conversation_mode`: `outside_life` vs `in_session_meta` (+ 연속 턴 수)
- `session_phase`: `opening` / `working` / `closing`
- `active_proposals`: 제안한 관점·작은 시도·과제와 현재 협의된 범위/유보 상태
- `open_followups`: 미확인/후속 확인이 필요한 공개 사안
- `stall_signal`: 하네스가 감지한 정체 신호 요약

### 3-2. Offline Self-Evolution 대비 `Playbook` 슬롯 탑재
- `src/counselor/P4_neon/playbook.json` (초기 `version: "gen0"`, 최소 시드 또는 빈 리스트)을 하네스가 컨텍스트에 동적 주입하는 구조로 연결한다.
- 추후 1차 배치 실패 로그를 Reflector/Evolver 에이전트에 넣어 `gen1` Playbook으로 진화시키고 `gen0` vs `gen1`을 통제 비교할 수 있도록, 실행 결과 메타와 trace에 `playbook_version`을 남긴다.

### 3-3. 턴 실행 흐름 (2-Round Clinical Debate + Judge Tool Loop)
모든 단계 프롬프트는 누적 패치 없이 클린 슬레이트로 간결하게 작성하며, 불필요한 `candidates` 턴 번호 인용/일치 검증 및 *"침묵 요청 유지 시 질문 없이 기다린다"* 같은 무한 교착 허점은 넣지 않는다.

1. **Step 0 — Harness Pre-Check**
   - 결정적 감지기가 최근 공개 대화와 이전 `working_board`를 점검해 `[RUNTIME_SIGNAL]`을 생성·주입한다.
2. **Round 1 — 입장 제시 (병렬 2 에이전트)**
   - **`Alliance Advocate`**: 내담자의 안전감·경계·자율성·속도 보호 관점에서 최선 전략과 발화 방향을 제안한다.
   - **`Progress Advocate`**: 실제 일상 장면 구체화·구체적 관점/작은 시도 제안·범위 협의 관점에서 최선 전략과 발화 방향을 제안한다.
3. **Round 2 — 상호 비판 · Critique (병렬 2 에이전트)**
   - **`Alliance Critique`**: `Progress` 제안의 경계 침해·압박·오해 리스크를 짚고 **안전/완화 조건**을 제시한다.
   - **`Progress Critique`**: `Alliance` 제안의 정체·메타 루프·단답(`"네."`) 교착 리스크를 짚고 **최소 전진 조건**을 제시한다.
4. **Round 3 — `Clinical Judge / Synthesizer` (Tool-Use Agent)**
   - Round 1·2의 논거·반박, `working_board`, `[RUNTIME_SIGNAL]`, `playbook`을 종합해 **안전하면서도 한 걸음 전진하는 통합 전략**을 확정한다.
   - 도구 호출 지원:
     - `inspect_public_turn(turns)` (필요 시 오래된 공개 발화 재확인)
     - `update_working_board(...)` (작업 메모리 갱신)
     - `commit_counselor_turn(strategy, debate_synthesis, utterance)` (최종 발화 확정)

---

## 4. 완료 기준 및 검증 요청
1. `Q4_neon`과 `P4_neon`이 UI, API, 배치 실행(`profile_batch`, `compare_branch`)에서 정상 선택·실행되도록 연동.
2. 모의 모델 기반 단위 테스트 추가:
   - Privacy Guard (`withheld` 및 `P4_neon`에서 비공개 툴/인덱스 차단)
   - `Q4_neon` 자율 툴 호출 루프 (`inspect_private_turn` 호출 → 컨텍스트 반영 → `commit_client_turn` → `review`)
   - `P4_neon` 2-Round Debate + Judge 툴 호출 + `working_board` 갱신 + `[RUNTIME_SIGNAL]` 동적 주입 + `playbook` 로딩
   - 단계별 국소 복구(local retry) 동작
3. `bash scripts/test.sh` 전체 통과 및 기존 버전(`Q4`, `Q4_edit1`, `P4`, `P4_edit1`, `P4_edit2`) 회귀 없음 확인.
4. 완료 후 변경 파일 목록, `Q4_neon`/`P4_neon`/Harness 아키텍처 요약, 테스트 결과를 보고.
