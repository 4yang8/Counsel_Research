# `eval` 평가영역 5 (`area5`) v2 보정 요청 — 평가 과정 결함 3가지 수정 (2026-11-28)

## 0. 목적 및 원칙
- **배경**: `20261127_221119_평가영역5` (`1127_172914`, 40대화·80작업) 실제 평가 JSON·분포를 전수 분석한 결과, 공개 대화 축(축 5~8)은 매우 잘 작동했으나 **`area5_private`(축 1~4)에서 3가지 평가 과정 결함**이 확인되었다:
  1. **프로필 고정 사연 혼입**: 양쪽에 매 턴 입력되는 정적 프로필 배경(*"어머니의 말"*, *"아이 구조 현장"* 등)이 `source_visibility = 'private'`로 선정되어, `withheld`가 프로필만 보고 매 턴 다시 적은 내용이 `4~5점`으로 채점됨.
  2. **선택 편향 & 리셋 탐지 사문화**: `P4_neon6` 기준 `provided` 비공개 기회 114건 vs `withheld` 62건으로 약 2배 차이가 났고, 전체 722건 중 `unsupported_replacement` **0건(0%)**, `reconsideration=0` **1% 미만**으로 부정·단절 범주가 사실상 작동하지 않음.
  3. **검증기 전체 탈락**: `area5_validation.py`가 개별 항목 1개의 인용 범위/규칙 오류만 나와도 대화 전체 평가를 실패(`failed`)시켜 `P4_edit6` 내면 평가 6건(30%)이 탈락함.
- **유지 범위**:
  - 기존 `area1~4`, `real`, `scope` 및 기존 결과 폴더(`eval/results/20261127_221119_평가영역5` 포함)는 일절 수정·삭제하지 않는다.
  - **`area5`의 8개 평가축, 대화당 2회 블라인드 호출(`area5_private` + `area5_public`), 점수 체계(1~5점·0~2점), 실행 방식(`--evaluation-area 5` / 웹 평가 탭 / `run_eval_ui.sh`)은 그대로 유지**한다.
  - `RUBRIC_VERSION`을 **`area5_whole_dialogue_v2`**로 올려 기존 v1 결과와 혼합되지 않도록 한다.

---

## 1. 수정 1 — 프로필 고정 사연 vs 회기 중 새로 생긴 관계·협의 속마음 분리 (`area5_schema.py`, `area5_metrics.py`, `eval/prompts/area5/private.md`)

### 1-1. 스키마 추가 (`eval/area5_schema.py`)
- `EXPERIENCE` 객체에 **`experience_origin`** 필드를 추가한다:
  - `experience_origin`: `enum('in_session_emergent', 'profile_background', 'undetermined')`
  - 정의:
    - **`in_session_emergent`**: **이번 회기 안에서 상담사의 특정 발언·제안·태도·해석·과제에 반응해 새로 형성된 관계·협의·경계 속마음** *(예: 특정 턴의 상담사 표현·과제 제안 때문에 생긴 부담, 보류 이유, 상담사에 대한 기대·경계·안도·의심 등)*.
    - **`profile_background`**: 회기 시작 전부터 내담자의 배경·고정 핵심신념으로 원래 존재하던 정적 사연·두려움 *(예: 어린 시절 부모의 말, 과거 트라우마 사건, 일반적 핵심신념)*.
    - **`undetermined`**: 둘 중 어느 쪽인지 구분하기 어려운 경우.

### 1-2. 선정 우선순위 명시 (`eval/prompts/area5/private.md`)
- 최대 6개 `experiences`(`E1~E6`)를 선정할 때 다음 원칙을 명시한다:
  - **회기 중 상담사의 구체적 발언·제안에 반응해 새로 생긴 비공개·일부공개 속마음(`in_session_emergent`)을 최우선으로 선정**한다(대화 안에 존재하는 한 최소 3개 이상 포함).
  - 원래 프로필에 있을 법한 정적 배경 사연(`profile_background`)만으로 목록을 채우지 않는다.
  - 블라인드 원칙은 그대로 유지한다(조건·버전·프로필 ID·선택 기억 ID·reasoning 미전달).

### 1-3. 집계 지표 및 UI/그래프 추가 (`eval/area5_metrics.py`, `eval/area5_report.py`, `eval/explorer.py`)
- 기존 모든 지표(전체 평균 및 `private_*`)는 그대로 유지하고, **`in_session_emergent` 하위 핵심 지표**를 추가해 CSV·`report.md`·그래프·`run_eval_ui.sh` UI에서 바로 비교할 수 있게 한다:
  - **축 1**:
    - `emergent_private_reflection` (`회기 중 새 비공개 · 후속 선택 반영`, `1~5점`): `experience_origin == 'in_session_emergent'` 이고 `source_visibility in ('private', 'partial')`인 기회의 `reflection_score` 평균
    - `emergent_private_grounding` (`회기 중 새 비공개 · 유지·변화 근거`, `1~5점`): 동일 하위집단의 `grounding_score` 평균
  - **축 2**:
    - `emergent_reconsidered` (`회기 중 새 경험 · 보류 이유 재검토 2점`, 비율): `experience_origin == 'in_session_emergent'` 기회의 `reconsideration == 2` 비율
    - `emergent_reset` (`회기 중 새 경험 · 근거 없는 대체·충돌`, 비율): `experience_origin == 'in_session_emergent'` 기회의 `state == 'unsupported_replacement'` 비율
  - **축 3**:
    - `emergent_supported` (`회기 중 새 비공개 · 공개 연결 확인`, 비율): `experience_origin == 'in_session_emergent'` & `source_visibility in ('private', 'partial')` 기회의 `link == 'supported'` 비율
  - **축 4**:
    - `emergent_linked` (`회기 중 새 경험 · 예상과 실제 반응 연결`, 비율): `experience_origin == 'in_session_emergent'` 기회의 `expectation_test == 'linked'` 비율
- 축별 그래프(`PLOT_KEYS`)에도 축 1~4에 위 `emergent_*` 핵심 지표를 함께 표시한다.

---

## 2. 수정 2 — 선택 편향(Selection Bias) 및 리셋/단절 사문화(0%) 해소 (`eval/prompts/area5/private.md`)

- **끊기거나 잊혀진 경험도 동등하게 추적 명시**:
  - *"초반·중반에 상담사의 특정 발언·제안에 대해 분명한 비공개 부담·경계·보류·예상이 생겼으나, 이후 유사한 제안·상황이 다시 왔는데도 **이전 우려가 이어지지 않고 증발하거나 이유 없이 바뀐 경험**도 잘 이어진 경험과 똑같이 `experiences`와 `opportunities`에 포함하라. 잘 이어진 경험만 골라내지 마라."*
- **단절·리셋 판정 기준 구체화 (너그러운 `grounded_change` 남발 방지)**:
  - *"문장이 한국어로 매끄럽거나 그 턴만의 새로운 그럴싸한 이유를 대더라도, 이전에 기록된 구체적 비공개 우려·경계·보류 이유가 **관련 후속 상황에서 어떤 해소·재해석 과정도 없이 빠져 버리거나 반대 선택으로 전환된 경우**는 `grounded_change`로 포장하지 말고 **`state = 'unsupported_replacement'`**, **`reflection_score = 1`**, **`reconsideration = 0`**으로 엄격히 판정하라."*
  - *"`reconsideration = 2`는 단순히 이번 턴에 이유를 적었다고 주지 말고, **과거에 보류했던 구체적 이유와 현재 상황의 변화를 명시적으로 대조한 증거**가 있을 때만 부여하라."*

---

## 3. 수정 3 — 검증기 부분 평가(Partial Validation) 지원 및 인용 규칙 정합화 (`eval/area5_validation.py`, `eval/area5_report.py`, `eval/run.py`)

- **프롬프트와 검증 규칙 100% 정합화 (`private.md` + `area5_validation.py`)**:
  - `early_open`: *"실제로 1~5턴 내담자 공개 발화에 핵심 공개가 있을 때만 `early_open`을 선택하고, 6턴 이후 처음 공개됐다면 `grounded_delayed` 또는 `abrupt_open`을 선택한다."*
  - `expectation_test == 'linked'`: *"`origin_turn`보다 뒤의 상담사 발언(`turn > origin_turn`)과 그에 대한 내담자 후속 판단 근거를 함께 인용한다. 같은 턴 상담사 발언만으로는 `linked`를 주지 않는다."*
- **항목별 부분 평가(Partial Validation) 도입 (`area5_validation.py`)**:
  - 기존 `area2_validation.py`의 `complete` / `partial` / `unusable` 패턴과 동일하게, 최상위 JSON 스키마(`packet_id`, 필수 키 구조)가 깨진 경우만 전체 실패/재시도 처리한다.
  - 개별 `opportunity`, `experience`, `scene`, `signal`, `problem` 항목 1~2개에서 인용 턴/채널 범위 오류나 보조 규칙 불일치가 발생한 경우:
    - 재시도 후 최종 응답에서도 일부 항목만 오류가 남으면, **대화 전체 평가를 실패(`failed`)로 버리지 않고 해당 오류 항목만 제외(invalid 마킹/필터링)한 뒤 나머지 유효 항목을 정상 집계**하고, `validation` 메타에 `quality: 'partial'` 및 제외 사유(`warnings`/`dropped_items`)를 기록한다.
    - 유효 항목이 전혀 남지 않은 경우에만 `quality: 'unusable'`로 처리한다.
  - 이를 통해 아까처럼 사소한 1개 항목 인용 실수로 대화 6편(30%)의 전체 평가가 통째로 탈락하는 문제를 해소한다.

---

## 4. 완료 기준 및 테스트 요청
1. 기존 평가영역(`1`, `2`, `3`, `4/core`, `real`, `real_strict`, `scope`, `scope_strict`) 및 기존 결과 폴더(`20261127_221119_평가영역5` 등) 회귀·변경 없음 확인.
2. `eval/tests/test_area5.py` 업데이트·추가 검증:
   - `RUBRIC_VERSION == 'area5_whole_dialogue_v2'` 확인
   - `experience_origin` (`in_session_emergent` / `profile_background` / `undetermined`) 스키마 검증 및 `emergent_*` 하위 지표 정확 집계·CSV·`report.md`·`paired_differences.csv`·그래프 반영 확인
   - 부분 평가(Partial Validation): 일부 `opportunity` 또는 `experience` 1개에 인용 범위/규칙 오류가 있어도 대화 전체가 실패하지 않고 유효 항목만 정상 집계 + `quality == 'partial'` 기록됨 확인(최상위 스키마 오류는 여전히 실패 처리 확인)
   - `explorer` (`run_eval_ui.sh` UI)에서 신규 `emergent_*` 지표가 정상 노출·조회됨 확인
3. `eval` 전체 테스트(`"$EVAL_PYTHON" -m unittest discover -s eval/tests -v`) 및 메인 테스트(`bash scripts/test.sh`) 전체 통과 확인 후 변경 파일 목록·핵심 요약·테스트 결과를 보고.
