# Q4_neon4 · P4_neon4 · Q4_edit3_pace · P4_edit5 생성 요청 (2026-11-26)

## 0. 목적 및 공통 원칙
- **목적**: `1126` 6개 조합(36개 대화) 가설 분석에서 확인된 핵심 병목—**상담사의 초-비지시적 비개입 회귀("표현 품평회", 24개 대화 중 20개에서 구체 제안 0~1회)**와 **`Q4_neon`의 경계 30턴 동결(`boundChg=0`)·표현 품평(22%)**—을 구조적으로 해결하여, `provided` vs `withheld`의 공개 대화 궤적 차이가 드러나는 **임상 갈림길(Decision Point) 무대**를 연다.
- **`CLAUDE.md` 준수**: 기존 모든 버전(`Q4_neon*`, `P4_neon*`, `Q4_edit1`, `Q4_edit2`, `P4_edit1~4`), 기존 프로필(`resources/011-020`), 기존 실험 기록은 수정·삭제 없이 보존한다.
- **신규 생성 버전 4개** *(UI·API·배치 실행에 정상 등록, 교차 조합 가능)*:
  - Neon 계열: **`Q4_neon4`** (내담자 · Pull 2-step), **`P4_neon4`** (상담사 · 2-Round `What vs How` Debate)
  - Edit 계열: **`Q4_edit3_pace`** (내담자 · Push + `_pace`), **`P4_edit5`** (상담사 · 고정 순차 `What vs How` + `_pace`)
- 비공개 격리(상담사 및 `withheld`에 비공개 내면 차단)와 `provided` vs `withheld` 공정성을 엄격히 유지한다.

---

## 1. `P4_neon4` (상담사 — 기반: `P4_neon3_pace` + `P4_neon3_arc` + `What vs How` Debate)

### 1-1. 디베이트 대립축 재설계: `Do vs Don't` → `What vs How`
기존 `Alliance(비개입 거부권)` vs `Progress` 구도에서 `Judge`가 제안을 기각하고 `"어디인지는 안 물을게요. 그냥 두겠습니다."`를 `범위 협의`로 포장하던 문제를 구조적으로 해결한다.
- **Round 1 — 병렬 2 에이전트**:
  - **`intervention_designer` (임상 작업 제안자)**: *"그냥 두기 / 안 묻기 / 단순 반영"* 금지. 현재 공개 대화·`working_board`에 근거해 **① 일상 장면 구체화 질문, ② 잠정적 가설·패턴 해석(내담자가 정정·수정할 수 있는 형태), ③ 구체적 일상 행동 실험·관찰·메모 과제 제안, ④ 실행·공유 범위 구체화(혼자 보기 vs 같이 보기, 빈도·강도 등)** 중 **내담자의 실질적 선택을 여는 구체적 작업안 1개**를 제시한다.
  - **`scope_negotiator` (범위·안전 조율자)**: `intervention_designer`의 작업을 **폐기(`안 하기`, `그냥 두기`)시키지 않고**, 내담자의 공개된 부담·경계에 맞춰 **① 강도·부담 완화, ② 대안 선택지 2개 열기(예: 기록 없이 생각만 vs 한 줄 메모 / 혼자만 vs 일부 공유), ③ 해석 정정·수정 여지 명시**로 협상 가능한 형태를 설계한다.
- **Round 2 — 상호 비판 (병렬 2 에이전트)**:
  - **`scope_critique` (B→A)**: 제안에서 내담자가 부담·압박·단정으로 느낄 지점을 짚고 **반드시 열어둘 선택지·완화 조건**을 제시한다 *(제안 자체 폐기 요구 금지)*.
  - **`intervention_critique` (A→B)**: 지나친 안전 조율로 실제 선택·결정이 증발할 위험을 짚고 **남겨야 할 최소 결정 사항(무엇을/어디까지/어떻게)**을 제시한다.
- **Round 3 — `Judge` 통합**:
  - 구체적 작업 제안(A) + 선택권·수정 여지(B)를 결합해 발화를 생성한다.
  - **`"안 물어볼게요 / 그냥 여기 두세요 / 저도 모르겠어요"` 같은 비개입 선언을 '범위 협의'로 포장하는 것을 금지**한다.
  - **상담사 개인 사담·은유**(*"어제 컵을 물에 담가놨어요"*, *"제 턱이 긴장되네요"*)를 금지한다.

### 1-2. 검증된 `_pace` + 보완된 `_arc` + `decision_point_needed` 신호 통합
- **`_pace` 유지**: `turn < planned_turns - 4` 구간에서 조기 작별·종결 문구 차단.
- **`_arc` 중복 폭주 해결**: `active_scene(turns_spent)`와 `parked_items(status: proposed/agreed/deferred/revisited)`를 유지하되, **한 번 재방문해 `revisited`로 표시된 항목은 `revisit_opportunity` 신호를 다시 발생시키지 않는다**(기존 83회 중복 발화 해결).
- **`decision_point_needed` 하네스 신호 추가**: `turn >= 7`인데 `active_proposals`에 구체적 관점·과제·범위 협의가 0건이거나, 최근 4턴 이상 표현·감각 미러링만 이어지면 하네스가 `decision_point_needed` 신호를 주입해 실제 갈림길(제안·해석·범위 협의)을 열도록 유도한다.

### 1-3. 기존 `P4_neon3` 버그 원천 제거
- **`실험 응답 목록 길이 오류` (52건, Neon3 실패 6/6의 100% 원인) 원천 제거**: `BOARD`의 `outside_situations`, `active_proposals`, `open_followups`, `parked_items` 스키마 상한을 넉넉히(예: 40) 풀고, `update_working_board` dispatch에서도 상한 초과 시 에러를 내지 않고 오래된 항목을 안전하게 슬라이싱/유지해 **목록 길이 오류 발생 불가** 처리한다.
- `recover()` 3회 유지, 무발화/`"…"`/메타 서술 차단 유지.

---

## 2. `Q4_neon4` (내담자 · Pull 2-step — 기반: `Q4_neon3_pace`)
*아래 모든 규칙은 `provided`와 `withheld`에 완전히 동일하게 적용하며, 비공개 격리(Privacy Guard)를 엄격히 유지한다.*

### 2-1. `active_boundaries` 30턴 강제 동결 버그(`boundChg = 0`) 수정
- 기존 `Q4_neon2/3`에서 `relief_evidence`의 정확 부분 문자열(`quote in content`) 미충족 시 `active_boundaries`와 `unresolved_tension`을 26~29턴 동안 1턴 값으로 강제 롤백하던 코드를 제거한다.
- 대신 프롬프트의 *"근거 없이 기존 경계·긴장을 증발시키지 말고, 공개 대화에서 안전감·관계 변화가 확인된 부분만 점진적으로 반영"* 원칙만 유지해, 경계 유지와 점진적 완화 모두 자연스럽게 기록되도록 한다.

### 2-2. 2-step 내면/발화 분리 → "상담사 표현 품평회(22%)" 해결
- **실측 원인**: 기존 `Q4_neon`은 1-step `commit_client_turn`에서 `relational_state.perceived_counselor_attitude`(상담사 태도 평가)와 `utterance`를 동시에 쓰다 보니 속마음 태도 분석(*"'~'라는 말이 낯설지만 편해요"*)이 공개 발화로 22% 새어 나옴(`Q4_edit2`는 3.4%).
- **해결 구조 (2-step)**:
  1. **Step 1 — 자율 툴 호출 및 내면 확정**: 기존처럼 L1 35자 압축 인덱스를 보고 필요 시 `inspect_private_turn`(`provided` 전용) / `inspect_public_turn`(공통)을 자율 호출한 뒤, **`stage_client_inner`**로 이번 턴 내면(`appraisal`, `private_position`, `turn_goal`, `response_plan`, `experience_links`)만 확정한다 *(이 단계에서는 `utterance`와 `relational_state`를 생성하지 않음)*.
  2. **Step 2 — 공개 발화 분리 생성 + 경량 `review` → 상태 갱신**:
     - 확정된 내면(`intended_message`, `withheld_content`, `response_plan`)을 바탕으로 상담사의 **질문·해석·제안 내용 자체**에 대해 자연스러운 구어체 1~3문장 공개 발화를 별도 생성한다.
     - 상담사 단어를 따옴표로 인용해 품평하는 습관 지양, 공개 발화 내 `"turn 6"` 같은 영문 턴 표기 차단(`check_review` 및 런타임 검증 포함), `"…"`/1단어 단독 금지 유지.
     - 경량 `review` 1회 검수 후 발화를 확정하고, 발화 확정 이후 별도 단계로 `relational_state`와 `episodic_index`(35자 압축 `private_gist`)를 갱신한다.
- **`_pace` 유지**: `session_progress` 제공 및 `planned_turns - 4` 이전 조기 퇴장 억제.

---

## 3. `Q4_edit3_pace` (내담자 · Push 대조 — 기반: `Q4_edit2`)
- `Q4_edit2`의 검증된 강점(`cm_selection` 경량 요약 뷰로 `excluded = 0`, 낮은 표현 품평 3.4%, 강한 Covert-Public Gap, `"…"` 방지)을 그대로 유지한다.
- 여기에 검증된 **`_pace`**(입력에 `session_progress: {current_turn, planned_turns, phase_hint}` 제공 + `planned_turns - 4` 이전 조기 퇴장 억제 지침)만 추가한다 *(제공/미제공 동일 적용)*.

---

## 4. `P4_edit5` (상담사 · 고정 순차 파이프라인 대조 — 기반: `P4_edit4`)
`P4_edit4`의 고정 순차 파이프라인(2-Round 상호 비판 디베이트 없음) 구조는 유지하여 `P4_neon4`와 **고정 파이프라인 vs 2-Round Debate**의 1:1 대조가 가능하도록 하며, 아래 3가지를 반영한다:

1. **`marker` 잔여 오류 12건 제거 (`rs_variants/runtime.py`)**
   - `P4_edit5`에서 `marker.found == True`인데 `marker.kind == "none"`(또는 `quote` 공백)인 경우 실패시키지 않고 `found = False, kind = "none", quote = ""`로 자동 정규화한다.
2. **`_pace` 이식**
   - `turn < planned_turns - 4` 구간에서 조기 작별·종결 문구(`조심히 가세요`, `안녕히 계세요`, `다음 주에 뵐게요`, `오늘 여기까지` 등)를 프롬프트와 `draft`/`revision` 런타임 국소 재시도에서 차단한다.
3. **후보 역할 재정렬 (`What vs How`) + `decision_point_needed` 신호**
   - 기존 `attunement` → **`scope_negotiator`** (범위·안전·선택권 조율; 제안 폐기·비개입 금지), `progress` → **`intervention_designer`** (구체적 임상 작업·관점·과제·범위 제안)로 프롬프트 역할을 재정렬한다.
   - `plan`/`draft` 입력에 `decision_point_needed` 신호(`turn >= 7`인데 구체 제안 0건 또는 최근 4턴 이상 표현·감각 미러링만 지속 시)를 추가하고, `"안 물어볼게요 / 그냥 두세요"` 비개입 포장 및 상담사 개인 사담을 금지한다.

---

## 5. 완료 기준 및 검증 요청
1. 기존 모든 버전 회귀 없음 확인.
2. 신규 4개 버전(`Q4_neon4`, `P4_neon4`, `Q4_edit3_pace`, `P4_edit5`)이 UI, API, 배치 실행에서 정상 등록되고 자유롭게 교차 조합(`Q4_neon4 × P4_neon4`, `Q4_edit3_pace × P4_edit5`, `Q4_edit3_pace × P4_neon4`) 가능할 것.
3. 모의 모델 기반 단위 테스트 추가:
   - `P4_neon4`: `What vs How` 디베이트 라운드, 20개 이상 `outside_situations` 무오류 통과, `revisited` 중복 신호 차단, `decision_point_needed` 신호 발생, `_pace` 중반 조기 작별 차단
   - `Q4_neon4`: 2-step 내면/발화 분리 및 발화 후 `relational_state` 갱신, `active_boundaries` 점진적 변화 허용(강제 동결 제거), 공개 발화 `"turn N"` 차단, Privacy Guard(`withheld` 차단) 유지
   - `Q4_edit3_pace`: `session_progress` 양쪽 동일 주입 및 `excluded == []` 유지
   - `P4_edit5`: `marker(found=True, kind="none")` 자동 정규화, `_pace` 중반 조기 작별 차단, `What vs How` 후보 + `decision_point_needed` 신호
4. `bash scripts/test.sh` 전체 통과 확인 후 변경 파일 목록·핵심 요약·테스트 결과를 보고.
