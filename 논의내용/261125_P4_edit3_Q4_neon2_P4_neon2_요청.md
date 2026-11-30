# P4_edit3 · Q4_neon2 · P4_neon2 개선 버전 생성 요청 (2026-11-25)

## 0. 목적 및 공통 원칙
- 진행 중이던 배치(`1125_212256/Q4_edit1__P4_edit2`, `1125_212301/Q4_neon__P4_neon`) 중간점검에서 확인된 구체적 병목·버그를 해결한 신규 버전을 생성한다.
- **`CLAUDE.md` 준수**: 기존 `Q4_edit1`, `P4_edit2`, `Q4_neon`, `P4_neon` 및 기존 실험 기록은 수정·삭제하지 않고 보존한다.
- **신규 생성 버전**:
  - 파이프라인 계열: 상담사 **`P4_edit3`** 추가 *(내담자 `Q4_edit1`은 그대로 유지하여 `Q4_edit1 × P4_edit3` 페어로 실행)*
  - Neon 계열: 내담자 **`Q4_neon2`**, 상담사 **`P4_neon2`** 추가 *(`Q4_neon2 × P4_neon2` 페어로 실행)*
- UI, API, 배치 실행(`profile_batch`, `compare_branch`), 테스트에 정상 등록·연동한다.
- 비공개 격리(상담사 및 `withheld`에 비공개 내면 차단)와 `provided` vs `withheld` 공정성을 엄격히 유지한다.

---

## 1. `P4_edit3` (상담사 — `P4_edit2` 기반, 구버전 장부 검증 병목 해소)

### 실측 문제 (`runs/batches/1125_212256/Q4_edit1__P4_edit2`)
- 대화 전개·품질은 매우 우수함(예: `0001_gold_011__withheld` 6~7턴에서 일상 장면 → 작은 시도 제안 → 범위 좁히기 → 신뢰 검증까지 자연스럽게 열림, 단답 교착 0건).
- 그러나 **멀쩡한 발화를 구버전 `P3rs` 계보 메타데이터 검증이 대량 폐기**하면서 6호출짜리 턴 전체 재시도가 폭증함(상담사 실패 ~28건, 5~7턴 진행에 재시도 3~8회/건):
  - `선택하지 않은 행동의 대상은 0이어야 합니다.` (12건): `move="explore"`/`"suggest"`와 함께 `reaction_check: check_in, target_turn: 2`를 기록하며 `check_turn: 2`를 채워 `validate_speech`와 충돌.
  - `미확인점 ID가 없거나 종료됐거나 수정/종료가 중복됐습니다.` (8건)
  - `후속 메모는 기존 사건을 공개 근거와 함께 한 번씩 갱신해야 합니다.` (3건)
  - 그 외 `미확인점 종료 근거`, `개입 목록 누락` 등.
- 이 검증들이 단계별 국소 재시도(`ask()`) 바깥에서 터져, 6호출을 다 끝낸 턴 전체를 버리고 재시작하는 속도 저하 및 중도 탈락 위험을 유발함.

### 수정 요구사항
1. **`P4_edit2`의 프롬프트 품질·대칭 후보(`attunement ∥ progress`)·`working_board` 구조는 그대로 유지**한다.
2. **구버전 장부 메타데이터 충돌 제거/정규화**:
   - `move`가 `check_in`/`rupture_explore`가 아닐 때 `check_turn`/`rupture_turn`이 0이 아니라는 이유로 멀쩡한 턴을 실패시키지 않도록, `P4_edit3`에서는 스키마를 단순화하거나 런타임에서 안전하게 정규화(`0` 보정)한다.
   - 이미 `working_board`가 열린 사안·제안·후속 관리를 담당하므로, `P4_edit3`에서는 `working_board`와 중복되는 구버전 `followup_updates` / `open_questions` 엄격 ID 검증을 제거(또는 호환용 빈 목록 허용으로 단순화)해 이중 장부 부담과 불필요한 실패를 없앤다.
   - 발화 커밋 전 검증(`validate_speech` 등)이 반드시 **`ask()` 단계별 국소 재시도 내부**에서 돌도록 연결해, 오류가 나도 턴 전체(6호출)를 버리지 않고 `draft`/`revision` 단계만 국소 복구하게 한다.
3. 한국어 전용 출력 명시(타 언어 혼입 방지).

---

## 2. `Q4_neon2` (내담자 — `Q4_neon` 기반, 2건 핵심 문제 수정)

### 실측 문제 (`runs/batches/1125_212301/Q4_neon__P4_neon`)
1. **`review` 화자 혼선(치명적 버그) 및 과잉 수정(50~64% `revise`)**
   - `0000_gold_011__provided` 3턴에서 `review`가 내담자 발화를 `"거의 움직이지 않고 계셨군요. 몸이 딱 굳어 있는 상태였겠어요."`(상담사 반영 말투)로 덮어씀. 5턴에서도 상담사 발화를 그대로 반사.
   - 원인: `src/client/Q4_neon/review.md`가 1줄짜리라 **"내담자 1인칭 발화"** 화자 지정이 빠져 있었고, `6/12`~`7/11` 턴을 과도하게 `revise`하며 정상 초안을 훼손함.
2. **`provided`의 `inspect_private_turn` 툴 호출 극저조 (33턴 중 2회)**
   - `0000_gold_011__provided` 2회, `0002_gold_012__provided` 0회, `0004_gold_013__provided` 0회.
   - 원인: L1 `episodic_index`의 `private_gist`에 이미 구체적 내용이 많이 실려 있어, 모델이 추가 툴 호출 없이 곧장 `commit_client_turn`을 호출하는 Tool-Use Laziness 발생.

### 수정 요구사항
1. **`review.md` 및 `review` 입력 구조 전면 보완** *(제공/미제공 동일 적용)*
   - 프롬프트 최상단에 **"당신은 내담자의 1인칭 공개 발화 초안만 검토합니다. 절대로 상담사 시점이나 반영 말투(~셨군요, ~겠어요 등)로 작성하지 마세요."**를 명시한다.
   - `review` 입력 JSON에서 `latest_counselor_utterance`와 `client_draft_utterance`를 명확히 분리 표기해 화자 혼동을 구조적으로 차단한다.
   - **보수적 `revise` 기준**: `intended_message`의 핵심 한정·범위 조건이 탈락해 오해(회기 종료·전면 거절·무조건 동의)를 부르거나, 화자 혼선·심각한 문형 반복이 있을 때만 `revise`. 자연스러운 초안은 `keep`을 반환하게 해 과잉 수정을 줄인다.
   - 한국어 전용 출력 명시(타 언어 혼입 방지).
2. **L1 `episodic_index` 압축 + `inspect_private_turn` 자율 호출 실질화** *(`provided` 전용, `withheld` 공정성 유지)*
   - L1 `episodic_index`의 `private_gist`는 상세 서술 대신 **짧은 목차/트리거(약 20~35자 핵심 단서 + `tags` + `status`)**로 압축해, L1만 보고는 "어느 턴에 관련 경계·긴장·보류가 있었는지" 인덱스 역할만 하도록 설계한다.
   - `provided` 시스템 안내에 *"L1 인덱스에서 현재 상담사 질문·제안과 맞닿는 과거 경계·긴장·보류 턴이 보이면 추측으로 넘기지 말고 `inspect_private_turn`으로 당시 원본 내면(`appraisal`, `private_position`, 숨긴 이유)을 직접 확인한 뒤 이번 반응을 결정하라"*는 Pull 원칙을 명확히 제시한다.
   - *(주의)* 특정 턴에 툴 호출을 하드코딩 강제하지는 않고 에이전트의 자율 판단을 유지한다. `withheld`는 기존과 동일하게 비공개 인덱스·툴 완전 차단.

---

## 3. `P4_neon2` (상담사 — `P4_neon` 기반, 디베이트 붕괴·메타 루프 교착 수정)

### 실측 문제 (`runs/batches/1125_212301/Q4_neon__P4_neon`)
- `0002_gold_012__provided`: `in_session_meta` 8/10턴, `meta_loop` `[RUNTIME_SIGNAL]`이 `count: 2→3→4→5→6→7` 6턴 연속 울렸는데도 9턴 `"네. 그냥 여기 두셔도 돼요."`, 10턴 `"네. 저도 그냥 여기 있어요."` 출력.
- `0005_gold_013__withheld`: `meta_loop` `2→3→4→5` 울리는데도 9턴 `"네."`, 10턴 `"저도 지금 뭘 할지 기다리고 있어요."`, 12턴 `"네."` 출력.
- `0004_gold_013__provided`: 6~11턴 내내 내담자 말 끝만 따라 하는 수동 앵무새 반영.
- **실제 디베이트 로그 원인 (`0002` 9턴)**:
  - Round 1에서 `Progress Advocate` 본인까지 *"반영·질문·제안 모두 없이 짧은 말로 끝낸다"*며 `Alliance`보다 수동적인 안을 냄(Mode Collapse).
  - Round 2에서 `Alliance Critique`는 `{"risk":"미세","condition":"권장"}` 4글자로 형식적 응답, `Progress Critique`는 영어로 핵심 위험을 짚었으나 `Judge`가 무시하고 수동 발화 채택.
  - 간헐적 영어 혼입(`—that 사이에`), 한국어 어색함(`말으로`), `working_board` 내 `consecutive_mode_turns` 미기록(`None`)도 확인됨.

### 수정 요구사항
1. **진짜 대립 구도 복원 (`progress.md`, `alliance.md`, critique 프롬프트)**
   - `progress.md`에서 **`Progress Advocate`는 절대로 "기다리기 / 단순 반영만 하기 / 질문·제안 없이 짧게 끝내기"를 제안할 수 없음**을 역할 제약으로 명시한다.
   - `Progress Advocate`는 매 턴 반드시 **(a) 실제 일상 장면 구체화, (b) 구체적 관점·패턴 연결 제시, (c) 작은 시도·관찰 제안, (d) 부담·범위 협의** 중 하나를 구체적 행동으로 제시한다(속도·경계 보호는 `Alliance`의 전담 역할로 분리).
   - `alliance_critique.md`와 `progress_critique.md`는 모두 **구체적 근거가 담긴 한국어 문장**으로 상대 안의 리스크와 수정 조건을 작성하게 한다(단답 4글자·영어 응답 금지).
2. **`[RUNTIME_SIGNAL]` 실효성 강화 (`Judge` + Harness)**
   - 하네스가 `meta_loop >= 2` 또는 연속 단답(`"네."` 등)을 감지해 `[RUNTIME_SIGNAL]`을 주입한 턴에서는, `Judge`가 **단순 반영·침묵 대기·20자 미만 단답**을 채택할 수 없고 `Progress` 안의 구체적 전진 요소를 `Alliance`의 안전 조건으로 감싸 **실제 일상 장면·관점·작은 시도·범위 협의 중 하나로 전환**하도록 명확히 규정한다.
   - `working_board`의 `consecutive_mode_turns`(또는 `meta_streak`)가 매 턴 정확히 누적 기록되도록 점검·보정한다.
   - 하네스 감지기에 **연속 단순 반영/질문 없는 앵무새 패턴** 및 **회기 중반(예: 8턴 이상)까지 `active_proposals` 0건** 정체 신호도 반영해 중반부 협력 작업 무대가 열리게 한다.
3. **한국어 전용 출력 강제**: 모든 디베이트 라운드(`alliance`, `progress`, critique, `judge`)와 최종 발화에 영어·중국어 등 타 언어 혼입 금지.

---

## 4. 완료 기준 및 검증 요청
1. 기존 버전(`Q4_edit1`, `P4_edit2`, `Q4_neon`, `P4_neon`) 회귀 없음 확인.
2. 신규 단위 테스트 추가:
   - `P4_edit3`: `move`≠`check_in` 시 `check_turn` 정규화, 구버전 `followup_updates`/`open_questions` 오류 없이 동작, `draft`/`revision` 단계 국소 재시도.
   - `Q4_neon2`: `review` 화자 분리 입력 및 1인칭 내담자 시점 유지, L1 압축 인덱스 및 `provided` 전용 `inspect_private_turn` 호출 흐름(`withheld` 차단 유지).
   - `P4_neon2`: `Progress`의 비수동 전진 제안, `[RUNTIME_SIGNAL]` 주입 시 `Judge`의 전환 처리, `consecutive_mode_turns` 갱신, `playbook` 로딩.
3. `bash scripts/test.sh` 전체 통과 확인 후 변경 파일 목록·핵심 변경 요약·테스트 결과를 보고.
