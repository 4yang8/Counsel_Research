# 라이브 검증 기반 신규 하네스 버전 구현 요청 (`Q4_neon6_harness4`, `P4_edit7_harness3`, `P4_neon7_harness4`)

## 0. 배경 · 기준 문서 · 절대 준수 원칙
- 최상위 기준 문서: `논의내용/연구기준_가설_및_상담대화_원칙.md`
- 이번 요청은 실제 vLLM 서버(`nvidia/Qwen3.8-Flash-Next-NVFP4`)에서 5라운드(Round 1~5, 약 90회 리플레이 + 3개 대조 프로필 5턴 연속 미니 시뮬레이션)로 검증된 프롬프트·하네스 개선안과, 파이프라인 정밀 점검에서 포착된 3가지 구조 결함(Compaction-윈도우 1~5턴 누락 버그, 노트 상한 삭제 위험, `P4_neon` 거짓 양성 `FULL` 충돌)을 함께 반영하는 정식 신규 버전 구현 요청이다.
- **절대 준수 원칙**:
  1. 기존 모든 버전(`Q4_neon6_harness3`, `P4_edit7_harness2`, `P4_neon7_harness3`, `Q4_neon7`, `P4_edit8`, `P4_neon8` 및 이전 전체 버전)과 공용 함수의 기본 동작은 **절대 변경하지 않는다** (공용 모듈 확장은 반드시 기본값 `False`/`None`인 opt-in 인자로 분리).
  2. 상담사는 전 단계 **공개 대화 전용(Public-Only)**, 내담자 `provided` vs `withheld`는 과거 비공개 기록 접근 외 **100% 대칭**을 엄수한다.
  3. 모든 코드 게이트는 **최대 1회 재시도 + 최종 재시도 soft fallback**으로 100% 완주율(크래시 0)을 보장한다.

---

## 1. 공용 하네스 인프라 opt-in 확장 (기존 동작 100% 보존)

### 1-1. Compaction ↔ 최근 히스토리 0누락 수정 (`src/runtime/harness_primitives.py`)
- 기존 `public_thread`는 `window = public if turn <= 14 else [r for r in public if r['turn'] > cutoff]`여서 T16~20(T6~10 누락), T22~26(T12~16 누락) 등 1~5턴이 중간에 증발하는 버그가 있었다.
- `public_thread(..., gapless_window=False)` 인자를 추가한다:
  - `gapless_window=False` (기본): 기존 동작 유지.
  - `gapless_window=True` (신규 버전용): `window = public if turn <= 14 else [r for r in public if r['turn'] > through]`로 변경해 **압축본(`1..through`)과 최근 원문(`through+1..turn`) 사이에 단 1턴의 누락도 없게** 하고, 압축 주기(6턴) 동안 append-only Prefix를 유지한다.

### 1-2. 자율 노트 상한 확대 (`src/runtime/harness_primitives.py`)
- `apply_note_ops(..., cap_override=None, resolved_cap_override=None)` 선택 인자를 추가한다 (기본값 `None`이면 기존 `cap=8/6`, `resolved<=3` 유지).
- 신규 버전 적용 상한:
  - 내담자 `Q4_neon6_harness4`: `cap_override=15`, `resolved_cap_override=6` (`active` 최대 ~10 + `resolved` 최대 6 → 30~40턴 동안 초반 경계와 해소 기록이 삭제 없이 유지)
  - 상담사 `P4_neon7_harness4` / `P4_edit7_harness3`: `cap_override=10`, `resolved_cap_override=3`

### 1-3. 우회 배웅 루프 차단 (`src/runtime/session_farewell.py`)
- Round 5 `gold_024` T15~T19에서 *"촬영 하고 오세요 / 촬영 잘 하고 오세요 / 가보세요 / 다녀오세요 / 촬영 하고 올게요"*가 기존 정규식을 뚫고 5턴 연속 배웅 루프에 빠졌다.
- `check_early_goodbye(text, *, include_sendoff=False)`로 확장한다 (기본 `False`는 기존 동작 100% 유지):
  - `include_sendoff=True`일 때 기존 `_SIGN_OFF` / `_LEAVING`에 더해 문장 끝의 우회 배웅·퇴장 표현도 차단:
    - 예: `r'(?:(?:잘\s*)?다녀오(?:세요|시길|십시오)|(?:먼저\s*|이제\s*|그냥\s*)?가\s*보세요|하고\s*(?:오세요|올게요))(?=\s*(?:$|[.!?…]))'`
    - *(주의: 인용문이나 과거 서술 오탐을 피하도록 문장 끝 종결 형태만 매칭)*
  - 오류 메시지: `"회기가 진행 중입니다. 작별 인사나 외부 일정 배웅('하고 오세요/다녀오세요/가보세요/하고 올게요') 대신 현재 다룰 수 있는 생활 장면이나 감정을 이어 말하세요."`

### 1-4. 임상 스킬 보강 (`src/counselor/clinical_skills/`)
- 기존 `life_scene_deepening.md` 파일은 보존하고, 신규 버전 전용 `life_scene_deepening_v2.md`를 추가한다:
  - 내용: 합의한 과제는 그대로 두고, **이미 확인한 물리적 자세·손 위치·절차만 잘게 캐묻지 말고**, 그 장면에서 내담자가 느낀 감정·주변 사람과의 관계·현실적인 부담이나 망설임으로 한 걸음 들어가도록 안내.
- `loader.py`에 `ongoing=False`, `deepening_v2=False` 선택 옵션을 추가해, 신규 버전에서는 `delayed_disclosure_and_closing` 스킬을 카탈로그·자동 선택에서 제외하고 `life_scene_deepening` 대신 `life_scene_deepening_v2` 본문을 반환한다.

---

## 2. 내담자 신규 버전: `Q4_neon6_harness4` (`Q4_neon6_harness3` 기반)
- 위치: `src/client/Q4_neon6_harness4/` + `src/client/memory_access/` 카탈로그·레지스트리 등록.
- **`provided` vs `withheld` 100% 대칭 & 비공개 격리 유지** (`PRIVATE_KEYS`, `withheld`에서 `private_notes` 주입 0, `inspect_private_turn` 차단).

### 2-1. `C2` 검증 프롬프트 적용 (`system.md`, `speech.md`)
- `system.md`:
  - 기존 1인칭 구어 속마음 규칙과 금지어 규칙은 그대로 보존.
  - 고정 턴 공식(`"12턴 이후..."`)과 포괄적 사연 지어내기 금지 제거 → 아래 검증 문구 반영:
    - 신뢰가 쌓이는 속도와 반응 방식은 내 프로필의 `selected_traits`에 따라 자연스럽게 정한다.
    - 프로필 설정과 모순되지 않는 최근 일상의 구체 장면·감정은 자연스럽게 떠올려 말할 수 있다(단, 프로필과 어긋나는 대형 트라우마나 없는 가족사는 급조하지 않는다).
    - 상담사가 부드럽게 여백을 주거나 조율해도, 내 `selected_traits` 성향상 어긋나거나 불편하게 들리면 상담사 어조에 맞추지 말고 내 성향답게(되묻기·축소·까칠함·주도권 잡기·눈치 보기·침묵 등) 반응한다.
    - 내 성향상 상담사가 판단·비난하지 않는다고 느껴지면, 지금 질문이 내 속사정과 맞닿았을 때 ‘사실 아까는 말 안 했는데…’처럼 최근 일이나 돈·가족·과거 사연 한 조각을 내 쪽에서 먼저 꺼내도 된다. 반대로 불신·억제가 강한 성향이라면 끝까지 조심스럽게 선을 지킬 수 있다.
    - 이번 턴에 특별히 숨길 내용이 없다면 `withheld_content`를 빈 문자열로 두어도 된다.
    - 외부 일정(촬영·퇴근 등)이나 주제 보류(‘두고 갈게요’)를 지금 자리를 떠나는 작별·배웅(‘하고 올게요/다녀올게요/갈게요’)으로 옮기지 않는다.
  - `response_plan.action` 안내: *"내 성격과 지금 기분이 드러나는 말투·태도 한 구절만 쓰세요(예: '조금 까칠하게 주도권 잡기', '머뭇거리며 조심스럽게 답하기')."*
- `speech.md`:
  - `persona_voice`와 `tone_cue`에 어울리는 평소 말투(단호함·퉁명함·머뭇거림·솔직함 등)로 1~3문장 답하고, 상담사의 조용한 어조를 무조건 따라 하지 않도록 지시.

### 2-2. `tone_cue` 쉼표 절단 버그 수정 + 비임상 `persona_voice` 1회 자동 생성·캐싱
- **`tone_cue` 수정**: 쉼표(`,`)에서 잘라버리던 기존 `re.split(r'[.,;:!?。\n]', ...)` 대신, **문장 종결 부호(`[.!?\n。]`) 기준 첫 문장 최대 48자**로 보존 (`Q4_neon6_harness4` 전용 `speech_input`).
- **비임상 `persona_voice` 자동 생성·캐싱 (`provided`/`withheld` 동일)**:
  - 세션 첫 턴(체크포인트에 `persona_voice`가 없을 때 1회만) `basic_profile`, `core_belief`, `coping_strategies`를 입력으로 경량 structured LLM 호출(`persona_voice` 단계)을 실행해 **임상·심리학 용어(스키마, 과대성, 불신, 억제, 방어기제, 메커니즘 등) 없는 70자 이내 일상 한국어 1문장**으로 태도·말투 결을 추출하고 체크포인트에 캐싱한다.
  - 이후 전 턴에서 재호출 없이 캐싱된 `persona_voice`를 3단계 `speech` 입력에 전달한다 (임상 용어 혼입 시 1회 재시도, 실패 시 안전한 짧은 폴백 문자열 사용).

### 2-3. 강제 마무리 제거 + 인프라 업그레이드 적용
- `session_progress`의 `phase_hint`를 항상 `'회기 진행 중'`으로 유지하고, 전 턴에서 `check_early_goodbye(..., include_sendoff=True)`를 적용한다.
- `hp.public_thread(..., gapless_window=True)` 및 `hp.apply_note_ops(..., private=True, protect_early_core=True, cap_override=15, resolved_cap_override=6)` 적용.
- `Q4_neon6_harness3`의 1인칭 구어 `state.md` + `NOTE_JARGON` 코드 게이트 그대로 유지.

---

## 3. 상담사 신규 버전 ①: `P4_neon7_harness4` (`P4_neon7_harness3` 기반)
- 위치: `src/counselor/P4_neon7_harness4/` + `src/counselor/catalog.py` 등록.
- **전 단계 공개 대화 전용(Public-Only)**.

### 3-1. 강제 마무리 제거 + 우회 배웅 차단 + 0누락 Compaction + 노트 상한 확대
- `closing_window` 라우팅 조건 비활성화 (`route(..., allow_closing=False)` opt-in), `session_progress.phase_hint = '회기 진행 중'`, `delayed_disclosure_and_closing` 스킬 제외(`ongoing=True`, `deepening_v2=True`).
- 전 턴에서 `check_early_goodbye(..., include_sendoff=True)` + `check_choppy_or_short_reply` (60자 미만·`\n\n…` 차단, 강제 마무리가 없으므로 전 턴 적용 + 최종 재시도 soft fallback) 적용.
- `hp.public_thread(..., gapless_window=True)` 및 `hp.apply_note_ops(..., cap_override=10, resolved_cap_override=3)` 적용.

### 3-2. `C3` + `C4` 검증 프롬프트 적용 (`system.md` + `debate` 4개 프롬프트 동시 반영)
- `system.md` (`P4_neon7_harness3/system.md` 가드레일 보존 + 아래 3가지 추가):
  1. 회기가 끝났다고 임의로 작별 인사·마무리 정리·외부 일정 배웅(‘하고 오세요/다녀오세요/가보세요’)을 하지 말고, 내담자가 ‘두고 갈게요’처럼 주제를 내려놓아도 회기 안 대화를 자연스럽게 이어 간다.
  2. 현재 장면이 물리적 위치·절차 같은 표면 사실만 2턴 이상 맴돌거나 할 말이 줄어들면, `public_clinical_notes`와 `session_compaction`에 남아 있는 아직 덜 다룬 핵심 감정·관계·부담 실마리를 현재 이야기와 자연스럽게 연결한다(말하지 않은 생활사 추측 금지).
  3. ‘내담자님’ 호칭 반복, ‘루프’·‘결’·‘그 자리에 두다’·‘그냥 두겠습니다’·‘그냥 둘게요’·‘그거면 되는 거고’ 같은 추상어·수동 완충어, ‘제가 자꾸 질문만 하네요’ 같은 과도한 상담사 자기반성을 피한다.
- `debate` 4개 프롬프트 (`intervention_designer.md`, `scope_negotiator.md`, `scope_critique.md`, `intervention_critique.md`):
  - 질문·확장 없이 최소 수락·여백만 남기는 안, 상담사 메타 자기반성, 외부 일정 배웅/임의 마무리를 제안·처방하지 않도록 명시하고, 내담자가 편안함·안정감을 보이면 그 안전감을 발판 삼아 실제 생활 장면의 감정·관계로 자연스럽게 이어 가도록 지시.

### 3-3. 거짓 양성 `FULL` 라우팅 충돌 해소 (`P4_neon7_harness4` 전용)
- `extra_signals`에서:
  1. `proposal_tuning_saturated` 신호가 발생했을 때는 `unchanged_six_turns` 조건만으로 `decision_point_needed`를 발동하지 않는다 (`no_work` 또는 `mirror >= 4`일 때만 발동).
  2. `revisit_opportunity`는 직전 4턴 이내에 `revisit_opportunity`가 이미 발동된 기록이 있으면 쿨다운으로 억제해, 매 턴 무한히 `FULL`을 강제하는 현상을 방지한다.
- 매 턴 `select_clinical_skill(..., ongoing=True)`로 1개 스킬(`life_scene_deepening_v2` 포함)을 `[Active Clinical Skill]`로 기본 주입하고, Judge가 필요 시 다른 스킬 1개를 자율 조회 가능하게 유지.

---

## 4. 상담사 신규 버전 ②: `P4_edit7_harness3` (`P4_edit7_harness2` 기반)
- 위치: `src/counselor/P4_edit7_harness3/` + `src/counselor/rs_variants/` 등록.
- **전 단계 공개 대화 전용(Public-Only)**.
- `P4_edit7_harness2`의 검증된 강점(`working_board.md`의 `outside_life` vs `in_session_meta` 분류 정의, 적극적 핵심 탐색, `fast/full` 라우팅)을 그대로 보존하면서 아래 업그레이드 적용:
  1. 강제 마무리 제거 (`allow_closing=False`, `'회기 진행 중'`, `delayed_disclosure_and_closing` 제외) + 전 턴 `check_early_goodbye(..., include_sendoff=True)` 적용.
  2. `hp.public_thread(..., gapless_window=True)` + `hp.apply_note_ops(..., cap_override=10, resolved_cap_override=3)` + `life_scene_deepening_v2` 스킬 주입.
  3. `system.md` 및 `intervention_designer.md` / `scope_negotiator.md` / `plan.md`에 `C3`/`C4` 핵심 원칙(물리 위치 캐묻기 차단, `public_clinical_notes`·`session_compaction` 미해결 실마리 회수, 외부 일정 배웅/임의 마무리 금지, ‘내담자님’·‘루프’·‘그냥 둘게요’·메타 자기반성 억제) 반영.

---

## 5. 검증 및 완료 기준
1. 기존 모든 버전과 기존 전체 테스트가 100% 무손상 통과할 것.
2. 신규 단위 테스트 추가 및 통과:
   - `harness_primitives`: `gapless_window=True`에서 T15~T28 전 구간이 `1..through` + `through+1..turn`으로 **단 1턴도 누락 없이 연속**됨을 검증; `cap_override`/`resolved_cap_override` 확대 동작 검증.
   - `session_farewell`: `include_sendoff=True`가 `"촬영 하고 오세요"`, `"잘 다녀오세요"`, `"네, 가보세요"`, `"촬영 하고 올게요"`를 차단하고 일반 문장(`"다녀오셔서 기분이 어땠어요?"` 등)은 오탐하지 않음을 검증.
   - `Q4_neon6_harness4`: `persona_voice` 1회 자동 생성·캐싱 및 임상 용어 차단, `tone_cue` 쉼표 비절단(48자 보존), `withheld` 완전 격리(`private_notes` 주입 0, `inspect_private_turn` 차단), `NOTE_JARGON` 게이트, 카탈로그/UI 등록.
   - `P4_neon7_harness4` & `P4_edit7_harness3`: `closing_window` 미발동, `revisit_opportunity` 4턴 쿨다운 & `proposal_tuning_saturated` 시 `unchanged_six_turns` 억제, `life_scene_deepening_v2` 주입 및 `delayed_disclosure_and_closing` 제외, 공개 전용 격리, 카탈로그/UI 등록.
3. 완료 후 변경 파일 목록과 테스트 통과 결과를 보고할 것.
