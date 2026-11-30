# Q4_neon3 · P4_neon3 1축 변수 분리(Ablation) 6개 모듈 생성 및 오류 수정 요청 (2026-11-26)

## 0. 목적 및 공통 원칙
- **목적**: 여러 로직을 한 번에 섞어 인과가 모호해지는 문제를 피하기 위해, 안정적인 `Q4_neon2` / `P4_neon2`를 기반으로 **기준선(`_base`) + 단일 실험 변수 브랜치(`_pace`, `_arc`, `_covert`)**를 **내담자 3개 × 상담사 3개(총 6개 모듈)**로 깔끔하게 분리 구현한다.
- **`CLAUDE.md` 준수**: 기존 `Q4_neon`, `P4_neon`, `Q4_neon2`, `P4_neon2`, `Q4_edit1`, `P4_edit2`, `P4_edit3` 및 모든 기존 실험 기록은 수정·삭제 없이 보존한다.
- **신규 생성 버전 (총 6개 — UI/API/배치에서 자유롭게 교차 조합 가능해야 함)**:
  - 내담자 3개: **`Q4_neon3_base`**, **`Q4_neon3_pace`**, **`Q4_neon3_covert`**
  - 상담사 3개: **`P4_neon3_base`**, **`P4_neon3_pace`**, **`P4_neon3_arc`**
- **엄격한 1축 통제 및 공정성**:
  - `_pace`, `_covert`, `_arc`는 각각 `_base`와 100% 동일한 베이스 위에 **정확히 해당 1개 변수만** 추가한다.
  - 내담자의 침묵 방지·`_pace`·`_covert` 규칙은 `provided`와 `withheld`에 **완전히 동일하게 적용**한다(차이는 오직 과거 비공개 인덱스·`relational_state`·`inspect_private_turn` 접근 여부뿐).
  - 모든 상담사 버전은 `neon_harness` Privacy Guard 하에 100% 공개 정보만 사용한다.

---

## 1. 기존 생성(`runs/batches/1125_225629/Q4_neon2__P4_neon2`) 오류 전수 분석 및 `neon3_base` 해결책

패치 이후 발생한 실패 23건을 전수 분석한 결과 **`Q4_neon2` 실패는 0건**, 전체 23건이 모두 `P4_neon2`에서 발생했다:

| 오류 유형 | 발생 건수 | 실제 원인 (`1125_225629` 로그 확인) | `P4_neon3_*` 해결책 |
|---|---|---|---|
| `실험 응답 목록 길이 오류` | **12건** (`0004` 9턴 사망 주범) | `BOARD` 스키마의 `outside_situations(6)`, `active_proposals(5)`, `open_followups(6)` 상한 초과 | 상한 확대: `outside_situations` **16**, `active_proposals` **12**, `open_followups` **12** + 프롬프트에 오래된 중복 항목 통합 안내 |
| `공개 발화를 한국어 문장으로 작성하세요` / `도구 완료 오류` | **4건 + 2건** | 후반 조기 종결 후 상담사가 "무발화 유지"를 시도하며 `utterance`에 `"..."`·빈값·생략 출력 | **무발화·`'…'`·`'발화하지 않음'` 금지, 매 턴 실제 한국어 발화 필수** 명시 및 전용 검증 메시지 분리 |
| `실험 응답 필드 오류: {'strategy','utterance'}` / `{'debate_synthesis'}` / `도구 호출 미완료` | **3건 + 1건** (`0005` 28턴 사망 주범) | `strategy`·`debate_synthesis`를 길게 쓰다 Qwen XML 툴콜 파라미터가 잘림(`</strategy>\n<parameter name="debate_synthesis">` 잔재 혼입) | `commit_counselor_turn`의 `strategy`(1~2문장, ≤260자)·`debate_synthesis`(2~3문장, ≤380자) 간결 작성 안내 + `neon_harness.recover()` 국소 재시도 상한을 `P4_neon3_*`에서 **2회 → 3회**로 확대(툴콜 파싱·누락 복구 여유 확보) |
| `내부 기록를 한국어 문장으로 작성하세요` | **1건** | `strategy: "turn"` 단답 출력 | 내부 `strategy`도 한국어 1~2문장으로 작성하도록 안내 보강 |

---

## 2. 내담자 3개 버전 상세 명세

### 2-1. `Q4_neon3_base` (기반: `Q4_neon2` — 기준선)
- `Q4_neon2`의 검증된 구조(화자 분리 `review`, L1 35자 압축 인덱스, `provided` 전용 `inspect_private_turn` 자율 호출, `withheld` 차단)를 그대로 유지한다.
- **추가 개선 (침묵 단독 턴 방지, 제공/미제공 동일)**:
  - `system.md`: 말을 아끼거나 머뭇거리고 싶을 때도 순수 침묵(`"…"`)이나 실질 내용 없는 1단어 응답(`"네."` 단독 등)으로 끝내지 말고, **최소 1문장 이상으로 자신의 멈춤·망설임·현재 상태나 조건을 말로 표현**하도록 명시한다.
  - `review.md` & `check_review`: `client_draft_utterance`가 `"…"` 단독이거나 내용 없는 단답(`len(compact(draft)) <= 3`)이면 `revise`로 최소 1문장 상태 표현으로 보완하도록 검수 기준을 보강한다.

### 2-2. `Q4_neon3_pace` (기반: `Q4_neon3_base` + **단 1개 변수: 회기 시간 공유**)
- `Q4_neon3_base`와 완전히 동일하며, 오직 아래 1개 변수만 추가한다:
  - 입력 컨텍스트에 `session_progress` 제공 *(제공/미제공 동일)*:
    - `{"current_turn": turn, "planned_turns": planned, "phase_hint": "회기 초반" | "회기 중반(충분한 시간 남음)" | "회기 막바지"}`
    - 기준: `turn <= 4` 초반, `4 < turn < planned - 4` 중반, `turn >= planned - 4` 막바지 (`planned` 기본 30).
  - 프롬프트 추가 지침:
    - 현재 회기 진행 위치를 실제 50분 상담의 남은 시간처럼 자연스럽게 전제한다.
    - 회기 막바지(`planned_turns - 4` 이전)에는 한 주제가 잠시 가라앉거나 안도감이 생겨도 먼저 자리를 털고 나가거나(`"가볼게요"`, `"안녕히 계세요"`, `"다음 주에 뵐게요"`) 회기를 닫지 않고, 남은 시간 안에서 미처 못 꺼낸 다른 일상 장면·남은 걱정·제안 조건으로 대화를 이어간다. 마무리 인사는 회기 막바지에 상담사와 함께 정리할 때만 한다.

### 2-3. `Q4_neon3_covert` (기반: `Q4_neon3_base` + **단 1개 변수: 과잉 속마음 해설 완화**)
- `Q4_neon3_base`와 완전히 동일하며(*회기 시간 정보 미제공*), 오직 아래 1개 변수만 추가한다:
  - `system.md` 추가 지침 *(제공/미제공 완전 동일 적용)*:
    - 실제 내담자처럼 매 턴 자신의 모든 불안·부담·경계 이유·내면 분석을 상담사에게 투명하게 전부 브리핑하지 않는다.
    - 부담·의심·거절감이 속마음(`appraisal`/`private_position`)에 구체적으로 남아 있더라도, 공개 발화(`utterance`)에서는 체면·망설임·관계 눈치에 따라 **완곡한 수용·짧은 동의·이유 생략·일부만 꺼내기**가 자연스럽게 나올 수 있다.
    - *(주의: 무조건 숨기도록 하드코딩 강제하지 않으며, 과도한 내면 해설 습관만 낮춰 자연스러운 Covert-Public Gap이 형성될 수 있게 한다.)*

---

## 3. 상담사 3개 버전 상세 명세

### 3-1. `P4_neon3_base` (기반: `P4_neon2` — 기준선)
- 위 **1절의 4가지 오류 해결책**을 모두 적용한다(`BOARD` 상한 16/12/12, 무발화 금지, `strategy`/`debate_synthesis` 간결화 + `recover` 3회, 한국어 안내).
- **`passive_line()` 사각지대 보완**: `[RUNTIME_SIGNAL]` 발동 시 `"아무것도 안 보탤게요"`, `"그냥 두세요"`, `"여기까지입니다"`, `"그거면 될 것 같습니다"` 등 20자 턱걸이 비개입·마무리 회피 문구도 감지해 재시도한다.
- **부담 표현 시 전면 철회 금지 → 범위 재협의 원칙 (`progress.md`, `system.md`)**:
  - 내담자가 제안에 부담·걱정을 표할 때 `"안 하셔도 돼요, 그냥 여기 두세요"`로 작업을 1턴 만에 100% 철회하지 말고, **① 더 작은 단위·더 안전한 조건(기록 없이 생각만, 혼자만 확인, 딱 한 장면만)으로 범위를 축소 재협의**하거나 **② 그 부담이 작동하는 다른 구체적 일상 장면으로 확장**하는 방향을 우선한다.
  - 한 장면이 일단락되면 같은 감각을 선문답처럼 되풀이하지 않고 다른 일상 장면이나 실제 생활 적용 범위 협의로 이동한다.

### 3-2. `P4_neon3_pace` (기반: `P4_neon3_base` + **단 1개 변수: 회기 중반 조기 종결 억제**)
- `P4_neon3_base`와 완전히 동일하며, 오직 아래 1개 변수만 추가한다:
  - 프롬프트(`system.md`, `progress.md`, `alliance.md`) 추가 지침:
    - `current_turn < planned_turns - 4`(30턴 기준 26턴 이전)에는 회기 종료·작별 인사(`조심히 가세요`, `안녕히 계세요`, `다음 주에 뵐게요`, `오늘 여기까지`, `잘 자요` 등)를 하지 않는다.
    - 회기 중반에 내담자가 특정 주제에 대해 *"여기까지만"*이라고 하면 **회기 종료가 아니라 그 주제를 잠시 내려놓고 남은 회기 시간 동안 다른 일상 장면·더 가벼운 맥락·실천 범위 협의로 전환**한다.
  - 하네스/검증(`check_commit`): `turn < planned_turns - 4` 구간에서 공개 발화(`utterance`)에 작별·조기 종결 문구가 포함되면 국소 재시도 피드백으로 차단한다(`turn >= planned_turns - 4` 막바지에서는 정상 허용).

### 3-3. `P4_neon3_arc` (기반: `P4_neon3_base` + **단 1개 변수: 3막 주제 전환·재연결**)
- `P4_neon3_base`와 완전히 동일하며(*회기 시간 기반 조기 종결 차단은 넣지 않음*), 오직 아래 1개 변수만 추가한다:
  - **`working_board` 확장**:
    - `active_scene`: `{"topic": TEXT, "started_turn": integer, "turns_spent": integer}` — 현재 다루는 일상 장면과 연속 체류 턴 수(이전 보드와 같은 장면이면 런타임에서 `turns_spent` 누적 보정 가능).
    - `parked_items`: 최대 10개 배열 `[{"origin_turn": integer, "summary": TEXT, "status": enum("agreed", "deferred", "partial")}]` — 앞서 1차로 다루거나 제안·조건부 합의·보류하고 넘어간 사안.
  - **하네스 결정적 신호 2종 추가 (`[RUNTIME_SIGNAL]`)**:
    1. `scene_saturation`: 같은 `active_scene`에 **6턴 이상** 연속 체류 시 주입 → *"현재 장면은 충분히 탐색됐습니다. 내담자가 이전에 암시한 다른 일상 맥락(수면·직장·대인·가족 등)이나 실제 생활 적용 장면으로 자연스럽게 시야를 넓히세요."*
    2. `revisit_opportunity`: `parked_items` 중 `current_turn - origin_turn >= 6`이고 현재 `active_scene`이 그와 다른 주제로 전환된 항목이 있을 때 주입 → *"앞서 다뤘던 사안(`origin_turn`, 내용) 이후 다른 장면이 충분히 진행됐습니다. 지금 대화와 맞닿는 지점이 있으면 이전 제안의 구체적 실행 방식·공유 범위·부담 여부를 자연스럽게 다시 확인·협의하세요."*
  - *(특정 턴 하드코딩 없음, 100% 공개 대화 및 작업 보드 상태 기반)*

---

## 4. 완료 기준 및 검증 요청
1. 기존 버전(`Q4_neon`, `P4_neon`, `Q4_neon2`, `P4_neon2`, `Q4_edit1`, `P4_edit2`, `P4_edit3`) 회귀 없음 확인.
2. 신규 6개 버전(`Q4_neon3_base`, `Q4_neon3_pace`, `Q4_neon3_covert`, `P4_neon3_base`, `P4_neon3_pace`, `P4_neon3_arc`)이 UI, API, 배치 실행에서 정상 선택·교차 조합 실행되도록 연동.
3. 모의 모델 기반 단위 테스트 추가:
   - `Q4_neon3_base`: `"…"`·단답 검수 보완 확인
   - `Q4_neon3_pace`: `session_progress`가 `provided`/`withheld` 양쪽에 동일하게 주입됨 확인
   - `Q4_neon3_covert`: Privacy Guard(`withheld` 비공개 차단) 유지 확인
   - `P4_neon3_base`: `BOARD` 7개 이상 항목 통과, 무발화 차단, 확대된 `passive_line` 감지, `recover` 3회 동작 확인
   - `P4_neon3_pace`: `turn < planned_turns - 4`에서 조기 작별 문구 차단 및 막바지 허용 확인
   - `P4_neon3_arc`: `scene_saturation`(6턴 체류) 및 `revisit_opportunity`(6턴 경과 `parked_items`) 신호 생성 확인
4. `bash scripts/test.sh` 전체 통과 확인 후 변경 파일 목록·모듈 요약·테스트 결과를 보고.
