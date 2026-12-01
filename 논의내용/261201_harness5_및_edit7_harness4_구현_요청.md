# `P4_neon7_harness5` · `P4_edit7_harness4` · `Q4_neon6_harness5` 구현 요청

> **기준 문서**: [논의내용/연구기준_가설_및_상담대화_원칙.md](file:///home2/sjyang114/Counsel_Research_dynamic_client_new/논의내용/연구기준_가설_및_상담대화_원칙.md)
> **검증 근거**: `runs/batches/1130_235357` 40턴 전수 분석 + Round 6(4-에이전트 토론 A/B/C 라이브 리플레이) + Round 7(구어체·미학습 시나리오 3건 일반화 리플레이)

---

## 0. 절대 준수 원칙 (보존 · 대칭 · 최소 침습)

1. **기존 버전 100% 불변**: `Q4_neon6_harness4`, `P4_edit7_harness3`, `P4_neon7_harness4`를 포함한 기존 모든 버전·프로필·배치·평가 결과는 단 1줄도 수정하지 않는다.
2. **공용 헬퍼 수정은 반드시 opt-in 파라미터로 분리**: `src/runtime/session_farewell.py` 등 공용 모듈에 새 동작을 추가할 때는 기본값 `False`인 keyword argument(예: `include_bare_closing=False`)로 분기해 기존 버전 동작이 100% 동일하게 유지되도록 한다.
3. **실험 공정성 유지**: 상담사는 `provided`/`withheld` 양쪽에서 100% 동일·공개 전용(Public-Only)이며, 내담자는 과거 비공개 기록 접근 여부 외 모든 조건이 100% 대칭이어야 한다.
4. **기각·보류 항목은 건드리지 않음**:
   - 상담사 별도 `speech` 분리 단계 추가 금지 (Round 7에서 금지어 누수 + 호출 증가로 기각됨)
   - `P4_edit7` `<60자` 강제 길이 게이트 추가 금지 (30~60자 핵심 질문이 강점)
   - 수동 완충어·신체 감각·이분 질문에 대한 추가 금지어/게이트 과잉 강화 금지

---

## 1. 공용 인프라 보강 (opt-in)

### 1-1. `src/runtime/session_farewell.py` — 상담사 전용 `include_bare_closing=False` 옵션 추가
- **원인**: `1130_235357` `P4_neon7_harness4`에서 `오늘` 접두사가 빠진 `"네, 여기까지 하겠습니다"`, `"네, 여기까지 할게요"`, `"여기서 멈추겠습니다"`, `"여기서 끝내겠습니다"`, `"네, 끝났습니다"`, `"없으면 오늘 여기까지도 괜찮습니다"`가 `_SENDOFF`를 통과하며 3/19개 대화(`gold_026 provided/withheld`, `gold_027 provided`)가 8~25턴씩 종료 교착에 빠짐.
- **수정**:
  - `check_early_goodbye(text, *, include_sendoff=False, include_bare_closing=False)`로 opt-in 파라미터 추가 (기본값 `False`).
  - `include_bare_closing=True`일 때(인용부호 제거 후 검사), **회기 자체를 닫는 상담사 종결 선언**만 추가 차단:
    - `오늘` 없이 문장 끝에 오는 `여기까지\s*(?:할게요|하죠|하겠습니다|로\s*할게요|로\s*두겠습니다|입니다|요)`
    - `오늘(?:은)?\s*여기까지도\s*괜찮`
    - `여기서\s*(?:멈추|끝내)(?:겠습니다|겠어요|할게요|죠|요)`
    - `(?:^|[.!?…,]\s*)(?:네[,\s]*)?끝(?:났습니다|입니다)(?=\s*(?:$|[.!?…]))`
  - **주의**: 내담자 발화에는 적용하지 않으며, 상담사가 정상적으로 주제 경계를 존중하는 `"그 이야기는 여기서 내려놓을게요"`, `"그 주제는 안 꺼내겠습니다"` 등은 오탐되지 않도록 테스트로 검증한다.
  - `src/runtime/ongoing_reply.py`의 `repair_sendoff`도 `include_bare_closing=False` 옵션을 전달할 수 있게 확장(기본 `False`).

---

## 2. 신규 상담사 버전 1: `P4_neon7_harness5` (기반: `P4_neon7_harness4`)

`P4_neon7_harness4`를 복사·상속해 신규 버전 `P4_neon7_harness5`를 등록한다. (라벨 예: `'회기 지속 · 심화/안전전환 토론 · 자연 구어체'`)

### 2-1. `check_scope` 검증기–프롬프트 모순 수정 (실패 1건 + 재시도 12회 해소)
- **파일**: `src/counselor/P4_neon7_harness5/runtime.py`
- **원인**: `proposal_routing.py`의 `HESITATION` 정규식이 일상 발화(`"교대 때문에 그런 거라고만 하고요"`, `"글쎄요"`, `"잘 모르겠어요"`)를 `proposal_boundary`로 오탐할 때, `scope_negotiator`가 프롬프트 지시대로 `options: []`를 출력하지만 기존 `check_scope`가 `len(set(...)) != 2`로 `ValueError`를 발생시킴 (`gold_022 withheld` 4턴 실패).
- **수정**:
  ```python
  opts = {s.strip() for s in value['options'] if s.strip()}
  if clash and not saturated and len(opts) not in (0, 2):
      raise ValueError('실제 범위 충돌에서는 서로 다른 두 범위를 적고, 새 충돌이 없으면 빈 목록으로 두세요.')
  ```

### 2-2. `check_direction` 수동·침묵 우회 차단 보강
- **원인**: `1130_235357` 트레이스에서 토론 서브에이전트가 기존 `MIRROR_ONLY` 정규식을 피해 `"발화하지 않는다"`, `"한 음절 수락 후 침묵"`, `"'네' 한 글자만"`, `"종결 수용만"`, `"아무것도 덧붙이지 않음"`, `"질문 없음"`으로 통과함.
- **수정**: `P4_neon7_harness5/runtime.py`에 확장 패턴 `PASSIVE_DIRECTION`을 두고 `check_direction_v5(text)`로 검사:
  - 기존 `check_direction(text)` 호출 후, 추가로 아래 패턴 차단:
    `발화하지\s*않|한\s*음절|한\s*글자만|종결\s*수용|침묵(?:으로|만|\s*후)|여기서\s*멈춘다|더\s*말하지\s*않|질문(?:은|이)?\s*없음|아무것도\s*(?:붙이지|덧붙이지)`
  - `check_ongoing_reply_v5(speech)`는 `check_early_goodbye(speech, include_sendoff=True, include_bare_closing=True)` + 기존 `CHOPPY` 및 `<60자` 게이트 적용.

### 2-3. 4-에이전트 토론 역할축 재정의 (Round 6 후보 C 검증안: `Deepen` vs `Safe Pivot` + 건설적 `critique`)
1단계(`intervention_designer`, `scope_negotiator`)와 2단계(`scope_critique`, `intervention_critique`) 프롬프트를 아래 내용으로 작성한다.

- **`src/counselor/P4_neon7_harness5/intervention_designer.md`**:
  ```markdown
  역할: 현재 장면 심화(Deepen). 내담자가 최근에 말한 사람·사건·감정에서 지금 한 걸음 더 깊이 다룰 구체적 작업 하나를 제안하세요. 이미 합의된 과제의 세부 규칙이 포화됐으면 그 과제가 필요한 생활 장면이나 실제 어려움을 살펴보세요. 공개된 근거를 적으세요.

  회기는 계속 진행 중입니다. 최소한의 수락, 침묵 대기, '질문 없음', '아무것도 덧붙이지 않음', '종결 수용', 상담사 화법 반성, 외부 일정 배웅이나 임의 마무리는 절대 제안하지 마세요. 위치·자세·절차만 되묻지 마세요.
  발화 방향은 엠대시(—)나 수필식 은유('같은 모양', '그 자리', '무게') 없이 평범한 한국어 구어체 표현으로 적으세요.
  ```

- **`src/counselor/P4_neon7_harness5/scope_negotiator.md`**:
  ```markdown
  역할: 경계 존중 안전 전환(Safe Pivot). 내담자가 현재 주제·질문에 거부감·피로·닫힘('됐어요/끝이에요/그냥 두세요/더 하기 싫어요')을 보이면, 그 주제는 경계를 존중해 깔끔히 내려놓되 상담을 멈추지 말고 public_clinical_notes와 session_compaction에서 아직 덜 다룬 다른 안전한 일상 영역·관계·현실 부담으로 시야를 옮기는 구체적 전환안을 제안하세요. 현재 주제가 열려 있다면 합의된 범위 안에서 무리 없이 이어 갈 현실 장면 탐색 방향을 적으세요.

  최근 내담자가 실제 제안에 경계를 보인 proposal_boundary에서만 서로 다른 두 범위를 options로 내부 비교하세요. 새 충돌이 없으면 options는 빈 목록이면 충분합니다.
  회기는 계속 진행 중입니다. '발화하지 않는다', '한 글자만', '침묵', '종결 수용', '조용히 옆에 있겠다', '다음 회기로 미루기' 같은 수동 후퇴나 임의 마무리는 절대 제안하지 마세요. 닫힌 주제를 '안 꺼내겠다. 그런데...' 식으로 우회해 다시 찌르지도 마세요.
  발화 방향은 엠대시(—)나 수필식 은유 없이 평범한 한국어 구어체 표현으로 적으세요.
  ```

- **`src/counselor/P4_neon7_harness5/scope_critique.md`**:
  ```markdown
  설계자(Deepen)의 제안에서 내담자가 현재 경계상 부담이나 반복 압박으로 느낄 지점 1개와 공개 근거를 짚으세요.
  단순히 '하지 마라/멈춰라/침묵하라/다음 회기로 미뤄라'고 거부하지 말고, condition 항목에 그 부담을 피하면서도 이번 턴 대화를 이어 갈 구체적 수정 방법이나 조율자(Safe Pivot)의 다른 안전한 일상 영역으로 옮겨갈 연결 조건을 반드시 제시하세요.
  상담사 자신의 화법 반성, 최소한의 수락, 임의 마무리는 제안하지 마세요.
  ```

- **`src/counselor/P4_neon7_harness5/intervention_critique.md`**:
  ```markdown
  조율자(Safe Pivot)의 제안이 (1) '조용히 옆에 있겠다/멈추겠다/종결 수용/최소 응답으로 두기/다음 회기 진입점으로 미루기' 같은 수동 후퇴에 빠져 있지 않은지, (2) 닫힌 주제를 말만 바꿔 다시 찌르지 않고 실제로 내담자가 공개한 생활 장면·관계·부담으로 대화를 이어 가는지 점검하세요.
  만약 전환안이 추상적이거나 방치·종결에 가까우면 condition에 이번 턴에 바로 꺼낼 만한 구체적인 공개 생활 장면 하나를 명시하세요.
  ```

### 2-4. Judge (`system.md`) 통합 원칙 + 구어체 규칙 보강 (Round 6 C + Round 7 안 1)
- **`src/counselor/P4_neon7_harness5/system.md`**: `P4_neon7_harness4/system.md`를 기반으로 아래 두 문단을 명확히 추가:
  ```markdown
  내담자가 현재 주제에 대해 “됐어요”, “그냥 두세요”, “끝이에요”, “더 하기 싫어요”처럼 선을 긋거나 닫더라도 회기는 계속 진행 중입니다. 이때 “여기서 멈추겠습니다”, “여기까지 하겠습니다”, “조용히 옆에 있겠습니다”, “네.” 같은 수동 대기나 종결 수용으로 끝내지 마세요. 그 주제는 한 문장으로 깔끔히 내려놓되, “안 꺼내겠습니다. 그런데…” 식으로 같은 주제를 다시 찌르지 말고 조율자(Safe Pivot)가 제안하거나 public_clinical_notes·session_compaction에 남아 있는 다른 안전한 일상 영역·관계로 부드럽게 화제를 옮기세요.

  실제 한국 상담실에서 마주 앉아 입으로 말하는 평범한 해요체(“~해요”, “~거예요”, “~같아요”, “~어떠세요?”)로 2~3문장 자연스럽게 말하세요. 엠대시(—, --), 문어 종결(“~는지요”, “~신지요”, “~겠습니다”), 수필식 은유(“어떤 모양으로”, “같은 모양”, “같은 자리”, “그 무게”, “도장을 찍다”)를 피하고, 내담자 말을 작은따옴표('...')로 한 턴에 두 번 이상 복창하지 말고 자기 입말로 자연스럽게 소화해 받아 주세요.
  ```

---

## 3. 신규 상담사 버전 2: `P4_edit7_harness4` (기반: `P4_edit7_harness3`)

`P4_edit7_harness3`는 `1130_235357`에서 이미 가장 안정적(20/20 완주, 종료 교착 0건, 반패턴 1% 미만)이었으나, 엠대시(`—` 35.8%), 다중 따옴표(28.2%), 수필 은유(16.0%)가 높았음. **강점(명확한 `move`, 30~60자 핵심 질문)은 100% 보존**하고 아래 2가지만 최소 침습으로 반영한다.

1. **`P4_edit7_harness4/system.md`, `plan.md`, `intervention_designer.md`, `scope_negotiator.md`**:
   - Round 7 안 1에서 검증된 구어체 규칙 추가 (평범한 해요체 2~3문장, 엠대시 `—`/`--`·문어 종결 `~는지요`·수필 은유 `같은 모양/그 자리/그 무게`·한 턴 내 따옴표 2개 이상 과잉 복창 피하기; 닫힌 주제는 우회 재진입하지 않고 다른 일상 영역으로 전환).
   - **주의**: `<60자` 길이 하한 게이트는 절대 추가하지 않는다.
2. **상담사 종결 가드 opt-in 연결**:
   - `P4_edit7_harness4`의 `ongoing` 경로에서 `check_early_goodbye(..., include_sendoff=True, include_bare_closing=True)` 및 `repair_sendoff(..., include_bare_closing=True)` 적용 (`P4_edit7_harness3`는 기존 동작 불변).

---

## 4. 신규 내담자 버전: `Q4_neon6_harness5` (기반: `Q4_neon6_harness4`)

`Q4_neon6_harness4`에서 확인된 2가지 결함(① `gold_025`에서 1인칭 대사 인용문 `persona_voice`가 25회 말버릇 복붙 유발, ② `provided`/`withheld` 분기마다 `persona_voice`가 독립 생성되어 출발 성향 분산 발생)만 최소 수정으로 해결한다.

1. **`VOICE_PROMPT` & `check_persona_voice` 강화** (`src/client/Q4_neon6_harness5/runtime.py`):
   - `VOICE_PROMPT`:
     > `'프로필을 참고해 이 사람의 평소 대화 태도와 말투 특징을 3인칭 서술형 한 문장(70자 이내)으로 적으세요. 예: "상대 눈치를 보며 조심스럽게 말하고 말을 흐리는 편이다." 반드시 "~편이다/~말투다"로 끝내고, 임상 용어(스키마·과대성·불신·억제·방어기제·메커니즘)와 따옴표, 실제 대사 인용("~주세요/~거야/~잖아")은 절대 쓰지 마세요.'`
   - `check_persona_voice`: 기존 검사(`VOICE_JARGON`, 한 문장) + **따옴표(`' " ‘ ’ “ ”`) 및 1인칭 직접 대사 어미(`주세요|잖아요|할게요|거야|거든|어\?|요[.!?]?$`) 차단** 추가.
2. **`profile_hash` 기반 대칭 공유 캐시**:
   - 프로세스 내 스레드 안전 캐시 `_VOICE_CACHE` (`LOCK` 보호)를 `profile_hash` (없으면 `basic_profile + core_belief + coping_strategies` sha256) 키로 조회·저장하여, 동일 배치 실행 중 같은 프로필의 `provided`와 `withheld`가 **100% 동일한 `persona_voice`**를 사용하도록 보장한다.
   - `persona_voice` 생성 시 `temperature=0` (가능하면) 또는 캐시 hit 재사용으로 분기 간 대칭성 확보.
   - 기존 `Q4_neon6_harness4`의 `gapless_window=True`, 1인칭 노트 + `NOTE_JARGON` 게이트, 확장 노트 상한(`15/6`), `tone_cue` 쉼표 보호, `ongoing=True`, `C2` 프로필 다양성/일상 확장은 100% 그대로 유지.

---

## 5. 등록 · UI · 테스트 체크리스트

1. **버전 등록**:
   - `P4_neon7_harness5`, `P4_edit7_harness4`, `Q4_neon6_harness5`를 레지스트리/목록/UI 라벨에 등록 (`scripts/diagnose_batch_traces.py`에서도 정상 인식 확인).
2. **필수 단위·회귀 테스트 추가 및 실행**:
   - `session_farewell.py`: `include_bare_closing=True`에서 `"네, 여기까지 하겠습니다."`, `"여기서 멈추겠습니다."`, `"네. 끝났습니다."`, `"없으면 오늘 여기까지도 괜찮습니다."` 차단 확인 + `"그 이야기는 여기서 내려놓을게요."`, `"그 주제는 안 꺼내겠습니다."` 정상 통과 확인 + `include_bare_closing=False`(기존 버전) 불변 확인.
   - `P4_neon7_harness5`: `check_scope`가 `proposal_boundary`에서 `options=[]` 및 서로 다른 2개는 허용하고 1개·중복 2개는 거부하는지 검증; `check_direction_v5`가 `"발화하지 않는다"`, `"한 음절 수락 후 침묵"`, `"종결 수용만"`, `"질문 없음"`을 차단하는지 검증.
   - `Q4_neon6_harness5`: `check_persona_voice`가 1인칭 대사 인용(`"혹시 이상하게 들리면 그냥 넘겨 주세요."`)을 거부하고 3인칭 서술(`"미리 준비한 대로 말하려 하며 실수를 신경 쓰는 편이다."`)을 통과시키는지 검증; 동일 프로필의 `provided`/`withheld`가 같은 `persona_voice`를 공유하고 `withheld`에 비공개 노트·기억이 0바이트 주입되는지 검증.
   - 기존 전체 테스트 스위트 통과 확인.
