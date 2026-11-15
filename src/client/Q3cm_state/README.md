# Q3cm_state

`Q3cm`은 소문자 **compare memory**입니다. 기존 `Q3compare_memory_private_position`을 보존하고 추가한 실험군입니다.

이 버전의 추가 단계: 발화 전 refresh → 내면·발화 → 발화 후 state

두 조건 모두 현재 내면을 생성합니다. 과거 내면 및 그 파생 상태만 provided/withheld에 따라 접근이 달라집니다. 상세 구조와 기록은 [실험군 문서](../memory_access/CM_VARIANTS.md)를 참고하세요.

2026-11-13: 사건과 현재 판단의 연결 기록을 추가했습니다. split의 표현 근거 및 state의 발화 전 갱신 등 변경 사항은 [실험군 문서](../memory_access/CM_VARIANTS.md#2026-11-13-개선)를 참고하세요. 기존 배치는 저장된 지침으로 이전 경로를 유지합니다.

2026-11-13 v2: 기존 사건 변경분/현재 턴 새 사건 분리·중복 상태 입력 제거를 적용했습니다. 정상 호출 수는 같고 형식·참조 오류에만 해당 단계를 한 번 재시도합니다. `process_revision: 20261113_v2`가 있는 새 배치부터 적용하며 기존 배치는 자동 변경하지 않습니다. [상세 변경 및 검증 범위](../memory_access/CM_VARIANTS.md#2026-11-13-v2--참조-검증과-사건-분리).
