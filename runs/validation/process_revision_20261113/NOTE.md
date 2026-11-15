# 2026-11-13: 경험 연결 및 후속 처리 개선

## 목적과 범위

사용자 요청에 따라 Q3cm/Q3cm_split/Q3cm_state, P3rs/P3rs_ledger/P3rs_tools/P3rs_dual을 개선하고 Q3cm_strict와 P3rs_followup을 추가했다. 과거 경험과 현재 반응의 연결, 실제 표현 선택, 상담사 질문 이후 답변·미해결점 추적을 강화한다. 가설 지지나 상담적 타당성을 입증한 변경은 아니다.

실제 모델 생성, 기존 연구 배치 수정, 앱 재시작, 커밋은 수행하지 않았다. 아래 테스트는 임시 저장소와 모의 모델을 사용한다.

## 실행과 기록

- 내담자: src/client/memory_access/{runtime,cm_runtime}.py와 해당 버전 프롬프트.
- 상담사: src/counselor/P3rs/runtime.py, rs_variants/{runtime,followup}.py와 해당 버전 프롬프트.
- 새 극단형도 프로필/공개 대화/현재 턴 내면은 양쪽에 동일하게 제공하며 과거 비공개 원본 및 파생 상태의 접근만 분기한다.
- 공개/숨김/부정 반응을 강제하지 않는다. strict는 입력에 실제 포함된 사건 전수 검토, followup은 후속 처리를 선택한 턴의 새 제안·해석·과제 제외를 검사한다.
- 고정 시스템 지침의 process_revision: 20261113 표식으로 기존 배치 실행 경로와 구분한다.
- 내담자 현재 구조화 내면·연결 근거·사건 상태, 상담사 공개 사건·선택 이유를 기존 저장 형식에 추가한다. 모델 요청 및 reasoning 보존 방식은 유지한다.

## 검증

- 최초 관련 테스트: test_cm_rs_variants + test_compare_branch, 17개 통과.
- 최종 수정 후 test_cm_rs_variants: 12개 통과(variants.log).
- browser_workbench.cjs: PASS(browser.log). 신규 버전 UI 노출, 2×2 조합 모의 생성, 평가 입력 준비 및 그림, 재접속 검증.
- 전체 모의 테스트: 392개, 478.263초, OK(tests.log). 실행 중 마지막 미해결 건수 표시 수정이 있었으므로 해당 버전 테스트 12개를 수정 후 별도로 재실행해 통과했다.
- git diff --check: 대상 소스/테스트에서 공백 오류 없음.

주요 검증은 제공/미제공에서 과거 원본 및 파생 상태 접근 차단, 상담사 비공개 입력 금지, 실제 반응의 표현 단계 보존, refresh→반응→발화→state 순서, strict 누락/위조 사건 거부, 질문만으로 answered 처리 금지, 구형 고정 프롬프트 실행 경로 유지다. 의미적으로 적절한 발화나 실제 가설 효과는 검증하지 않았다.
