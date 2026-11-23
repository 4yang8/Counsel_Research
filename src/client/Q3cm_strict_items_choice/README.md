# Q3cm_strict_items_choice

Q3cm_strict_items의 항목 후보 선정과 표현 판단을 변경합니다. `item_route.candidates[].trigger`와 reason은 새 선택, 조건 변화, 같은 사안을 다시 다루는 근거를 기록합니다. 검토할 계기가 없으면 후보는 비어 있습니다.

`inner.current_choice`는 이번 선택, `inner.item_decisions[].choice_effect`는 해당 항목이 선택에 미친 것으로 모델이 판단한 영향입니다. 실제 공개 범위는 기존처럼 확정 발화로 item_update에서 판정합니다. 상담사가 선택을 받아들여 이후 행동을 바꿨는지는 후속 공개 대화에서 확인합니다.

비교 기준은 Q3cm_strict_items입니다. 미제공도 현재 선택을 판단하며 과거 후보·횟수·파생 상태는 입력받지 않습니다. 정상 호출 수는 기존과 같습니다.
