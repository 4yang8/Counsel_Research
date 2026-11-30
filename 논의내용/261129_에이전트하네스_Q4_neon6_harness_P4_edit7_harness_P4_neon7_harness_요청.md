# 에이전트 하네스 사이드 실험 버전 구현 요청 (`Q4_neon6_harness`, `P4_edit7_harness`, `P4_neon7_harness`)

## 0. 목적 및 절대 준수 원칙
- Codex / Claude Code / Antigravity 같은 최신 프론티어 에이전트 하네스에서 검증되었으나 아직 우리 상담 에이전트에 적용하지 않은 **3대 핵심 하네스 패턴**을 사이드 실험 버전(`*_harness`)으로 구현해 기존 `Q4_neon6 × P4_edit7 / P4_neon7`과 1:1 비교한다:
  1. **점진적 임상 스킬 로딩 (Progressive Disclosure `SKILL.md` 패턴)** — 상담사 전용
  2. **지속 대화 흐름 + 주기적 공개 Compaction (Context Rot 방지 & 맥락 연속성)** — 내담자·상담사 공통
  3. **자율 노트 메모리 패치 (`Auto Memory`: `add / update / resolve`)** — 내담자(`provided` 전용 비공개 노트) & 상담사(공개 임상 노트)
- **신규 버전명 (기존 번호 체계와 분리)**:
  - 내담자: **`Q4_neon6_harness`** (`Q4_neon6` 기반)
  - 상담사 ①: **`P4_edit7_harness`** (`P4_edit7` 기반)
  - 상담사 ②: **`P4_neon7_harness`** (`P4_neon7` 기반)
- **절대 준수 원칙**:
  - 기존 `Q4_neon6`, `P4_edit7`, `P4_neon7` 및 모든 이전 버전·프로필·배치 로그는 **일절 수정·삭제하지 않는다**.
  - 상담사는 전 단계 **공개 대화 전용(Public-Only)** 원칙을 엄수한다.
  - 내담자 `Q4_neon6_harness`에서 **`withheld` 조건에는 과거 비공개 속마음, `episodic_index`의 비공개 필드, `private_notes`, `inspect_private_turn`이 단 하나도 노출되지 않아야 한다** (`provided`와 `withheld`의 공개 대화·Compaction·`speech` 코드 게이트·`review`는 100% 대칭).

---

## 1. 공용 하네스 프리미티브 (`src/runtime/harness_primitives.py`)

### 1-1. 공개 대화 주기적 Compaction (`Public Thread Compaction`)
- 기존 단순 10턴 슬라이딩 윈도우(`WINDOW = 10`)에서 10턴 밖의 공개 맥락이 통째로 잘려나가는 문제를 개선한다.
- 동작 규칙 (내담자 `provided`/`withheld` 및 상담사 모두 **100% 공개 대화만** 입력):
  - `turn <= 14`: 기존 최근 공개 대화 전체를 그대로 유지(압축 없음, 안정적 Prefix 유지).
  - `turn >= 15`이고 마지막 압축 이후 6턴이 경과했거나 아직 압축본이 없을 때(예: `T15`, `T21`, `T27`):
    - **1턴 ~ `(turn - 10)`턴까지의 공개 대화**만 입력받아 경량 1회 structured LLM 호출(`compaction`)로 간결한 공개 회기 요약(`session_compaction`, 최대 450자, 핵심 생활 사건·합의/보류 사항·대화 흐름 중심)을 생성해 체크포인트에 저장한다.
  - 그 외 턴(`T16..20`, `T22..26`, `T28..30`)에서는 새로 압축을 호출하지 않고 **체크포인트에 캐시된 `session_compaction` + 최근 10턴 공개 원문**을 그대로 재사용한다 (안정적 Prefix 유지 → KV-cache 친화 & 맥락 연속성 확보).
- 보안 검사: 압축 입력과 출력 모두 `neon_harness.public_only` 검사를 통과해야 한다.
- trace에 `compaction_triggered` (bool), `compacted_through_turn` (int) 기록.

### 1-2. 자율 노트 패치 엔진 (`apply_note_ops`)
- 매 턴 전체 상태 문자열을 강제로 덮어쓰는 대신, **필요한 항목만 패치(`add` / `update` / `resolve`)**하는 공용 유틸리티를 구현한다.
- 노트 구조:
  - `id`: `"N1"`(내담자) 또는 `"C1"`(상담사) 등 자동/지정 ID
  - `kind`: 허용 enum
  - `content`: 140자 이내 간결한 1문장
  - `origin_turn`: 최초 생성 턴, `updated_turn`: 최근 갱신 턴
  - `status`: `"active" | "resolved"`
  - `resolution_note`: 해소 시 짧은 근거 (80자 이내, `active`일 때는 빈 문자열)
- 연산 스키마 (`note_ops`, 턴당 최대 3개, 빈 리스트 허용):
  - `op: "add"` → 새 `active` 노트 추가 (상한 초과 시 가장 오래된 `resolved`부터 정리, `active`가 상한이면 가장 오래된 항목 교체 경고/정리)
  - `op: "update"` → 기존 `id`의 `content` 갱신 (`updated_turn` 갱신)
  - `op: "resolve"` → 기존 `id`를 `status = "resolved"`로 전환하고 `resolution_note` 기록 (실제 근거 없이 임의 삭제 불가)
- 잘못된 `id`나 스키마 오류는 항목별로 안전하게 검증/무시 또는 재시도 피드백으로 처리해 턴 크래시를 방지한다.

---

## 2. 내담자 신규 버전: `Q4_neon6_harness`
- 위치: `src/client/Q4_neon6_harness/` + `src/client/memory_access/` 카탈로그·레지스트리 등록.
- 기반: `Q4_neon6`의 Anti-Report `speech_input`, 0비용 `check_client_draft` 코드 게이트, 치명 오류 전용 `review`, Pull 도구 루프(`inspect_public_turn`, `provided` 전용 `inspect_private_turn`)를 그대로 계승한다.

### 2-1. `provided` 전용 자율 비공개 노트 (`private_notes`, `Auto Memory`)
- 상한: 최대 **8개** (`active` 우선 유지, `resolved` 최근 3개 유지).
- 허용 `kind`: `boundary` (세운 경계·조건), `tension` (숨긴 부담·불편), `trust` (상담사 존중·안전 경험), `event_memory` (회기 중 떠오른 구체 사건·우려).
- 갱신 시점: 발화 확정 후 `state` 단계에서 기존 4필드 `relational_state`를 억지로 매 턴 덮어쓰는 대신, **`note_ops` (`add`/`update`/`resolve`, 0~3건)** + 35자 `episodic_index`를 출력해 `apply_note_ops`로 누적 관리한다. (기존 다운스트림 로그 호환을 위해 `relational_state` 요약 딕셔너리도 `private_notes`로부터 자동 파생하거나 유지한다.)
- **`provided` vs `withheld` 완전 격리**:
  - `neon_harness.PRIVATE_KEYS`에 `'private_notes'`를 추가한다.
  - `provided`: 2단계 자율 도구 루프에 `private_notes`(active + 최근 resolved)와 `episodic_index`(35자 비공개 요지)가 들어가며, `inspect_private_turn` 사용 가능.
  - `withheld`: `private_notes`는 **빈 상태/미주입**, `inspect_private_turn` 차단, `state`에서 기록은 로그용으로만 저장할 수 있되 다음 턴 입력에는 절대 들어가지 않는다.
- `speech` 단계: `Q4_neon6`와 동일하게 과거 비공개 노트·색인은 차단하고, 이번 턴의 `core_intent`, `keep_unspoken`, `tone_cue` + **공개 `session_compaction` + 최근 10턴 공개 대화**만 전달한다.

### 2-2. 공개 대화 Compaction 적용
- `Q4_neon6_harness`의 `provided`/`withheld` 양쪽 모두 T15/T21/T27에 동일한 규칙으로 공개 `session_compaction`을 생성·유지해 2단계 및 `speech` 입력에 포함한다.

---

## 3. 상담사 임상 스킬 패키지 (`src/counselor/clinical_skills/`)
- 5개의 짧고 충돌 없는 임상 스킬 마크다운 파일(각 8~12줄 이내, 일상 한국어 구어체 유지):
  1. `opening_rapport.md` — 초반 라포·생활 사건 탐색 (1~4턴: 서두르지 않고 생활 장면·감정 파악)
  2. `boundary_attunement.md` — 경계·망설임·부담 신호 수용 및 속도 조절 (압박·왜곡·습관적 후퇴 방지)
  3. `scope_negotiation.md` — 실질적 해석·작은 시도·범위 협의 (기계적 2지선다 및 사소한 규칙 집착 금지)
  4. `life_scene_deepening.md` — 합의 과제 이후 실제 생활 장면·관계·감정·현실 장벽 심화 (`proposal_tuning_saturated` 대응)
  5. `delayed_disclosure_and_closing.md` — 중후반 새로 열린 속마음·가족/관계 이야기 안전 수용 및 자연스러운 회기 마무리
- 공용 로더(`src/counselor/clinical_skills/loader.py`):
  - `skill_catalog()`: 5개 스킬의 `{id, title, when_to_use}` 1줄 목차만 반환 (Progressive Disclosure용)
  - `load_skill(skill_id)`: 검증 후 해당 스킬 본문 문자열 반환

---

## 4. 상담사 신규 버전 ①: `P4_neon7_harness`
- 위치: `src/counselor/P4_neon7_harness/` + `src/counselor/catalog.py` 등록.
- 기반: `P4_neon7`의 `fast`/`full` 조건부 라우팅, `proposal_tuning_saturated` 포화 게이트, 슬림 보드, 2-Round 상호비판(`full`일 때만) + Judge 도구 루프를 계승한다.
- **전 단계 공개 대화 전용(Public-Only)**.

### 4-1. 점진적 임상 스킬 툴 (`load_clinical_skill`)
- Judge 입력에는 5개 스킬 본문을 넣지 않고 **`skill_catalog()`(이름 + 1줄 설명)만** 노출한다.
- Judge 도구 목록에 **`load_clinical_skill(skill_id)`**를 추가한다 (턴당 최대 1회 호출, 선택 호출 — 기본 턴에서 불필요하면 생략 가능, `full` 턴이나 상황 전환 시 Judge가 필요한 스킬 1개만 직접 로드).
- 로드된 스킬 본문은 해당 턴의 도구 결과로만 주입되고 다음 턴 컨텍스트를 영구 오염시키지 않는다.

### 4-2. 자율 공개 임상 노트 툴 (`update_clinical_notes`)
- 상한: 최대 **6개** (`kind`: `client_boundary | life_pattern | agreed_work | open_thread`).
- Judge 도구 목록에 선택 툴 **`update_clinical_notes(ops)`**를 추가한다 (`add`/`update`/`resolve`, 턴당 최대 1회, 변경할 내용이 있을 때만 호출).
- 체크포인트에 저장되어 다음 턴 Judge의 `[Compact State / L1 Index]`에 `public_clinical_notes`로 제공된다.

### 4-3. 공개 대화 Compaction 적용
- `T15`, `T21`, `T27`에 공개 대화 `session_compaction`을 생성·캐시해 `fast`/`full` 및 Judge 입력에 포함 (최근 10턴 공개 원문과 함께 제공).
- Judge 도구 최대 스텝 한도(`MAX_STEPS`)는 `load_clinical_skill` + `inspect_public_turn` + `update_clinical_notes` + `update_working_board` + `commit_counselor_turn`이 막히지 않도록 넉넉하게(예: 7 스텝, 필수 종료 툴 보장) 설정한다.
- trace에 `loaded_skills`, `note_ops`, `compaction_triggered`, `compacted_through_turn` 기록.

---

## 5. 상담사 신규 버전 ②: `P4_edit7_harness`
- 위치: `src/counselor/P4_edit7_harness/` + `src/counselor/rs_variants/` 등록.
- 기반: `P4_edit7`의 `fast`/`full` 조건부 라우팅, `proposal_tuning_saturated` 포화 게이트, 간결한 프롬프트 구조를 계승한다.
- **전 단계 공개 대화 전용(Public-Only)**.

### 5-1. 결정론적 온디맨드 임상 스킬 주입 (`select_clinical_skill`)
- `P4_edit7`은 도구 루프가 아닌 순차 파이프라인이므로, 파이썬 라우터가 `working_board` + `route_reasons` + `proposal_tuning_saturated` + `session_progress`를 보고 **해당 턴에 가장 적합한 스킬 1개**만 결정론적으로 로드해 `[Active Clinical Skill]` 슬롯에 주입한다:
  - `turn >= planned_turns - 3` → `delayed_disclosure_and_closing`
  - `proposal_tuning_saturated` 발생 → `life_scene_deepening`
  - `proposal_boundary` 또는 내담자 경계/망설임 신호 → `boundary_attunement`
  - `route == 'full'` (새 제안/정체/재방문) → `scope_negotiation`
  - `turn <= 4` → `opening_rapport`
  - 그 외 `fast` 일반 턴 → `life_scene_deepening`
- 매 턴 1개의 짧은 스킬(8~12줄)만 들어가므로 프롬프트 비대화·지시 충돌을 피한다.

### 5-2. 자율 공개 임상 노트 + 공개 대화 Compaction
- `working_board` 단계 스키마에 선택 필드 `note_ops` (`add`/`update`/`resolve`, 0~3건, 빈 배열 허용)를 추가해 `public_clinical_notes`(최대 6개)를 갱신하고 다음 턴 및 `draft`에 전달한다.
- `T15`, `T21`, `T27`에 동일한 공개 대화 `session_compaction`을 생성·캐시해 `working_board` 및 `draft`(및 `full` 후보)에 전달한다.
- trace에 `loaded_skills`, `note_ops`, `compaction_triggered`, `compacted_through_turn` 기록.

---

## 6. Trace 진단 스크립트 확장 (`scripts/diagnose_batch_traces.py`)
- 기존 배치(`1127_172914`, `Q4_neon6`/`P4_edit7`/`P4_neon7`)와의 100% 호환을 유지하면서, `_harness` 배치에 대해서는 다음 요약 지표도 함께 출력한다:
  - 상담사 `loaded_skills` 분포(스킬별 사용 비율)
  - `compaction` 발생 횟수
  - 내담자/상담사 `note_ops` 건수 (`add`/`update`/`resolve`) 및 최종 active/resolved 노트 수 (`withheld` 비공개 노트 주입 0 검증 포함)

---

## 7. 검증 및 완료 기준
1. 기존 `Q4_neon6`, `P4_edit7`, `P4_neon7` 및 모든 이전 버전·기존 테스트가 100% 그대로 통과할 것.
2. 신규 단위 테스트 추가 및 통과:
   - `harness_primitives`: `apply_note_ops` (`add`/`update`/`resolve`·상한 정리·잘못된 ID 방어), 공개 Compaction 트리거 시점(`T15`/`T21`/`T27`) 및 `public_only` 격리.
   - `Q4_neon6_harness`: `withheld`에서 `private_notes`·`inspect_private_turn` 완전 차단(`PRIVATE_KEYS` 검증 포함), `provided`에서 `note_ops` 누적·해소 동작, `speech` 비공개 격리 및 코드 게이트 유지, 카탈로그/UI 등록 정상.
   - `P4_neon7_harness` & `P4_edit7_harness`: 5개 `clinical_skills/*.md` 로딩 및 카탈로그 노출, `load_clinical_skill`/`update_clinical_notes` 동작, `fast`/`full` 라우팅 + `proposal_tuning_saturated` 유지, 공개 전용 격리, 카탈로그/UI 등록 정상.
   - `scripts/diagnose_batch_traces.py`: `_harness` 목 trace 및 기존 배치 정상 실행.
3. 완료 후 변경 파일 목록과 테스트 통과 결과를 보고할 것.
